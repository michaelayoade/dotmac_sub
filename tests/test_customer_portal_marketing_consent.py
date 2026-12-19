"""Optional marketing consent uses the audited subscriber profile command."""

from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import finish_read_transaction
from app.services import customer_portal_profile_commands as profiles
from app.services.audit_adapter import AuditActor
from app.services.owner_commands import CommandContext
from app.web.customer import routes


@pytest.mark.parametrize(
    ("value", "expected"), [("", None), ("true", True), ("false", False)]
)
def test_profile_form_preserves_an_explicit_choice(
    db_session, subscriber, monkeypatch, value: str, expected: bool | None
) -> None:
    app = FastAPI()
    app.post("/profile")(routes.customer_update_profile)
    app.dependency_overrides[routes.get_db] = lambda: db_session
    principal = {"id": str(subscriber.id), "subscriber_id": str(subscriber.id)}
    monkeypatch.setattr(
        routes, "get_current_customer_from_request", lambda *_: principal
    )
    monkeypatch.setattr(
        routes.location_capture,
        "service_location_requirement_enabled",
        lambda *_: False,
    )
    received: list[bool | None] = []
    monkeypatch.setattr(
        profiles,
        "update_customer_profile",
        lambda db, *, command: received.append(command.marketing_opt_in),
    )
    with TestClient(app) as client:
        response = client.post(
            "/profile",
            data={
                "first_name": "Ada",
                "last_name": "Nwosu",
                "email": "ada@example.com",
                "marketing_opt_in": value,
            },
            follow_redirects=False,
        )
    assert response.status_code == 303
    assert received == [expected]


@pytest.mark.parametrize(
    ("initial", "choice", "expected"),
    [
        (False, True, True),
        (True, False, False),
        (True, None, True),
        (False, None, False),
    ],
)
def test_profile_marketing_consent(
    db_session,
    subscriber,
    monkeypatch,
    initial: bool,
    choice: bool | None,
    expected: bool,
) -> None:
    subscriber.marketing_opt_in = initial
    db_session.commit()
    audit_records = []
    monkeypatch.setattr(
        "app.services.customer_location_requests.geocode_service_address",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        profiles,
        "stage_audit_event",
        lambda _db, **kwargs: audit_records.append(kwargs),
    )
    command = profiles.UpdateCustomerProfileCommand(
        context=CommandContext(
            command_id=uuid4(),
            correlation_id=uuid4(),
            actor=str(subscriber.id),
            scope=profiles.PORTAL_PROFILE_WRITE_SCOPE,
            reason="subscriber marketing preference",
        ),
        subscriber_id=subscriber.id,
        actor=AuditActor.user(str(subscriber.id)),
        first_name=subscriber.first_name,
        last_name=subscriber.last_name,
        email=subscriber.email,
        billing_notifications=True,
        sms_updates=True,
        general_notifications=True,
        marketing_opt_in=choice,
    )
    finish_read_transaction(db_session)

    outcome = profiles.update_customer_profile(db_session, command=command)

    assert subscriber.marketing_opt_in is expected
    assert ("marketing_opt_in" in outcome.changed_fields) is (initial != expected)
    if initial != expected:
        metadata = audit_records[-1]["metadata"]
        assert metadata["marketing_opt_in"] is expected
        assert metadata["previous_marketing_opt_in"] is initial
        assert metadata["source"] == "customer_portal"
