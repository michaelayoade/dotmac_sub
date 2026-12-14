import hashlib
import hmac
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.integration_platform import (
    IntegrationCapabilityBinding,
    IntegrationInstallation,
)
from app.services.integrations.connectors.whmcs_provisioning_http import (
    WHMCS_PROVISIONING_CAPABILITY,
    WHMCS_PROVISIONING_CONNECTOR,
    WhmcsProvisioningRunner,
)
from app.services.integrations.registry import require_connector_definition
from app.services.integrations.runtime_execution import RuntimeExecutionContext
from app.services.owner_commands import CommandContext
from app.services.sales import whmcs_provisioning as service

SECRET = "test-only-whmcs-signing-secret"
NOW = datetime(2026, 12, 14, 10, tzinfo=UTC)


@pytest.fixture
def binding_id(db_session: Session, monkeypatch: pytest.MonkeyPatch) -> UUID:
    manifest = require_connector_definition(WHMCS_PROVISIONING_CONNECTOR)
    installation = IntegrationInstallation(
        id=uuid4(),
        connector_key=manifest.key,
        connector_version=manifest.version,
        manifest_digest="0" * 64,
        name="WHMCS test installation",
        environment="test",
        state="enabled",
    )
    binding = IntegrationCapabilityBinding(
        id=uuid4(),
        installation_id=installation.id,
        capability_id=WHMCS_PROVISIONING_CAPABILITY,
        state="enabled",
    )
    identifier = binding.id
    db_session.add_all([installation, binding])
    db_session.commit()

    def execution(
        db: Session, *, capability_binding_id: UUID
    ) -> RuntimeExecutionContext:
        current_binding = db.get(IntegrationCapabilityBinding, capability_binding_id)
        assert current_binding is not None
        return RuntimeExecutionContext(
            binding=current_binding,
            manifest=manifest,
            config={},
            secret_material={"webhook_signing_secret": SECRET},
            runner=WhmcsProvisioningRunner(),
        )

    monkeypatch.setattr(service, "build_execution_context", execution)
    return identifier


def _command(
    binding_id: UUID,
    *,
    delivery_id: str,
    outcome: service.ProvisioningOutcome,
    occurred_at: datetime = NOW,
    secret: str = SECRET,
) -> service.ReceiveProvisioningCommand:
    body = (
        service.ProvisioningObservation(
            client_id=10,
            service_id=20,
            product_id=36,
            outcome=outcome,
            occurred_at=occurred_at,
        )
        .model_dump_json()
        .encode()
    )
    return service.ReceiveProvisioningCommand(
        context=CommandContext.system(actor="test", scope="sales", reason="rehearsal"),
        binding_id=binding_id,
        delivery_id=delivery_id,
        signature="sha256="
        + hmac.new(
            secret.encode(), delivery_id.encode() + b"." + body, hashlib.sha256
        ).hexdigest(),
        body=body,
    )


def test_replay_and_success_clear_the_failure_queue(
    db_session: Session, binding_id: UUID
) -> None:
    failed = _command(
        binding_id, delivery_id="failure-1", outcome=service.ProvisioningOutcome.FAILED
    )
    first = service.receive_provisioning(db_session, command=failed)
    replay = service.receive_provisioning(db_session, command=failed)
    assert not first.replayed
    assert replay.replayed and replay.receipt_id == first.receipt_id
    assert (
        len(
            service.provisioning_queue(
                db_session, page=1, outcome=service.ProvisioningOutcome.FAILED
            ).rows
        )
        == 1
    )
    db_session.rollback()

    service.receive_provisioning(
        db_session,
        command=_command(
            binding_id,
            delivery_id="success-2",
            outcome=service.ProvisioningOutcome.SUCCEEDED,
            occurred_at=NOW + timedelta(minutes=5),
        ),
    )
    service.receive_provisioning(
        db_session,
        command=_command(
            binding_id,
            delivery_id="late-failure",
            outcome=service.ProvisioningOutcome.FAILED,
        ),
    )
    assert not service.provisioning_queue(
        db_session, page=1, outcome=service.ProvisioningOutcome.FAILED
    ).rows
    rows = service.provisioning_queue(db_session, page=1).rows
    assert len(rows) == 1
    assert rows[0].observation.outcome is service.ProvisioningOutcome.SUCCEEDED


def test_invalid_signature_creates_no_queue_entry(
    db_session: Session, binding_id: UUID
) -> None:
    command = _command(
        binding_id,
        delivery_id="invalid",
        outcome=service.ProvisioningOutcome.SUCCEEDED,
        secret="different-secret",
    )
    with pytest.raises(service.ProvisioningIntakeError) as error:
        service.receive_provisioning(db_session, command=command)
    assert error.value.code == "sales.whmcs_provisioning.invalid_signature"
    signed = _command(
        binding_id,
        delivery_id="signed-id",
        outcome=service.ProvisioningOutcome.SUCCEEDED,
    )
    with pytest.raises(service.ProvisioningIntakeError) as error:
        service.receive_provisioning(
            db_session, command=replace(signed, delivery_id="changed-id")
        )
    assert error.value.code == "sales.whmcs_provisioning.invalid_signature"
    assert not service.provisioning_queue(db_session, page=1).rows


def test_conflicting_receipt_quarantines_installation(
    db_session: Session, binding_id: UUID
) -> None:
    first = service.receive_provisioning(
        db_session,
        command=_command(
            binding_id,
            delivery_id="same-id",
            outcome=service.ProvisioningOutcome.FAILED,
        ),
    )
    with pytest.raises(service.ProvisioningIntakeError) as error:
        service.receive_provisioning(
            db_session,
            command=_command(
                binding_id,
                delivery_id="same-id",
                outcome=service.ProvisioningOutcome.SUCCEEDED,
            ),
        )
    assert error.value.code == "sales.whmcs_provisioning.delivery_conflict"
    binding = db_session.get(IntegrationCapabilityBinding, binding_id)
    assert binding is not None
    assert binding.installation.state == "quarantined"
    rows = service.provisioning_queue(db_session, page=1).rows
    assert tuple(row.receipt_id for row in rows) == (first.receipt_id,)
