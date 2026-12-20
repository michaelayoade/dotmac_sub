"""Customer ticket responses use their own field list (app/schemas/customer_support.py)."""

import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.encoders import jsonable_encoder

from app.api import me as me_api
from app.models.support import Ticket, TicketComment
from app.schemas import customer_support as cs
from app.schemas.support import TicketCommentRead, TicketRead

# Keys the installed mobile apps read (mobile/lib/src/models/ticket.dart).
APP_TICKET_KEYS = {
    "id", "number", "title", "description", "status", "status_presentation",
    "priority", "ticket_type", "channel", "tags", "attachments", "created_at",
    "updated_at", "resolved_at", "closed_at", "csat_rating", "resolution_actions",
}  # fmt: skip
APP_COMMENT_KEYS = {
    "id", "ticket_id", "author_type", "body", "is_internal", "attachments",
    "created_at",
}  # fmt: skip

STAFF_ID = str(uuid.uuid4())
STAFF_VALUES = (
    "internal-only-text",
    "internal-file.pdf",
    "internal-storage-key",
    "staff-meta-value",
    STAFF_ID,
)


def _attachment(name, stored=None):
    return {
        "file_name": name,
        "content_type": "application/pdf",
        "file_size": 10,
        "storage_key": "internal-storage-key/" + name,
        "stored_file_id": str(stored or uuid.uuid4()),
    }


def _ticket(subscriber_id, *, internal=True, description="internal-only-text"):
    now = datetime.now(UTC)
    return Ticket(
        id=uuid.uuid4(),
        number="T-1",
        subscriber_id=uuid.UUID(subscriber_id),
        customer_person_id=uuid.UUID(STAFF_ID),
        created_by_person_id=uuid.UUID(STAFF_ID),
        assigned_to_person_id=uuid.UUID(STAFF_ID),
        technician_person_id=uuid.UUID(STAFF_ID),
        title="No internet",
        description=description,
        description_is_internal=internal,
        region="staff-region",
        status="open",
        priority="normal",
        ticket_type="support",
        ncc_category="staff-meta-value",
        ncc_category_source="staff-meta-value",
        channel="web",
        tags=["staff-meta-value"],
        metadata_={"note": "staff-meta-value", "csat": {"rating": 4}},
        attachments=[_attachment("internal-file.pdf")],
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _comment(ticket, *, internal=False, body="public reply"):
    return TicketComment(
        id=uuid.uuid4(),
        ticket_id=ticket.id,
        author_person_id=uuid.UUID(STAFF_ID),
        author_type="staff",
        author_system_user_id=uuid.UUID(STAFF_ID),
        body=body,
        is_internal=internal,
        attachments=[_attachment("reply.pdf")],
        created_at=datetime.now(UTC),
    )


def _principal():
    return {"principal_type": "subscriber", "subscriber_id": str(uuid.uuid4())}


def _wire(model):
    """What the client receives after response_model serialisation."""
    return json.loads(json.dumps(jsonable_encoder(model)))


def _only_customer_fields(payload):
    text = json.dumps(payload)
    for marker in STAFF_VALUES:
        assert marker not in text, marker


@pytest.fixture
def patched(monkeypatch):
    monkeypatch.setattr(
        me_api.db_session_adapter, "release_read_transaction", lambda db: None
    )
    return monkeypatch


def _serve_ticket(monkeypatch, ticket):
    monkeypatch.setattr(me_api.support_service.tickets, "get", lambda db, tid: ticket)


def test_detail_hides_internal_description_and_staff_fields(patched):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"])
    _serve_ticket(patched, ticket)
    data = _wire(me_api.my_ticket("t", db=None, principal=principal))
    _only_customer_fields(data)
    assert data["description"] is None
    assert data["attachments"] == []
    assert data["tags"] == []
    assert data["metadata"] is None
    assert data["assigned_to_person_id"] is None
    assert data["ncc_category"] is None
    assert data["csat_rating"] == 4
    assert APP_TICKET_KEYS <= data.keys()


def test_detail_public_description_still_appears(patched):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"], internal=False, description="hello")
    _serve_ticket(patched, ticket)
    data = _wire(me_api.my_ticket("t", db=None, principal=principal))
    assert data["description"] == "hello"
    assert [a["file_name"] for a in data["attachments"]] == ["internal-file.pdf"]
    assert "storage_key" not in data["attachments"][0]
    assert data["attachments"][0]["stored_file_id"]


def test_list_uses_customer_response(patched):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"])
    patched.setattr(
        me_api.support_service.tickets,
        "list_response",
        lambda db, **kw: {"items": [ticket], "count": 1, "limit": 50, "offset": 0},
    )
    out = me_api.my_tickets(
        status=None, order_by="created_at", order_dir="desc", limit=50,
        offset=0, db=None, principal=principal,
    )  # fmt: skip
    data = _wire(out)
    _only_customer_fields(data)
    assert data["count"] == 1
    assert APP_TICKET_KEYS <= data["items"][0].keys()


def test_create_returns_customer_response_and_own_ticket_unchanged(patched):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"], internal=False, description="mine")
    patched.setattr(
        me_api.support_service.tickets, "create", lambda db, p, **kw: ticket
    )
    out = me_api.my_create_ticket(
        request=None, title="No internet", description="mine", priority="normal",
        ticket_type=None, attachments=[], db=None, principal=principal,
    )  # fmt: skip
    data = _wire(out)
    assert data["description"] == "mine"
    assert data["title"] == "No internet"
    assert data["status"] == "open"
    assert data["metadata"] is None
    assert APP_TICKET_KEYS <= data.keys()


@pytest.mark.parametrize("route", ["rate", "confirm", "dispute"])
def test_resolution_routes_use_customer_response(patched, route):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"])
    _serve_ticket(patched, ticket)
    svc = me_api.support_service.tickets
    patched.setattr(svc, "set_satisfaction", lambda db, t, **kw: t)
    patched.setattr(svc, "respond_to_resolution_for_customer", lambda db, t, **kw: t)
    if route == "rate":
        out = me_api.my_rate_ticket(
            "t",
            me_api.TicketSatisfactionRequest(rating=5),
            db=None,
            principal=principal,
        )
    elif route == "confirm":
        out = me_api.my_confirm_ticket_resolution("t", db=None, principal=principal)
    else:
        out = me_api.my_dispute_ticket_resolution(
            "t", me_api.TicketResolutionDisputeRequest(reason="x"),
            db=None, principal=principal,
        )  # fmt: skip
    data = _wire(out)
    _only_customer_fields(data)
    assert APP_TICKET_KEYS <= data.keys()


def test_comment_list_and_create_hide_staff_fields(patched):
    principal = _principal()
    ticket = _ticket(principal["subscriber_id"])
    _serve_ticket(patched, ticket)
    comment = _comment(ticket)
    seen = {}

    def fake_list(db, tid, limit=100, offset=0, include_internal=True):
        seen["include_internal"] = include_internal
        return [comment]

    patched.setattr(me_api.support_service.ticket_comments, "list", fake_list)
    out = me_api.my_ticket_comments(
        "t", limit=100, offset=0, db=None, principal=principal
    )
    data = _wire(out)
    assert seen["include_internal"] is False
    _only_customer_fields(data)
    item = data["items"][0]
    assert APP_COMMENT_KEYS <= item.keys()
    assert item["author_person_id"] is None
    assert item["mentions"] == []
    assert item["body"] == "public reply"
    assert "storage_key" not in item["attachments"][0]

    patched.setattr(
        me_api.support_service.tickets, "create_comment", lambda *a, **kw: comment
    )
    created = _wire(
        me_api.my_add_ticket_comment(
            "t", request=None, body="x", attachments=[], db=None, principal=principal
        )
    )
    _only_customer_fields(created)
    assert APP_COMMENT_KEYS <= created.keys()


def test_comment_paging_filters_internal_in_query():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.services import support as support_service

    # Compile-only: the filter must be part of the query, not applied after paging.
    session = Session(create_engine("sqlite://"))
    captured = {}
    orig = support_service.apply_pagination

    def spy(query, limit, offset):
        captured["sql"] = str(query)
        raise RuntimeError("stop")

    support_service.apply_pagination = spy
    try:
        with pytest.raises(RuntimeError):
            support_service.ticket_comments.list(
                session, str(uuid.uuid4()), include_internal=False
            )
    finally:
        support_service.apply_pagination = orig
    assert "is_internal" in captured["sql"]


# --- allow-list guards ---------------------------------------------------------


def _staff_ticket_fields():
    return set(TicketRead.model_fields) | set(TicketRead.model_computed_fields)


def test_every_staff_ticket_field_has_a_customer_decision():
    decided = (
        cs.TICKET_PASSTHROUGH_FIELDS
        | cs.TICKET_DERIVED_FIELDS
        | cs.TICKET_NULLED_FIELDS
        | cs.TICKET_WITHHELD_FIELDS
    )
    # The staff schema serialises metadata_ under the alias "metadata".
    staff = _staff_ticket_fields() | {"metadata"}
    assert staff <= decided, f"undecided staff fields: {sorted(staff - decided)}"


def test_customer_ticket_only_has_decided_fields():
    exposed = (
        cs.TICKET_PASSTHROUGH_FIELDS
        | cs.TICKET_DERIVED_FIELDS
        | cs.TICKET_NULLED_FIELDS
    )
    assert set(cs.CustomerTicketRead.model_fields) == exposed


def test_every_staff_comment_field_has_a_customer_decision():
    decided = (
        cs.COMMENT_PASSTHROUGH_FIELDS
        | cs.COMMENT_DERIVED_FIELDS
        | cs.COMMENT_NULLED_FIELDS
    )
    staff = set(TicketCommentRead.model_fields) | {"mentions"}
    assert staff <= decided, f"undecided staff fields: {sorted(staff - decided)}"
    assert set(cs.CustomerTicketCommentRead.model_fields) == decided
