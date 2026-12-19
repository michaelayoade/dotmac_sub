from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, Request
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.api import campaigns as campaign_api
from app.api.deps import require_staff_audit_actor
from app.db import finish_read_transaction, get_db
from app.schemas.campaigns import CampaignDetailRead
from app.services import comms_campaigns
from app.services.action_readiness import ActionReadiness, ReadinessState
from app.services.audit_adapter import AuditActor
from app.services.auth_dependencies import require_user_auth
from app.web.admin import sales_campaigns
from app.web.brand_globals import install_brand_jinja_global
from tests import test_campaign_parity as parity


@pytest.mark.anyio
async def test_no_code_subscriber_journey_revision_reload_and_preview(
    campaign_ui: AsyncClient,
    db_session: Session,
) -> None:
    from app.models.comms_campaign import Campaign, CampaignRecipient
    from app.models.notification import Notification
    from app.services.campaign_journey_drafts import get_draft

    subscriber = parity._subscriber(db_session, email="preview@example.org")
    subject = subscriber.id
    subscriber.marketing_opt_in = False
    db_session.commit()
    data = {
        "code": "subscriber-education",
        "name": "Subscriber education",
        "trigger": "subscriber.marketing_consent_granted",
        "channel": "email",
        "exits": "reply",
        "expected_revision": "0",
        "command_id": str(uuid4()),
        "step_count": "3",
    }
    for index in range(3):
        data.update(
            {
                f"step_{index}_template_slug": f"education-{index}",
                f"step_{index}_delay_seconds": str(index * 3600),
            }
        )
        if index:
            data[f"step_{index}_advance_on"] = "accepted"
    response = await campaign_ui.post("/admin/sales/campaigns/journeys", data=data)
    assert response.status_code == 303
    original = get_draft(db_session, code=data["code"], revision=1)
    assert original is not None and len(original.definition.steps) == 3
    assert original.definition.steps[0].advance_on == "delivered"
    page = await campaign_ui.get(response.headers["location"])
    assert page.status_code == 200
    assert 'value="education-2"' in page.text
    assert 'name="step_0_advance_on"' not in page.text
    assert 'name="_csrf_token"' in page.text
    result = await campaign_ui.post(
        "/admin/sales/campaigns/journeys/preview",
        data={
            "code": data["code"],
            "revision": "1",
            "subject_id": str(subject),
        },
    )
    assert result.status_code == 200
    assert "no explicit consent" in result.text
    assert "preview@example.org" not in result.text
    finish_read_transaction(db_session)
    data.update(
        expected_revision="1", command_id=str(uuid4()), name="Updated education"
    )
    assert (
        await campaign_ui.post("/admin/sales/campaigns/journeys", data=data)
    ).status_code == 303
    updated = get_draft(db_session, code=data["code"])
    assert updated is not None and updated.revision == 2
    data["step_0_delay_seconds"] = "bad"
    invalid = await campaign_ui.post("/admin/sales/campaigns/journeys", data=data)
    assert invalid.status_code == 422
    assert 'value="Updated education"' in invalid.text
    assert 'value="bad"' in invalid.text
    assert get_draft(db_session, code=data["code"]) == updated
    for model in (Campaign, CampaignRecipient, Notification):
        assert db_session.query(model).count() == 0


@pytest.fixture()
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture()
async def campaign_ui(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> AsyncIterator[AsyncClient]:
    from app.web.admin import sales

    install_brand_jinja_global()
    staff_id = uuid4()
    auth = {
        "principal_type": "system_user",
        "principal_id": str(staff_id),
        "roles": ["admin"],
    }
    actor = AuditActor.user(str(staff_id), label="Campaign operator")
    app = FastAPI()

    @app.middleware("http")
    async def staff_context(request: Request, call_next):
        request.state.auth = auth
        request.state.csrf_token = "fixture-csrf"
        return await call_next(request)

    @contextmanager
    def session() -> Iterator[Session]:
        yield db_session

    def get_session() -> Iterator[Session]:
        with session() as db:
            yield db

    app.dependency_overrides[get_db] = get_session
    app.dependency_overrides[require_user_auth] = lambda: auth
    app.dependency_overrides[require_staff_audit_actor] = lambda: actor
    monkeypatch.setattr(
        sales_campaigns.db_session_adapter, "owner_command_session", session
    )
    monkeypatch.setattr(sales_campaigns.db_session_adapter, "read_session", session)
    monkeypatch.setattr(
        sales,
        "_ctx",
        lambda request, db, active_page: {
            "request": request,
            "active_page": active_page,
            "active_menu": "sales",
            "current_user": {"name": actor.label, "initials": "CO"},
            "sidebar_stats": {},
        },
    )
    monkeypatch.setattr(comms_campaigns, "list_campaigns", lambda **kwargs: [])
    monkeypatch.setattr(comms_campaigns, "list_senders", lambda **kwargs: [])
    app.include_router(sales_campaigns.router, prefix="/admin/sales")
    app.include_router(campaign_api.router, prefix="/api/v1")
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        yield client


@pytest.mark.anyio
async def test_campaign_pages_render_shared_navigation_and_blank_filters(
    campaign_ui: AsyncClient,
) -> None:
    response = await campaign_ui.get("/admin/sales/campaigns?status=&channel=")
    assert response.status_code == 200
    assert "No campaigns found" in response.text
    assert "/admin/sales/campaigns/senders" in response.text
    assert "/admin/sales/campaigns/suppressions" in response.text
    response = await campaign_ui.get("/admin/sales/campaigns/new")
    assert response.status_code == 200
    assert "Create draft" in response.text
    assert 'name="_csrf_token" value="fixture-csrf"' in response.text

    response = await campaign_ui.get("/admin/sales/campaigns/senders?is_active=")
    assert response.status_code == 200
    assert "Save sender" in response.text


@pytest.mark.anyio
async def test_reach_is_aggregate_only_and_requires_opt_in(
    campaign_ui: AsyncClient,
    db_session: Session,
) -> None:
    subscriber = parity._subscriber(db_session, email="private@example.com")
    subscriber.marketing_opt_in = False
    db_session.flush()
    page = await campaign_ui.get("/admin/sales/campaigns/reach")
    assert page.status_code == 200
    assert "No contactable subscribers have opted in" in page.text
    assert "private@example.com" not in page.text
    assert (
        await campaign_ui.get("/admin/sales/campaigns/reach?channel=sms")
    ).status_code == 422


@pytest.mark.anyio
async def test_invalid_campaign_draft_preserves_values_and_field_error(
    campaign_ui: AsyncClient,
) -> None:
    response = await campaign_ui.post(
        "/admin/sales/campaigns/new",
        data={
            "name": "x" * 201,
            "channel": "email",
            "subject": "Keep this subject",
        },
    )
    assert response.status_code == 422
    assert "Keep this subject" in response.text
    assert "at most 200 characters" in response.text


@pytest.mark.anyio
async def test_send_confirmation_uses_same_owner_with_review_and_staff_actor(
    campaign_ui: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "a" * 64
    campaign_id = uuid4()
    now = datetime.now(UTC)
    saved = CampaignDetailRead(
        id=campaign_id,
        name="Hosting renewal",
        campaign_type="one_time",
        channel="email",
        status="draft",
        total_recipients=3,
        sent_count=0,
        delivered_count=0,
        failed_count=0,
        opened_count=0,
        clicked_count=0,
        created_at=now,
        updated_at=now,
        body_html=None,
        body_text="Hosting offer",
        whatsapp_template_name=None,
        whatsapp_template_language=None,
        whatsapp_template_components=None,
        segment_filter={},
        connector_config_id=None,
    )
    monkeypatch.setattr(comms_campaigns, "read_campaign_detail", lambda **kwargs: saved)
    monkeypatch.setattr(
        comms_campaigns,
        "preview_campaign_send",
        lambda **kwargs: comms_campaigns.CampaignImpactPreview(
            readiness=ActionReadiness(
                action_key="campaign_send",
                subject_type="campaign",
                subject_id=str(campaign_id),
                owner="communications.campaigns",
                state=ReadinessState.ready,
                evaluated_at=now,
            ),
            selected=1,
            eligible=1,
            skipped=0,
            confirmation_token=token,
            additional_pending=2,
        ),
    )
    path = f"/admin/sales/campaigns/{campaign_id}"
    response = await campaign_ui.get(f"{path}?review=send&batch_size=1")
    assert response.status_code == 200
    assert "2 recipients remain pending" in response.text
    assert f'name="confirmation_token" value="{token}"' in response.text

    writes: list[UUID] = []

    def send(
        *, db: Session, command: comms_campaigns.SendCampaignCommand
    ) -> comms_campaigns.CampaignSendResult:
        if command.confirmation_token != token:
            raise comms_campaigns.DomainError(
                code="campaign_preview_changed", message="Review a fresh preview."
            )
        assert command.batch_size == 1
        assert command.idempotency_key == token
        assert command.audit_actor.label == "Campaign operator"
        writes.append(command.campaign_id)
        return comms_campaigns.CampaignSendResult(
            command.campaign_id, 1, 0, 0, 0, False
        )

    monkeypatch.setattr(comms_campaigns, "send_campaign_batch_committed", send)
    missing = await campaign_ui.post(f"{path}/send", data={"batch_size": "1"})
    assert missing.status_code == 409 and not writes
    assert "Review again" in missing.text
    stale = await campaign_ui.post(
        f"{path}/send",
        data={"batch_size": "1", "confirmation_token": "b" * 64},
    )
    assert stale.status_code == 409 and not writes
    assert "Review again" in stale.text
    assert f"{path}?review=send&amp;batch_size=1" in stale.text

    confirmed = await campaign_ui.post(
        f"{path}/send",
        data={"batch_size": "1", "confirmation_token": token},
        follow_redirects=False,
    )
    assert confirmed.status_code == 303
    assert writes == [campaign_id]


@pytest.mark.anyio
async def test_missing_email_subject_preserves_draft(
    campaign_ui: AsyncClient,
) -> None:
    response = await campaign_ui.post(
        "/admin/sales/campaigns/new",
        data={
            "name": "Keep this campaign name",
            "channel": "email",
            "body_text": "Keep the complete email draft",
        },
    )
    assert response.status_code == 400
    assert "Email subject is required" in response.text
    assert "Keep this campaign name" in response.text
    assert "Keep the complete email draft" in response.text


@pytest.mark.anyio
async def test_campaign_api_replays_confirmed_send_with_request_key(
    campaign_ui: AsyncClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "app.services.notification.quiet_hours_send_at", lambda _db: None
    )
    key = str(uuid4())
    parity._subscriber(db_session, email=f"api-retry-{key}@example.com")
    campaign = parity._campaign(db_session)
    campaign_id = campaign.id
    comms_campaigns.build_recipient_list(db_session, campaign_id=campaign_id)
    db_session.commit()
    path = f"/api/v1/campaigns/{campaign_id}/send"
    preview = await campaign_ui.get(f"{path}/preview", params={"batch_size": 1})
    assert preview.status_code == 200, preview.text
    token = preview.json()["confirmation_token"]
    assert token
    finish_read_transaction(db_session)

    headers = {"Idempotency-Key": key}
    params = {"confirmation_token": token, "batch_size": 1}
    first = await campaign_ui.post(path, headers=headers, params=params)
    assert first.status_code == 200, first.text
    assert first.json()["queued"] == 1
    replay = await campaign_ui.post(path, headers=headers, params=params)
    assert replay.status_code == 200, replay.text
    assert replay.json() == first.json()
    conflict = await campaign_ui.post(
        path, headers=headers, params={**params, "batch_size": 2}
    )
    assert conflict.status_code == 409
    assert "different campaign inputs" in conflict.text
