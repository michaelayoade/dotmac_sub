"""Customer ticket routes over HTTP: real token, real rows."""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import _CORE_ROUTER_SPECS, _DEFERRED_API_ROUTER_SPECS, _apply_router_spec
from app.models.auth import Session as AuthSession
from app.models.auth import SessionStatus
from app.models.support import Ticket, TicketAccessToken, TicketComment
from app.services import auth_dependencies, auth_flow

STAFF = "ZZSTAFF"
F1, F2 = str(uuid.uuid4()), str(uuid.uuid4())


def att(fid, name):
    return {
        "stored_file_id": fid,
        "file_name": name,
        "content_type": "image/png",
        "file_size": 3,
        "storage_key": STAFF + "/k",
    }


@pytest.fixture
def rig(db_session, subscriber):
    s = AuthSession(
        subscriber_id=subscriber.id,
        status=SessionStatus.active,
        token_hash="h" * 64,
        created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) + timedelta(hours=1),
    )
    staff = uuid.uuid4()
    mk = lambda **k: Ticket(
        subscriber_id=subscriber.id,
        region=STAFF,
        tags=[STAFF],
        metadata_={"n": STAFF, "ext_id": STAFF},
        ncc_category=STAFF,
        assigned_to_person_id=staff,
        service_team_id=staff,
        **k,
    )
    hidden = mk(
        title="hidden",
        description=STAFF + " secret",
        attachments=[att(F1, STAFF + ".png")],
    )
    public = mk(
        title="public",
        description="published text",
        description_is_internal=False,
        attachments=[att(F2, "ok.png")],
    )
    pending = mk(title="pending", description="x", status="pending_confirmation")
    pending_dispute = mk(
        title="pending2", description="x", status="pending_confirmation"
    )
    closed = mk(
        title="closed",
        description="x",
        status="closed",
        closed_at=datetime.now(UTC),
        resolved_at=datetime.now(UTC),
    )
    other = Ticket(title="other", description="x")
    db_session.add_all([s, hidden, public, pending, pending_dispute, closed, other])
    db_session.flush()
    for i in range(6):
        db_session.add(
            TicketComment(
                ticket_id=hidden.id,
                body=(STAFF if i % 2 == 0 else f"reply{i}"),
                is_internal=i % 2 == 0,
                author_type="staff",
                attachments=[att(F1, "c.png")],
                created_at=datetime(2026, 1, 1, i, tzinfo=UTC),
            )
        )
    db_session.commit()
    app = FastAPI()
    for spec in (*_CORE_ROUTER_SPECS, *_DEFERRED_API_ROUTER_SPECS):
        if spec[0] in ("app.api.me", "app.api.support"):
            _apply_router_spec(app, spec)

    def db():
        yield db_session

    app.dependency_overrides[get_db] = db
    app.dependency_overrides[auth_dependencies._get_db] = db
    tok = auth_flow._issue_access_token(
        db_session, str(subscriber.id), "subscriber", str(s.id)
    )
    ids = {
        k: str(v.id)
        for k, v in dict(
            hidden=hidden,
            public=public,
            pending=pending,
            pending_dispute=pending_dispute,
            closed=closed,
            other=other,
        ).items()
    }
    with TestClient(app) as c:
        c.headers["Authorization"] = "Bearer " + tok
        yield c, ids, staff


def test_customer_ticket_routes(rig):
    c, ids, staff = rig
    U = "/api/v1/me/support/tickets"
    lst = c.get(U)
    assert lst.status_code == 200, lst.text
    det = c.get(f"{U}/{ids['hidden']}")
    pub = c.get(f"{U}/{ids['public']}")
    com = c.get(f"{U}/{ids['hidden']}/comments")
    for r in (lst, det, pub, com):
        assert r.status_code == 200, r.text
        assert (
            STAFF not in r.text
            and str(staff) not in r.text
            and "storage_key" not in r.text
        )
    assert (
        pub.json()["description"] == "published text"
        and pub.json()["attachments"][0]["stored_file_id"] == F2
    )
    p1 = c.get(f"{U}/{ids['hidden']}/comments?limit=2").json()
    p2 = c.get(f"{U}/{ids['hidden']}/comments?limit=2&offset=2").json()
    assert [i["body"] for i in p1["items"] + p2["items"]] == [
        "reply1",
        "reply3",
        "reply5",
    ]
    assert c.get(f"{U}/{ids['other']}").status_code == 404
    assert c.get("/api/v1/support/tickets").status_code == 403
    c2 = TestClient(c.app)
    assert c2.get(U).status_code == 401


def test_customer_ticket_writes(rig):
    c, ids, _ = rig
    U = "/api/v1/me/support/tickets"
    r = c.post(U, data={"title": "mine", "description": "my words"})
    assert r.status_code == 201 and r.json()["description"] == "my words"
    r2 = c.post(f"{U}/{r.json()['id']}/comments", data={"body": "more"})
    assert r2.status_code == 201
    r3 = c.post(f"{U}/{ids['closed']}/rate", json={"rating": 5})
    assert (
        r3.status_code == 200 and r3.json()["csat_rating"] == 5 and STAFF not in r3.text
    )


def test_customer_ticket_resolution_responses(rig, db_session):
    c, ids, staff = rig
    U = "/api/v1/me/support/tickets"
    for action, key in (
        ("confirm-resolution", "pending"),
        ("dispute-resolution", "pending_dispute"),
    ):
        db_session.add(
            TicketAccessToken(
                ticket_id=uuid.UUID(ids[key]),
                token_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                purpose="resolution_confirm",
                is_active=True,
            )
        )
        db_session.commit()
        r = c.post(f"{U}/{ids[key]}/{action}", json={"reason": "again"})
        assert r.status_code == 200, r.text
        assert STAFF not in r.text and str(staff) not in r.text
        assert "storage_key" not in r.text and r.json()["metadata"] is None
