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
from app.web.admin import catalog
from app.web.admin import catalog_speed_schedules as web


def test_bulk_preview_binds_staff_schedule_and_offer_versions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db = Mock(spec=Session)
    actor = AuditActor.user(str(uuid4()), label="Test operator")
    offers = [
        ScheduleOffer(uuid4(), "Compact", 10.0, 5.0, 8, None, "v1"),
        ScheduleOffer(uuid4(), "Fiber", 20.0, 10.0, 4, None, "v2"),
    ]
    monkeypatch.setattr(web.schedules, "list_schedule_offers", lambda db: offers)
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
