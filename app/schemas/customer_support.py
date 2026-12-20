"""Customer-facing ticket and comment responses.

Customer routes use their own field lists, built here and nowhere else. Every
field of the shared ticket schemas must be decided in one of the two sets below
(a test enforces it), so a new field is never returned to customers by default.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.models.support import TicketChannel, TicketCommentAuthorType
from app.schemas.portal import CustomerSelfCareAction
from app.schemas.status_presentation import StatusPresentation
from app.schemas.support import TicketCommentRead, TicketRead

# --- Ticket ---------------------------------------------------------------

# Copied from the shared ticket schema as-is.
TICKET_PASSTHROUGH_FIELDS = frozenset(
    {
        "id",
        "number",
        "subscriber_id",
        "title",
        "status",
        "priority",
        "ticket_type",
        "channel",
        "due_at",
        "resolved_at",
        "closed_at",
        "created_at",
        "updated_at",
        "csat_rating",
        "status_presentation",
        "resolution_actions",
        "description_is_internal",
    }
)
# Returned, but rebuilt from the shared value under a customer rule.
TICKET_DERIVED_FIELDS = frozenset({"description", "attachments", "tags"})
# Keys kept for client compatibility; always null.
TICKET_NULLED_FIELDS = frozenset(
    {
        "customer_account_id",
        "lead_id",
        "customer_person_id",
        "created_by_person_id",
        "assigned_to_person_id",
        "technician_person_id",
        "ticket_manager_person_id",
        "site_coordinator_person_id",
        "service_team_id",
        "region",
        "ncc_category",
        "ncc_category_source",
        "ncc_subcategory",
        "ncc_subcategory_source",
        "metadata",
        "merged_into_ticket_id",
    }
)
# Not returned at all.
TICKET_WITHHELD_FIELDS = frozenset({"metadata_", "is_active"})

# --- Comment --------------------------------------------------------------

COMMENT_PASSTHROUGH_FIELDS = frozenset(
    {"id", "ticket_id", "author_type", "body", "created_at"}
)
COMMENT_DERIVED_FIELDS = frozenset({"attachments", "is_internal", "mentions"})
COMMENT_NULLED_FIELDS = frozenset({"author_person_id", "author_system_user_id"})

ATTACHMENT_FIELDS = ("stored_file_id", "file_name", "content_type", "file_size")


def customer_attachments(items: Any) -> list[dict[str, Any]]:
    """Keep only the file reference fields a customer needs; never storage keys."""
    if not isinstance(items, list | tuple):
        return []
    result: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, Mapping):
            continue
        entry = {k: item[k] for k in ATTACHMENT_FIELDS if item.get(k) is not None}
        if entry.get("stored_file_id") is not None:
            entry["stored_file_id"] = str(entry["stored_file_id"])
        if entry:
            result.append(entry)
    return result


class CustomerTicketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    number: str | None
    subscriber_id: UUID | None
    title: str
    description: str | None
    description_is_internal: bool
    status: str
    priority: str
    ticket_type: str | None
    channel: TicketChannel
    tags: list[str] = []
    attachments: list[dict] = []
    due_at: datetime | None
    resolved_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    csat_rating: int | None = None
    status_presentation: StatusPresentation
    resolution_actions: list[CustomerSelfCareAction]

    customer_account_id: UUID | None = None
    lead_id: UUID | None = None
    customer_person_id: UUID | None = None
    created_by_person_id: UUID | None = None
    assigned_to_person_id: UUID | None = None
    technician_person_id: UUID | None = None
    ticket_manager_person_id: UUID | None = None
    site_coordinator_person_id: UUID | None = None
    service_team_id: UUID | None = None
    region: str | None = None
    ncc_category: str | None = None
    ncc_category_source: str | None = None
    ncc_subcategory: str | None = None
    ncc_subcategory_source: str | None = None
    metadata: dict | None = None
    merged_into_ticket_id: UUID | None = None


class CustomerTicketCommentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    ticket_id: UUID
    author_type: TicketCommentAuthorType
    body: str
    is_internal: bool = False
    attachments: list[dict] = []
    mentions: list[dict] = []
    created_at: datetime
    author_person_id: UUID | None = None
    author_system_user_id: UUID | None = None


def customer_ticket(ticket: Any) -> CustomerTicketRead:
    """The one place a ticket becomes a customer-facing response."""
    staff = TicketRead.model_validate(ticket)
    values: dict[str, Any] = {
        name: getattr(staff, name) for name in TICKET_PASSTHROUGH_FIELDS
    }
    published = not staff.description_is_internal
    values["description"] = staff.description if published else None
    values["attachments"] = customer_attachments(staff.attachments) if published else []
    values["tags"] = []
    return CustomerTicketRead(**values)


def customer_ticket_comment(comment: Any) -> CustomerTicketCommentRead:
    """The one place a comment becomes a customer-facing response.

    Internal comments are never customer-visible; callers filter them out first.
    """
    staff = TicketCommentRead.model_validate(comment)
    values: dict[str, Any] = {
        name: getattr(staff, name) for name in COMMENT_PASSTHROUGH_FIELDS
    }
    values["attachments"] = customer_attachments(staff.attachments)
    return CustomerTicketCommentRead(**values)


def customer_ticket_list(response: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **response,
        "items": [customer_ticket(t) for t in response["items"]],
    }
