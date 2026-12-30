"""Exercise the editor with the real template and a stubbed command boundary."""

from contextlib import nullcontext
from dataclasses import replace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from jinja2 import ChoiceLoader, DictLoader
from sqlalchemy.orm import Session
from starlette.datastructures import FormData
from starlette.requests import Request
from starlette.responses import Response

from app.services.audit_adapter import AuditActor
from app.services.catalog_speed_schedule import SaveSchedulesResult, ScheduleOffer
from app.services.speed_schedule_worker import ExecutionSummary
from app.web.admin import catalog
from app.web.admin import catalog_speed_schedules as web


@pytest.fixture
def editor(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[Session, AuditActor, list[ScheduleOffer], Mock, Request]:
    db = Mock(spec=Session)
    actor = AuditActor.user(str(uuid4()), label="Test operator")
    offers = [
        ScheduleOffer(uuid4(), "Compact", 10.0, 5.0, 8, None, "v1"),
        ScheduleOffer(uuid4(), "Fiber", 20.0, 10.0, 4, None, "v2"),
    ]
    monkeypatch.setattr(web.schedules, "list_schedule_offers", lambda db: offers)
    monkeypatch.setattr(
        web.speed_schedule_worker,
        "execution_summary",
        Mock(
            return_value=ExecutionSummary(
                eligible=15,
                applied=8,
                pending=2,
                retries=3,
                restricted=1,
                unsupported=1,
                restoring=2,
            )
        ),
    )
    save = Mock(return_value=SaveSchedulesResult((offers[0].id, offers[1].id), (), 12))
    monkeypatch.setattr(web.schedules, "save_schedules", save)
    monkeypatch.setattr(
        web, "db_session_adapter", Mock(owner_command_session=lambda: nullcontext(db))
    )
    monkeypatch.setattr(web, "jwt_secret", lambda db: str(actor.actor_id))
    monkeypatch.setattr(
        catalog, "_base_context", lambda request, db, page: {"request": request}
    )
    env = catalog.templates.env
    assert env.loader is not None
    monkeypatch.setattr(
        env,
        "loader",
        ChoiceLoader(
            [
                DictLoader({"layouts/admin.html": "{% block content %}{% endblock %}"}),
                env.loader,
            ]
        ),
    )
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/admin/catalog/speed-schedules",
            "headers": [],
            "query_string": b"",
        }
    )
    return db, actor, offers, save, request


def test_bulk_preview_binds_staff_schedule_and_offer_versions(
    editor: tuple[Session, AuditActor, list[ScheduleOffer], Mock, Request],
) -> None:
    db, actor, offers, save, request = editor
    data = {
        "name": "Night Boost",
        "method": "multiply",
        "download": "2",
        "upload": "2",
        "start": "22:00",
        "end": "05:00",
        "timezone": "Africa/Lagos",
        "days": "0",
        "enabled": "yes",
    }
    chosen = [("offer", f"{o.id}:{o.version}") for o in offers]

    def submit(user: AuditActor = actor, **changes: str) -> Response:
        form = FormData([*chosen, *{**data, **changes}.items()])
        return web.schedule_submit(request=request, form=form, actor=user, db=db)

    assert submit(end="22:00").status_code == 422
    preview = submit()
    html = bytes(preview.body).decode()
    assert "12 active subscriptions" in html
    assert "160 Mbps down / 80 Mbps up" in html
    assert "Check spare capacity on each affected OLT, NAS and uplink" in html
    assert "Network updates across all offers" in html
    assert "2 are waiting to return to normal speeds" in html
    for label in ("Applied", "Pending", "Retrying", "Restricted", "Unsupported"):
        assert label in html
    assert "next day" in html
    assert "20.0 / 10.0" in html and "40.0 / 20.0" in html
    assert "_csrf_token" in html
    assert submit(action="save").status_code == 409
    data.update(
        action="save",
        confirmation=html.split('name="confirmation" value="')[1].split('"')[0],
    )
    assert submit(download="3").status_code == 409
    assert (
        submit(AuditActor.user(str(uuid4()), label="Another operator")).status_code
        == 409
    )
    offers[0] = replace(offers[0], version="changed")
    assert submit().status_code == 409
    save.assert_not_called()
    offers[0] = replace(offers[0], version="v1")
    assert submit().status_code == 303
    save.assert_called_once()
    command = save.call_args.kwargs["command"]
    assert command.actor == actor
    assert command.offer_versions == {o.id: o.version for o in offers}
    assert command.schedule.days == (0,)


def test_unavailable_offer_only_allows_confirmed_removal(
    editor: tuple[Session, AuditActor, list[ScheduleOffer], Mock, Request],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db, actor, offers, save, request = editor
    offers[0] = replace(
        offers[0], download_mbps=0, upload_mbps=0, can_enable=False, has_policy=True
    )
    monkeypatch.setattr(
        web.speed_schedule_worker,
        "execution_summary",
        Mock(return_value=ExecutionSummary()),
    )
    page = web.schedule_editor(request=request, db=db, offer_id=offers[0].id)
    html = bytes(page.body).decode()
    assert "No active logins" in html and "Review removal" in html
    assert "Removal only" in html and "Base speed unavailable" in html
    assert 'name="enabled" value="yes" checked' not in html
    choice = {"offer": f"{offers[0].id}:{offers[0].version}"}

    def submit(**fields: str) -> Response:
        return web.schedule_submit(
            request=request, db=db, actor=actor, form=FormData({**choice, **fields})
        )

    assert (
        submit(
            enabled="yes",
            name="Boost",
            method="multiply",
            download="2",
            upload="2",
            start="22:00",
            end="05:00",
            timezone="Africa/Lagos",
            days="0",
        ).status_code
        == 422
    )
    assert submit(action="save").status_code == 409
    preview = submit(action="preview")
    html = bytes(preview.body).decode()
    assert "Remove speed schedules" in html and "Base speed unavailable" in html
    assert "Additional bandwidth" not in html
    token = html.split('name="confirmation" value="')[1].split('"')[0]
    assert submit(enabled="yes", action="save", confirmation=token).status_code == 422
    save.assert_not_called()
    assert submit(action="save", confirmation=token).status_code == 303
    save.assert_called_once()
    assert not save.call_args.kwargs["command"].schedule.enabled
