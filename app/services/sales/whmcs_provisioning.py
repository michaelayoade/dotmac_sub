"""Verified WHMCS provisioning observations and the live Cloud Sales queue."""

from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.integration_platform import (
    IntegrationCapabilityBinding,
    IntegrationInbox,
)
from app.services.domain_errors import DomainError
from app.services.integrations import inbox
from app.services.integrations.connectors.whmcs_provisioning_http import (
    WHMCS_PROVISIONING_CAPABILITY,
)
from app.services.integrations.runtime_execution import (
    RuntimeExecutionError,
    build_execution_context,
)
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
)

_RECEIVE = OwnerCommandDefinition(
    owner="sales.whmcs_provisioning",
    concern="WHMCS provisioning observation admission",
    name="receive_whmcs_provisioning",
)
QUEUE_PAGE_SIZE = 50


class ProvisioningOutcome(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ProvisioningObservation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    service_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    product_id: int = Field(gt=0, le=2**63 - 1, strict=True)
    outcome: ProvisioningOutcome
    occurred_at: AwareDatetime


@dataclass(frozen=True, slots=True)
class ReceiveProvisioningCommand:
    context: CommandContext
    binding_id: UUID
    delivery_id: str
    signature: str
    body: bytes


class ProvisioningReceipt(BaseModel):
    receipt_id: UUID
    replayed: bool


@dataclass(frozen=True, slots=True)
class ProvisioningQueueRow:
    receipt_id: UUID
    installation_id: UUID
    observation: ProvisioningObservation
    received_at: datetime


@dataclass(frozen=True, slots=True)
class ProvisioningQueuePage:
    rows: tuple[ProvisioningQueueRow, ...]
    has_more: bool


class ProvisioningIntakeError(DomainError):
    pass


def receive_provisioning(
    db: Session, *, command: ReceiveProvisioningCommand
) -> ProvisioningReceipt:
    def admit() -> ProvisioningReceipt | None:
        # Use the same binding lock as receipt admission so disablement and
        # authentication cannot interleave with recording a verified receipt.
        binding = db.scalar(
            select(IntegrationCapabilityBinding)
            .where(IntegrationCapabilityBinding.id == command.binding_id)
            .with_for_update()
        )
        if binding is None or binding.capability_id != WHMCS_PROVISIONING_CAPABILITY:
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.unavailable",
                message="WHMCS provisioning intake is unavailable.",
            )
        try:
            execution = build_execution_context(
                db, capability_binding_id=command.binding_id
            )
        except RuntimeExecutionError as exc:
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.unavailable",
                message="WHMCS provisioning intake is unavailable.",
            ) from exc
        secret = execution.secret_material.get("webhook_signing_secret")
        if not secret:
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.unavailable",
                message="WHMCS provisioning intake is unavailable.",
            )
        if not command.delivery_id or len(command.delivery_id) > 240:
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.invalid_delivery",
                message="A delivery ID of at most 240 characters is required.",
            )
        signed_message = command.delivery_id.encode() + b"." + command.body
        expected = (
            "sha256="
            + hmac.new(secret.encode(), signed_message, hashlib.sha256).hexdigest()
        )
        if not hmac.compare_digest(command.signature.encode(), expected.encode()):
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.invalid_signature",
                message="Invalid webhook signature.",
            )
        try:
            observation = ProvisioningObservation.model_validate_json(command.body)
        except ValidationError:
            raise ProvisioningIntakeError(
                code="sales.whmcs_provisioning.invalid_payload",
                message="Invalid WHMCS provisioning observation.",
            ) from None

        payload = observation.model_dump(mode="json")
        payload["occurred_at"] = observation.occurred_at.astimezone(UTC).isoformat(
            timespec="microseconds"
        )
        try:
            receipt, created = inbox.receive_verified(
                db,
                capability_binding_id=command.binding_id,
                provider_event_id=command.delivery_id,
                event_type=WHMCS_PROVISIONING_CAPABILITY,
                payload=payload,
            )
        except inbox.ProviderEventIdentityCollision:
            # Commit the inbox owner's quarantine before returning a conflict.
            return None
        return ProvisioningReceipt(receipt_id=receipt.id, replayed=not created)

    result = execute_owner_command(
        db, definition=_RECEIVE, context=command.context, operation=admit
    )
    if result is None:
        raise ProvisioningIntakeError(
            code="sales.whmcs_provisioning.delivery_conflict",
            message="The webhook delivery ID already has different evidence.",
        )
    return result


def provisioning_queue(
    db: Session, *, page: int, outcome: ProvisioningOutcome | None = None
) -> ProvisioningQueuePage:
    """Resolve one outcome per installation/service from verified receipt history."""
    payload = IntegrationInbox.payload_json
    status = payload["outcome"].as_string()
    observed = payload["occurred_at"].as_string()
    ranked = (
        select(
            IntegrationInbox.id.label("receipt_id"),
            status.label("outcome"),
            observed.label("occurred_at"),
            func.row_number()
            .over(
                partition_by=(
                    IntegrationInbox.installation_id,
                    payload["service_id"].as_integer(),
                ),
                order_by=(
                    (status == ProvisioningOutcome.SUCCEEDED.value).desc(),
                    observed.desc(),
                    IntegrationInbox.id.desc(),
                ),
            )
            .label("position"),
        )
        .where(IntegrationInbox.event_type == WHMCS_PROVISIONING_CAPABILITY)
        .subquery()
    )
    query = (
        select(IntegrationInbox)
        .join(ranked, ranked.c.receipt_id == IntegrationInbox.id)
        .where(ranked.c.position == 1)
    )
    if outcome is not None:
        query = query.where(ranked.c.outcome == outcome.value)
    receipts = db.scalars(
        query.order_by(ranked.c.occurred_at.desc(), IntegrationInbox.id.desc())
        .offset((page - 1) * QUEUE_PAGE_SIZE)
        .limit(QUEUE_PAGE_SIZE + 1)
    ).all()
    return ProvisioningQueuePage(
        rows=tuple(
            ProvisioningQueueRow(
                receipt_id=receipt.id,
                installation_id=receipt.installation_id,
                observation=ProvisioningObservation.model_validate(
                    receipt.payload_json
                ),
                received_at=(
                    receipt.received_at.astimezone(UTC)
                    if receipt.received_at.tzinfo
                    else receipt.received_at.replace(tzinfo=UTC)
                ),
            )
            for receipt in receipts[:QUEUE_PAGE_SIZE]
        ),
        has_more=len(receipts) > QUEUE_PAGE_SIZE,
    )
