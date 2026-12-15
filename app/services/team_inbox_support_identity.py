"""Bounded, trusted customer-identity projection for support consumers.

This is a Team Inbox read boundary.  Consumers (including AI orchestration)
receive DTOs only; they cannot select a tenant, ORM model, or arbitrary filter.

Two read shapes exist:

* ``resolve_customer_identity`` verifies against the Customer already linked
  to the conversation and never searches other Customers.
* ``find_claimed_account`` resolves one identifier a sender typed in chat to
  at most one active Customer.  Its projection is deliberately minimal and is
  a *claim*, never a link: only the contact-resolution owner may link a
  conversation, and only after the sender confirms the account name or a
  reseller ownership check passes.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.subscriber import Subscriber
from app.models.team_inbox import InboxConversation
from app.services import customer_identity_resolution


class CustomerIdentifierKind(StrEnum):
    inbox_linked = "inbox_linked"
    phone = "phone"
    email = "email"
    account_number = "account_number"


class CustomerIdentityStatus(StrEnum):
    found = "found"
    not_found = "not_found"
    ambiguous = "ambiguous"
    unauthorized = "unauthorized"
    unavailable = "unavailable"


@dataclass(frozen=True, slots=True)
class SupportReadContext:
    """Application-authenticated scope; never constructed from model output."""

    conversation_id: UUID
    actor_person_id: UUID | None
    can_read_support_context: bool


@dataclass(frozen=True, slots=True)
class CustomerIdentityQuery:
    context: SupportReadContext
    identifier_kind: CustomerIdentifierKind
    identifier_value: str | None = None


@dataclass(frozen=True, slots=True)
class CustomerIdentityProjection:
    subscriber_id: UUID
    display_name: str | None
    account_number: str | None
    status: str


@dataclass(frozen=True, slots=True)
class CustomerIdentityResult:
    status: CustomerIdentityStatus
    customer: CustomerIdentityProjection | None = None


def _normalized(value: str | None) -> str | None:
    value = str(value or "").strip()
    return value.lower() if value else None


def resolve_customer_identity(
    db: Session, query: CustomerIdentityQuery
) -> CustomerIdentityResult:
    """Resolve only a conversation-linked customer or a verified exact identifier.

    The conversation is the trusted scope: an identifier may resolve only to the
    subscriber already linked to that conversation.  This deliberately avoids a
    cross-customer directory/search API while preserving exact verification.
    """
    if not query.context.can_read_support_context:
        return CustomerIdentityResult(CustomerIdentityStatus.unauthorized)
    conversation = db.get(
        InboxConversation, query.context.conversation_id, populate_existing=True
    )
    if conversation is None:
        return CustomerIdentityResult(CustomerIdentityStatus.unavailable)
    if conversation.subscriber_id is None:
        return CustomerIdentityResult(CustomerIdentityStatus.not_found)
    subscriber = db.get(Subscriber, conversation.subscriber_id, populate_existing=True)
    if subscriber is None or not subscriber.is_active:
        return CustomerIdentityResult(CustomerIdentityStatus.unavailable)
    if query.identifier_kind is CustomerIdentifierKind.inbox_linked:
        matched = True
    else:
        value = _normalized(query.identifier_value)
        if value is None:
            return CustomerIdentityResult(CustomerIdentityStatus.not_found)
        fields = {
            CustomerIdentifierKind.phone: _normalized(subscriber.phone),
            CustomerIdentifierKind.email: _normalized(subscriber.email),
            CustomerIdentifierKind.account_number: _normalized(
                subscriber.account_number
            ),
        }
        matched = fields.get(query.identifier_kind) == value
    if not matched:
        return CustomerIdentityResult(CustomerIdentityStatus.not_found)
    return CustomerIdentityResult(
        CustomerIdentityStatus.found,
        CustomerIdentityProjection(
            subscriber_id=subscriber.id,
            display_name=subscriber.display_name,
            account_number=subscriber.account_number or subscriber.subscriber_number,
            status=str(subscriber.status.value),
        ),
    )


class ConversationSenderKind(StrEnum):
    """Who the trusted channel endpoint says is writing."""

    linked_customer = "linked_customer"
    reseller = "reseller"
    shared_number = "shared_number"
    unknown = "unknown"


@dataclass(frozen=True, slots=True)
class ConversationSender:
    kind: ConversationSenderKind
    reseller_id: UUID | None = None


# Contact-resolution statuses recorded on the conversation by the channel
# receiver.  ``ambiguous`` means the sender endpoint matched several records.
_RESELLER_RESOLUTION_STATUSES = frozenset({"linked_reseller"})
_SHARED_RESOLUTION_STATUSES = frozenset({"ambiguous"})


def classify_conversation_sender(
    db: Session, context: SupportReadContext
) -> ConversationSender:
    """Classify the sender from the conversation's own contact resolution.

    Only the channel endpoint evidence recorded at receipt is used; nothing the
    sender typed can change the classification.
    """

    if not context.can_read_support_context:
        return ConversationSender(ConversationSenderKind.unknown)
    conversation = db.get(InboxConversation, context.conversation_id)
    if conversation is None:
        return ConversationSender(ConversationSenderKind.unknown)
    resolution = dict((conversation.metadata_ or {}).get("contact_resolution") or {})
    status = str(resolution.get("status") or "")
    reseller_id = _uuid_or_none(resolution.get("reseller_id"))
    if status in _RESELLER_RESOLUTION_STATUSES and reseller_id is not None:
        return ConversationSender(ConversationSenderKind.reseller, reseller_id)
    if conversation.subscriber_id is not None:
        return ConversationSender(ConversationSenderKind.linked_customer)
    if status in _SHARED_RESOLUTION_STATUSES:
        return ConversationSender(ConversationSenderKind.shared_number)
    return ConversationSender(ConversationSenderKind.unknown)


class ClaimedAccountStatus(StrEnum):
    found = "found"
    not_found = "not_found"
    ambiguous = "ambiguous"
    not_reseller_customer = "not_reseller_customer"
    unauthorized = "unauthorized"
    unavailable = "unavailable"


@dataclass(frozen=True, slots=True)
class ClaimedAccountQuery:
    """One identifier a sender typed, optionally scoped to a reseller's book."""

    context: SupportReadContext
    identifier_kind: CustomerIdentifierKind
    identifier_value: str
    reseller_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class ClaimedAccountProjection:
    """The minimum needed to confirm and route a claim.

    ``account_name`` exists only so the engine can ask "is this your account?";
    it must never be forwarded to a model prompt.
    """

    subscriber_id: UUID
    account_number: str | None
    account_name: str
    reseller_id: UUID | None
    subscriber_status: str


@dataclass(frozen=True, slots=True)
class ClaimedAccountResult:
    status: ClaimedAccountStatus
    account: ClaimedAccountProjection | None = None


_CLAIMABLE_IDENTIFIER_KINDS = frozenset(
    {
        CustomerIdentifierKind.account_number,
        CustomerIdentifierKind.phone,
        CustomerIdentifierKind.email,
    }
)


def find_claimed_account(
    db: Session, query: ClaimedAccountQuery
) -> ClaimedAccountResult:
    """Resolve a typed identifier to at most one active Customer.

    Portal/account IDs match ``account_number`` or ``subscriber_number``
    exactly (case-insensitive).  Phone and email use the canonical customer
    identity resolver and accept only a confident, non-ambiguous match.  A
    reseller-scoped query accepts only a Customer owned by that reseller.
    """

    if not query.context.can_read_support_context:
        return ClaimedAccountResult(ClaimedAccountStatus.unauthorized)
    if query.identifier_kind not in _CLAIMABLE_IDENTIFIER_KINDS:
        return ClaimedAccountResult(ClaimedAccountStatus.unauthorized)
    value = str(query.identifier_value or "").strip()
    if not value or len(value) > 255:
        return ClaimedAccountResult(ClaimedAccountStatus.not_found)
    if db.get(InboxConversation, query.context.conversation_id) is None:
        return ClaimedAccountResult(ClaimedAccountStatus.unavailable)

    subscriber: Subscriber | None
    if query.identifier_kind is CustomerIdentifierKind.account_number:
        lowered = value.lower()
        rows = list(
            db.scalars(
                select(Subscriber)
                .where(
                    Subscriber.is_active.is_(True),
                    or_(
                        func.lower(Subscriber.account_number) == lowered,
                        func.lower(Subscriber.subscriber_number) == lowered,
                    ),
                )
                .limit(3)
            ).all()
        )
        distinct = {row.id: row for row in rows}
        if not distinct:
            return ClaimedAccountResult(ClaimedAccountStatus.not_found)
        if len(distinct) > 1:
            return ClaimedAccountResult(ClaimedAccountStatus.ambiguous)
        subscriber = next(iter(distinct.values()))
    else:
        resolution = customer_identity_resolution.resolve_customer_identity(
            db,
            value,
            channel_hint=(
                "email"
                if query.identifier_kind is CustomerIdentifierKind.email
                else None
            ),
        )
        if resolution.ambiguous:
            return ClaimedAccountResult(ClaimedAccountStatus.ambiguous)
        if (
            not resolution.allows_sensitive_automation
            or resolution.subscriber_id is None
        ):
            return ClaimedAccountResult(ClaimedAccountStatus.not_found)
        subscriber = db.get(Subscriber, resolution.subscriber_id)
        if subscriber is None or not subscriber.is_active:
            return ClaimedAccountResult(ClaimedAccountStatus.not_found)

    if query.reseller_id is not None and subscriber.reseller_id != query.reseller_id:
        return ClaimedAccountResult(ClaimedAccountStatus.not_reseller_customer)
    return ClaimedAccountResult(
        ClaimedAccountStatus.found,
        ClaimedAccountProjection(
            subscriber_id=subscriber.id,
            account_number=subscriber.account_number or subscriber.subscriber_number,
            account_name=_account_name(subscriber),
            reseller_id=subscriber.reseller_id,
            subscriber_status=str(subscriber.status.value),
        ),
    )


def _account_name(subscriber: Subscriber) -> str:
    """Full account name: the company for business accounts, else the person."""

    personal = " ".join(
        part
        for part in (subscriber.first_name, subscriber.last_name)
        if str(part or "").strip()
    )
    candidates = (
        (subscriber.company_name, subscriber.display_name, personal)
        if subscriber.is_business
        else (personal, subscriber.display_name, subscriber.company_name)
    )
    for candidate in candidates:
        name = " ".join(str(candidate or "").split())
        if name:
            return name[:160]
    return "this account"


def _uuid_or_none(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None
