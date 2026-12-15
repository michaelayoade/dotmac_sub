from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from uuid import UUID, uuid5

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.models.audit import AuditActorType
from app.models.organization import Organization
from app.models.party import (
    Party,
    PartyContactPoint,
    PartyContactPointType,
    PartyIdentityStatus,
    PartyRelationship,
    PartyRelationshipStatus,
    PartyRelationshipType,
)
from app.models.sales import Lead, LeadStatus
from app.models.subscriber import Reseller, Subscriber
from app.models.system_user import SystemUser
from app.models.team_inbox import (
    InboxContactLink,
    InboxConversation,
    InboxConversationLeadLink,
    InboxConversationParticipant,
    InboxMessage,
    InboxMessageDirection,
    InboxParticipantAdmissionSource,
)
from app.services import party as party_service
from app.services import (
    staff_provisioning,
    system_user_assignments,
    team_inbox_participants,
)
from app.services.audit_adapter import AuditActor, stage_audit_event
from app.services.common import coerce_uuid
from app.services.domain_errors import DomainError
from app.services.events import emit_event
from app.services.events.types import EventType
from app.services.owner_commands import (
    CommandContext,
    OwnerCommandDefinition,
    execute_owner_command,
    execute_owner_savepoint,
    owner_command_active,
)
from app.services.session_hooks import run_after_commit
from app.services.team_inbox_channel_receive import _normalize_contact

logger = logging.getLogger(__name__)


class ContactLinkError(DomainError, ValueError):
    def __init__(
        self,
        message: str,
        *,
        suffix: str = "command_rejected",
        details: dict[str, object] | None = None,
    ) -> None:
        super().__init__(
            code=f"communications.team_inbox_contact_resolution.{suffix}",
            message=message,
            details=details,
        )


class ConversationContactLinkError(ContactLinkError):
    def __init__(self, message: str = "Conversation not found.") -> None:
        super().__init__(message, suffix="conversation_not_found")


class ContactLinkTargetType(StrEnum):
    subscriber = "subscriber"
    reseller = "reseller"


class ContactLinkSource(StrEnum):
    manual_inbox_conversation = "manual_inbox_conversation"
    lead_conversion = "lead_conversion"
    reviewed_repair = "reviewed_repair"


class ContactLinkDisposition(StrEnum):
    created = "created"
    reused = "reused"
    replaced = "replaced"
    repaired = "repaired"


@dataclass(frozen=True, slots=True)
class ContactLinkTarget:
    target_type: ContactLinkTargetType
    target_id: UUID


@dataclass(frozen=True, slots=True)
class LinkConversationContactCommand:
    context: CommandContext
    conversation_id: UUID
    target: ContactLinkTarget
    actor_person_id: UUID | None
    source: ContactLinkSource
    note: str | None = None
    expected_active_link_id: UUID | None = None
    check_expected_active_link: bool = False
    expected_identity_evidence_digest: str | None = None


@dataclass(frozen=True, slots=True)
class HistoricalContactRepairResult:
    scanned: int
    repaired_conversation_ids: tuple[UUID, ...]
    next_created_at: datetime | None
    next_conversation_id: UUID | None
    has_more: bool


@dataclass(frozen=True, slots=True)
class RepairContactLinkHistoryCommand:
    context: CommandContext
    contact_link_id: UUID
    source_conversation_id: UUID
    after_created_at: datetime
    after_conversation_id: UUID
    limit: int = 200


class CustomerLinkOptionSource(StrEnum):
    suggested = "suggested"
    search = "search"


class IdentityEvidenceDisposition(StrEnum):
    """Authoritative endpoint evidence, deliberately separate from discovery."""

    no_match = "no_match"
    exact_match = "exact_match"
    ambiguous_match = "ambiguous_match"


class IdentityEvidenceSubjectKind(StrEnum):
    customer = "customer"
    reseller = "reseller"
    lead_party = "lead_party"
    party = "party"


@dataclass(frozen=True, slots=True)
class ObservedInboundIdentity:
    channel_type: str
    normalized_endpoint: str
    provider: str | None
    provider_account_id: str | None
    external_subject_id: str | None

    @property
    def provider_account_scope(self) -> str:
        return self.provider_account_id or "default"


@dataclass(frozen=True, slots=True)
class IdentityEvidenceSubject:
    kind: IdentityEvidenceSubjectKind
    party_id: UUID | None
    subject_id: UUID
    party_contact_point_id: UUID | None = None
    lead_ids: tuple[UUID, ...] = ()


@dataclass(frozen=True, slots=True)
class IdentityEvidence:
    disposition: IdentityEvidenceDisposition
    identity: ObservedInboundIdentity
    subjects: tuple[IdentityEvidenceSubject, ...]
    authoritative_party_ids: tuple[UUID, ...]
    conflict_reason: str | None = None

    @property
    def exact_party_id(self) -> UUID | None:
        if (
            self.disposition is IdentityEvidenceDisposition.exact_match
            and len(self.authoritative_party_ids) == 1
        ):
            return self.authoritative_party_ids[0]
        return None

    @property
    def exact_party_contact_point_id(self) -> UUID | None:
        if self.exact_party_id is None:
            return None
        point_ids = {
            item.party_contact_point_id
            for item in self.subjects
            if item.party_id == self.exact_party_id
            and item.party_contact_point_id is not None
        }
        return min(point_ids, default=None, key=str)


class IdentityCorrectionStatus(StrEnum):
    open = "open"
    cleared = "cleared"
    resolved_existing = "resolved_existing"


@dataclass(frozen=True, slots=True)
class IdentityReviewLead:
    id: UUID
    title: str


@dataclass(frozen=True, slots=True)
class IdentityReviewMatch:
    party_id: UUID
    display_name: str
    customer_id: UUID | None
    editable_customer_id: UUID | None
    reseller_id: UUID | None
    can_remove_directly: bool
    leads: tuple[IdentityReviewLead, ...]
    editable_leads: tuple[IdentityReviewLead, ...]
    contact_point_ids: tuple[UUID, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class IdentityReview:
    conversation_id: UUID
    disposition: IdentityEvidenceDisposition
    channel_type: str
    endpoint: str
    conflict_reason: str | None
    evidence_digest: str
    matches: tuple[IdentityReviewMatch, ...]
    correction_status: IdentityCorrectionStatus | None
    correction_reason: str | None


@dataclass(frozen=True, slots=True)
class RequestIdentityCorrectionCommand:
    context: CommandContext
    conversation_id: UUID
    actor_system_user_id: UUID
    expected_evidence_digest: str
    reason: str


@dataclass(frozen=True, slots=True)
class ClearIdentityCorrectionCommand:
    context: CommandContext
    conversation_id: UUID
    actor_system_user_id: UUID
    reason: str


@dataclass(frozen=True, slots=True)
class RemoveIncorrectPartyContactCommand:
    context: CommandContext
    conversation_id: UUID
    contact_point_id: UUID
    actor_system_user_id: UUID
    expected_evidence_digest: str
    reason: str


@dataclass(frozen=True, slots=True)
class IdentityCorrectionOutcome:
    conversation_id: UUID
    status: IdentityCorrectionStatus
    replayed: bool


@dataclass(frozen=True, slots=True)
class IdentityCorrectionQueueItem:
    conversation_id: UUID
    subject: str
    channel_type: str
    requested_at: str
    reason: str


class LeadEndpointRepairDisposition(StrEnum):
    already_correct = "already_correct"
    safe_bind_existing_point = "safe_bind_existing_point"
    safe_create_point = "safe_create_point"
    conflict_requires_review = "conflict_requires_review"


@dataclass(frozen=True, slots=True)
class LeadEndpointRepairFinding:
    conversation_id: UUID
    lead_id: UUID
    party_id: UUID
    channel_type: str
    inbound_endpoint: str
    provider_account_scope: str
    existing_party_contact_points: tuple[UUID, ...]
    disposition: LeadEndpointRepairDisposition
    proposed_action: str


@dataclass(frozen=True, slots=True)
class RepairInboxLeadEndpointsCommand:
    context: CommandContext
    dry_run: bool = True
    limit: int = 5000


@dataclass(frozen=True, slots=True)
class RepairInboxLeadEndpointsOutcome:
    examined: int
    already_correct: int
    safe_candidates: int
    repaired: int
    conflicts: int
    errors: int
    findings: tuple[LeadEndpointRepairFinding, ...]


@dataclass(frozen=True, slots=True)
class LeadIdentityCollision:
    channel_type: str
    normalized_endpoint: str
    provider: str | None
    provider_account_id: str | None
    external_subject_id: str | None
    party_ids: tuple[UUID, ...]
    lead_ids: tuple[UUID, ...]
    disposition: LeadEndpointRepairDisposition


@dataclass(frozen=True, slots=True)
class LeadIdentityCollisionPreview:
    examined_contact_points: int
    collisions: tuple[LeadIdentityCollision, ...]


_INBOX_PARTY_CONTACT_CHANNELS = {
    "email": PartyContactPointType.email.value,
    "whatsapp": PartyContactPointType.whatsapp.value,
    "facebook_messenger": PartyContactPointType.facebook_messenger.value,
    "instagram_dm": PartyContactPointType.instagram_dm.value,
}

_ROUTABLE_CONTACT_RELATIONSHIPS = {
    PartyRelationshipType.contact_for.value,
    PartyRelationshipType.billing_contact_for.value,
    PartyRelationshipType.technical_contact_for.value,
    PartyRelationshipType.emergency_contact_for.value,
}


@dataclass(frozen=True)
class ContactLinkResult:
    contact_link_id: UUID
    channel_type: str
    normalized_contact: str
    subscriber_id: UUID | None
    reseller_id: UUID | None
    previous_link_ids_deactivated: tuple[UUID, ...]
    repaired_conversation_ids: tuple[UUID, ...]
    disposition: ContactLinkDisposition
    replayed: bool


@dataclass(frozen=True, slots=True)
class AssociateRepresentedCustomerCommand:
    conversation_id: UUID
    participant_id: UUID
    subscriber_id: UUID
    actor_person_id: UUID | None
    reason: str


@dataclass(frozen=True, slots=True)
class RepresentedCustomerAssociation:
    conversation_id: UUID
    participant_id: UUID
    subscriber_id: UUID
    already_linked: bool


@dataclass(frozen=True, slots=True)
class CustomerLinkOptionsQuery:
    conversation_id: UUID
    search_text: str | None = None
    limit: int = 8


@dataclass(frozen=True, slots=True)
class CustomerLinkOption:
    customer_id: UUID
    label: str
    source: CustomerLinkOptionSource


@dataclass(frozen=True, slots=True)
class CustomerLinkOptionsPage:
    items: tuple[CustomerLinkOption, ...]
    count: int
    limit: int


OWNER = "communications.team_inbox_contact_resolution"
_CONTACT_LINK_COMMAND = OwnerCommandDefinition(
    owner=OWNER,
    concern="reviewed contact association and projection repair",
    name="execute_team_inbox_contact_link_command",
)
_IDENTITY_CORRECTION_COMMAND = OwnerCommandDefinition(
    owner=OWNER,
    concern="reviewed Inbox identity correction requests",
    name="execute_inbox_identity_correction",
)


def _subscriber_label(row: Subscriber) -> str:
    full_name = " ".join(
        part for part in [row.first_name, row.last_name] if part
    ).strip()
    label = (
        row.display_name or row.company_name or full_name or row.email or str(row.id)
    )
    extras = [
        row.account_number,
        row.subscriber_number,
        row.email,
        row.phone,
        getattr(row.status, "value", row.status),
    ]
    suffix = " · ".join(str(item) for item in extras if item)
    return f"{label} ({suffix})" if suffix else label


def _reseller_label(row: Reseller) -> str:
    extras = [row.code, row.contact_email, row.contact_phone]
    suffix = " · ".join(str(item) for item in extras if item)
    return f"{row.name} ({suffix})" if suffix else row.name


def _organization_label(row: Organization) -> str:
    label = row.name or row.legal_name or row.domain or str(row.id)
    extras = [row.legal_name, row.domain, row.email, row.phone, row.account_status]
    suffix = " Â· ".join(str(item) for item in extras if item and item != label)
    return f"{label} ({suffix})" if suffix else label


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _conversation_customer_terms(conversation: InboxConversation) -> tuple[str, ...]:
    metadata = (
        conversation.metadata_ if isinstance(conversation.metadata_, dict) else {}
    )
    values: list[object] = [
        conversation.contact_address,
        metadata.get("contact_name"),
        conversation.subject,
        conversation.external_thread_id,
    ]
    resolution = metadata.get("contact_resolution")
    if isinstance(resolution, dict):
        values.extend(
            (
                resolution.get("normalized_contact"),
                resolution.get("subscriber_id"),
            )
        )
        matched_ids = resolution.get("matched_subscriber_ids")
        if isinstance(matched_ids, list):
            values.extend(matched_ids)

    terms: list[str] = []
    for value in values:
        term = str(value or "").strip()
        if len(term) >= 3 and term not in terms:
            terms.append(term)
    return tuple(terms[:8])


def _subscriber_search_conditions(
    terms: tuple[str, ...],
) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    for term in terms:
        try:
            customer_id = UUID(term)
        except ValueError:
            customer_id = None
        if customer_id is not None:
            conditions.append(Subscriber.id == customer_id)
            continue

        escaped = _escape_like(term)
        like = f"%{escaped}%"
        conditions.extend(
            [
                Subscriber.email.ilike(like, escape="\\"),
                Subscriber.phone.ilike(like, escape="\\"),
                Subscriber.first_name.ilike(like, escape="\\"),
                Subscriber.last_name.ilike(like, escape="\\"),
                Subscriber.display_name.ilike(like, escape="\\"),
                Subscriber.company_name.ilike(like, escape="\\"),
                Subscriber.legal_name.ilike(like, escape="\\"),
                Subscriber.account_number.ilike(like, escape="\\"),
                Subscriber.subscriber_number.ilike(like, escape="\\"),
            ]
        )

    if len(terms) == 1:
        words = terms[0].split()
        if len(words) >= 2:
            first = f"%{_escape_like(words[0])}%"
            remainder = f"%{_escape_like(' '.join(words[1:]))}%"
            conditions.append(
                and_(
                    Subscriber.first_name.ilike(first, escape="\\"),
                    Subscriber.last_name.ilike(remainder, escape="\\"),
                )
            )
    return conditions


def customer_link_options(
    db: Session,
    *,
    query: CustomerLinkOptionsQuery,
) -> CustomerLinkOptionsPage:
    """Return bounded Customer suggestions or a search over only entered text."""

    limit = max(1, min(query.limit, 8))
    conversation = db.get(InboxConversation, query.conversation_id)
    if conversation is None or not conversation.is_active:
        raise ConversationContactLinkError("Conversation not found.")

    if query.search_text is None:
        terms = _conversation_customer_terms(conversation)
        source = CustomerLinkOptionSource.suggested
    else:
        search_text = query.search_text.strip()
        if len(search_text) < 2:
            raise ContactLinkError("Enter at least two characters to search Customers.")
        if len(search_text) > 120:
            raise ContactLinkError("Customer search text is too long.")
        terms = (search_text,)
        source = CustomerLinkOptionSource.search

    conditions = _subscriber_search_conditions(terms)
    if not conditions:
        return CustomerLinkOptionsPage(items=(), count=0, limit=limit)

    statement = select(Subscriber).where(
        Subscriber.is_active.is_(True),
        or_(*conditions),
    )
    if source is CustomerLinkOptionSource.suggested:
        statement = statement.order_by(
            Subscriber.updated_at.desc().nullslast(),
            Subscriber.id.asc(),
        )
    else:
        statement = statement.order_by(
            Subscriber.last_name.asc(),
            Subscriber.first_name.asc(),
            Subscriber.id.asc(),
        )
    subscribers = tuple(db.scalars(statement.limit(limit)).all())
    items = tuple(
        CustomerLinkOption(
            customer_id=subscriber.id,
            label=_subscriber_label(subscriber),
            source=source,
        )
        for subscriber in subscribers
    )
    return CustomerLinkOptionsPage(items=items, count=len(items), limit=limit)


def contact_link_candidates(
    db: Session,
    terms: list[str],
) -> dict[str, list[dict[str, str]]]:
    """Return UI discovery suggestions only.

    These rows are never identity evidence. Call ``conversation_identity_evidence``
    for Create-Lead eligibility and other identity decisions.
    """
    subscribers: list[Subscriber] = []
    resellers: list[Reseller] = []
    organizations: list[Organization] = []
    if terms:
        subscriber_filters = []
        reseller_filters = []
        organization_filters = []
        for term in terms:
            like = f"%{term}%"
            subscriber_filters.extend(
                [
                    Subscriber.email.ilike(like),
                    Subscriber.phone.ilike(like),
                    Subscriber.first_name.ilike(like),
                    Subscriber.last_name.ilike(like),
                    Subscriber.display_name.ilike(like),
                    Subscriber.company_name.ilike(like),
                    Subscriber.account_number.ilike(like),
                    Subscriber.subscriber_number.ilike(like),
                ]
            )
            reseller_filters.extend(
                [
                    Reseller.name.ilike(like),
                    Reseller.code.ilike(like),
                    Reseller.contact_email.ilike(like),
                    Reseller.contact_phone.ilike(like),
                ]
            )
            organization_filters.extend(
                [
                    Organization.name.ilike(like),
                    Organization.legal_name.ilike(like),
                    Organization.domain.ilike(like),
                    Organization.email.ilike(like),
                    Organization.phone.ilike(like),
                ]
            )
        subscribers = (
            db.query(Subscriber)
            .filter(Subscriber.is_active.is_(True))
            .filter(or_(*subscriber_filters))
            .order_by(Subscriber.updated_at.desc().nullslast())
            .limit(8)
            .all()
        )
        resellers = (
            db.query(Reseller)
            .filter(Reseller.is_active.is_(True))
            .filter(or_(*reseller_filters))
            .order_by(Reseller.name.asc())
            .limit(8)
            .all()
        )
        organizations = (
            db.query(Organization)
            .filter(Organization.is_active.is_(True))
            .filter(or_(*organization_filters))
            .order_by(Organization.updated_at.desc().nullslast())
            .limit(8)
            .all()
        )
    if not subscribers:
        subscribers = (
            db.query(Subscriber)
            .filter(Subscriber.is_active.is_(True))
            .order_by(Subscriber.updated_at.desc().nullslast())
            .limit(8)
            .all()
        )
    if not resellers:
        resellers = (
            db.query(Reseller)
            .filter(Reseller.is_active.is_(True))
            .order_by(Reseller.name.asc())
            .limit(8)
            .all()
        )
    if not organizations:
        organizations = (
            db.query(Organization)
            .filter(Organization.is_active.is_(True))
            .order_by(Organization.updated_at.desc().nullslast())
            .limit(8)
            .all()
        )
    return {
        "subscribers": [
            {"id": str(row.id), "label": _subscriber_label(row)} for row in subscribers
        ],
        "resellers": [
            {"id": str(row.id), "label": _reseller_label(row)} for row in resellers
        ],
        "organizations": [
            {"id": str(row.id), "label": _organization_label(row)}
            for row in organizations
        ],
    }


_PROVIDER_SCOPED_IDENTITY_CHANNELS = frozenset(
    {
        PartyContactPointType.facebook_messenger.value,
        PartyContactPointType.instagram_dm.value,
    }
)
_OPEN_LEAD_STATUSES = tuple(
    status.value
    for status in LeadStatus
    if status not in {LeadStatus.won, LeadStatus.lost}
)


def _message_provider_identity(
    message: InboxMessage | None,
) -> tuple[str | None, str | None]:
    metadata = dict(message.metadata_ or {}) if message is not None else {}
    provider = str(metadata.get("provider") or "").strip() or None
    provider_account_id = (
        str(
            metadata.get("provider_account_scope")
            or metadata.get("provider_account_id")
            or metadata.get("page_or_account_id")
            or metadata.get("page_id")
            or metadata.get("instagram_account_id")
            or metadata.get("phone_number_id")
            or ""
        ).strip()
        or None
    )
    return provider, provider_account_id


def observed_inbound_identity(
    db: Session,
    conversation: InboxConversation,
) -> ObservedInboundIdentity:
    """Return the exact inbound endpoint represented by a conversation.

    Provider display names and nearby records are intentionally excluded. For
    opaque Meta identities the provider account is part of the identity.
    """

    normalized_endpoint = _normalize_contact(
        db, conversation.channel_type, conversation.contact_address
    )
    if not normalized_endpoint:
        raise ContactLinkError(
            "Conversation does not have a usable inbound endpoint.",
            suffix="identity_endpoint_unavailable",
        )
    latest_inbound = db.scalar(
        select(InboxMessage)
        .where(
            InboxMessage.conversation_id == conversation.id,
            InboxMessage.direction == InboxMessageDirection.inbound.value,
        )
        .order_by(
            InboxMessage.received_at.desc().nullslast(),
            InboxMessage.created_at.desc(),
            InboxMessage.id.desc(),
        )
        .limit(1)
    )
    provider, provider_account_id = _message_provider_identity(latest_inbound)
    if provider_account_id is None:
        provider_account_id = db.scalar(
            select(InboxConversationParticipant.provider_account_scope)
            .where(
                InboxConversationParticipant.conversation_id == conversation.id,
                InboxConversationParticipant.channel_type == conversation.channel_type,
                InboxConversationParticipant.normalized_endpoint == normalized_endpoint,
                InboxConversationParticipant.admission_source
                == InboxParticipantAdmissionSource.inbound_from.value,
                InboxConversationParticipant.is_active.is_(True),
            )
            .order_by(InboxConversationParticipant.admitted_at.desc())
            .limit(1)
        )
    if provider_account_id == "default":
        provider_account_id = None
    return ObservedInboundIdentity(
        channel_type=conversation.channel_type,
        normalized_endpoint=normalized_endpoint,
        provider=provider,
        provider_account_id=provider_account_id,
        external_subject_id=(
            normalized_endpoint
            if conversation.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
            else None
        ),
    )


def _identity_contact_channels(channel_type: str) -> tuple[str, ...]:
    if channel_type == PartyContactPointType.whatsapp.value:
        return (
            PartyContactPointType.whatsapp.value,
            PartyContactPointType.phone.value,
        )
    mapped = _INBOX_PARTY_CONTACT_CHANNELS.get(channel_type)
    return (mapped,) if mapped is not None else ()


def endpoint_identity_evidence(
    db: Session,
    identity: ObservedInboundIdentity,
) -> IdentityEvidence:
    """Resolve canonical Party ownership for one exact endpoint.

    A single Party may legitimately hold Customer and Lead roles. Ambiguity is
    therefore based on distinct Party owners, not the number of roles or Leads.
    """

    channels = _identity_contact_channels(identity.channel_type)
    if not channels:
        return IdentityEvidence(
            IdentityEvidenceDisposition.no_match,
            identity,
            (),
            (),
        )
    if identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS and not (
        identity.provider
        and identity.provider_account_id
        and identity.external_subject_id
    ):
        return IdentityEvidence(
            IdentityEvidenceDisposition.ambiguous_match,
            identity,
            (),
            (),
            "provider_scope_incomplete",
        )

    statement = (
        select(PartyContactPoint)
        .join(Party, Party.id == PartyContactPoint.party_id)
        .where(
            PartyContactPoint.channel_type.in_(channels),
            PartyContactPoint.is_active.is_(True),
            Party.status.notin_(
                (
                    PartyIdentityStatus.merged.value,
                    PartyIdentityStatus.archived.value,
                )
            ),
        )
    )
    if identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS:
        statement = statement.where(
            PartyContactPoint.provider == identity.provider,
            PartyContactPoint.provider_account_id == identity.provider_account_id,
            PartyContactPoint.external_subject_id == identity.external_subject_id,
        )
    else:
        statement = statement.where(
            PartyContactPoint.normalized_value == identity.normalized_endpoint
        )
    points = tuple(
        db.scalars(
            statement.order_by(PartyContactPoint.created_at, PartyContactPoint.id)
        ).all()
    )
    party_ids = tuple(sorted({point.party_id for point in points}, key=str))
    if not party_ids:
        return IdentityEvidence(
            IdentityEvidenceDisposition.no_match,
            identity,
            (),
            (),
        )

    leads_by_party: dict[UUID, tuple[UUID, ...]] = {}
    lead_rows = tuple(
        db.execute(
            select(Lead.party_id, Lead.id)
            .where(
                Lead.party_id.in_(party_ids),
                Lead.is_active.is_(True),
                Lead.status.in_(_OPEN_LEAD_STATUSES),
            )
            .order_by(Lead.party_id, Lead.updated_at.desc(), Lead.id)
        ).all()
    )
    for party_id in party_ids:
        leads_by_party[party_id] = tuple(
            lead_id
            for candidate_party_id, lead_id in lead_rows
            if candidate_party_id == party_id
        )

    point_by_party = {
        party_id: next(point for point in points if point.party_id == party_id)
        for party_id in party_ids
    }
    subscribers = tuple(
        db.scalars(select(Subscriber).where(Subscriber.party_id.in_(party_ids))).all()
    )
    resellers = tuple(
        db.scalars(select(Reseller).where(Reseller.party_id.in_(party_ids))).all()
    )
    subjects: list[IdentityEvidenceSubject] = []
    for party_id in party_ids:
        point_id = point_by_party[party_id].id
        lead_ids = leads_by_party[party_id]
        party_subscribers = tuple(
            row for row in subscribers if row.party_id == party_id and row.is_active
        )
        party_resellers = tuple(
            row for row in resellers if row.party_id == party_id and row.is_active
        )
        subjects.extend(
            IdentityEvidenceSubject(
                IdentityEvidenceSubjectKind.customer,
                party_id,
                row.id,
                point_id,
                lead_ids,
            )
            for row in party_subscribers
        )
        subjects.extend(
            IdentityEvidenceSubject(
                IdentityEvidenceSubjectKind.reseller,
                party_id,
                row.id,
                point_id,
                lead_ids,
            )
            for row in party_resellers
        )
        if lead_ids:
            subjects.append(
                IdentityEvidenceSubject(
                    IdentityEvidenceSubjectKind.lead_party,
                    party_id,
                    party_id,
                    point_id,
                    lead_ids,
                )
            )
        if not party_subscribers and not party_resellers and not lead_ids:
            subjects.append(
                IdentityEvidenceSubject(
                    IdentityEvidenceSubjectKind.party,
                    party_id,
                    party_id,
                    point_id,
                )
            )
    return IdentityEvidence(
        (
            IdentityEvidenceDisposition.exact_match
            if len(party_ids) == 1
            else IdentityEvidenceDisposition.ambiguous_match
        ),
        identity,
        tuple(subjects),
        party_ids,
        None if len(party_ids) == 1 else "multiple_authoritative_parties",
    )


def conversation_identity_evidence(
    db: Session,
    conversation: InboxConversation,
) -> IdentityEvidence:
    """Combine exact canonical endpoint ownership with recorded resolver facts."""

    identity = observed_inbound_identity(db, conversation)
    canonical = endpoint_identity_evidence(db, identity)
    metadata = dict(conversation.metadata_ or {})
    resolution = metadata.get("contact_resolution")
    resolution_data = resolution if isinstance(resolution, dict) else {}
    if str(resolution_data.get("status") or "") == "ambiguous":
        return IdentityEvidence(
            IdentityEvidenceDisposition.ambiguous_match,
            identity,
            canonical.subjects,
            canonical.authoritative_party_ids,
            "recorded_contact_resolution_ambiguous",
        )
    return canonical


def identity_correction_status(
    conversation: InboxConversation,
) -> IdentityCorrectionStatus | None:
    metadata = (
        conversation.metadata_ if isinstance(conversation.metadata_, dict) else {}
    )
    request = metadata.get("identity_correction")
    if not isinstance(request, dict):
        return None
    try:
        return IdentityCorrectionStatus(str(request.get("status")))
    except ValueError:
        return None


def identity_evidence_digest(evidence: IdentityEvidence) -> str:
    parts = (
        evidence.disposition.value,
        evidence.identity.channel_type,
        evidence.identity.normalized_endpoint,
        evidence.identity.provider or "",
        evidence.identity.provider_account_scope,
        evidence.identity.external_subject_id or "",
        evidence.conflict_reason or "",
        *(str(party_id) for party_id in evidence.authoritative_party_ids),
        *(str(subject.party_contact_point_id) for subject in evidence.subjects),
    )
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()


def identity_review(
    db: Session,
    conversation_id: UUID,
    *,
    can_read_customers: bool,
    can_read_leads: bool,
) -> IdentityReview:
    """Show exact sender matches, provenance, and the durable review request."""
    conversation = db.get(InboxConversation, conversation_id)
    if conversation is None or not conversation.is_active:
        raise ConversationContactLinkError()
    evidence = conversation_identity_evidence(db, conversation)
    party_ids = evidence.authoritative_party_ids
    parties = (
        {
            row.id: row
            for row in db.scalars(select(Party).where(Party.id.in_(party_ids))).all()
        }
        if party_ids
        else {}
    )
    customer_rows = (
        db.scalars(
            select(Subscriber).where(
                Subscriber.party_id.in_(party_ids), Subscriber.is_active.is_(True)
            )
        ).all()
        if party_ids
        else ()
    )
    all_customer_rows = (
        db.scalars(select(Subscriber).where(Subscriber.party_id.in_(party_ids))).all()
        if party_ids
        else ()
    )
    all_customer_party_ids = frozenset(row.party_id for row in all_customer_rows)
    reseller_rows = (
        db.scalars(select(Reseller).where(Reseller.party_id.in_(party_ids))).all()
        if party_ids
        else ()
    )
    all_lead_rows = (
        db.scalars(select(Lead).where(Lead.party_id.in_(party_ids))).all()
        if party_ids
        else ()
    )
    all_lead_party_ids = frozenset(row.party_id for row in all_lead_rows)

    lead_rows = (
        db.scalars(
            select(Lead).where(
                Lead.party_id.in_(party_ids),
                Lead.is_active.is_(True),
                Lead.status.in_(_OPEN_LEAD_STATUSES),
            )
        ).all()
        if party_ids
        else ()
    )
    reason = {
        "email": "Exact sender email address",
        "phone": "Exact sender phone number",
        "whatsapp": "Exact sender WhatsApp number",
        "facebook_messenger": "Exact sender and Facebook account",
        "instagram_dm": "Exact sender and Instagram account",
    }.get(evidence.identity.channel_type, "Exact sender contact detail")
    matches = tuple(
        IdentityReviewMatch(
            party_id=party_id,
            display_name=parties[party_id].display_name,
            customer_id=next(
                (row.id for row in customer_rows if row.party_id == party_id), None
            )
            if can_read_customers
            else None,
            editable_customer_id=next(
                (row.id for row in all_customer_rows if row.party_id == party_id), None
            )
            if can_read_customers
            else None,
            reseller_id=next(
                (row.id for row in reseller_rows if row.party_id == party_id), None
            ),
            can_remove_directly=(
                evidence.identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
                or (
                    party_id not in all_customer_party_ids
                    and not any(row.party_id == party_id for row in reseller_rows)
                    and party_id not in all_lead_party_ids
                )
            ),
            leads=tuple(
                IdentityReviewLead(row.id, row.title or "Untitled Lead")
                for row in lead_rows
                if row.party_id == party_id
            )
            if can_read_leads
            else (),
            editable_leads=tuple(
                IdentityReviewLead(row.id, row.title or "Untitled Lead")
                for row in all_lead_rows
                if row.party_id == party_id
            )
            if can_read_leads
            else (),
            contact_point_ids=tuple(
                sorted(
                    {
                        subject.party_contact_point_id
                        for subject in evidence.subjects
                        if subject.party_id == party_id
                        and subject.party_contact_point_id is not None
                    },
                    key=str,
                )
            ),
            reason=reason,
        )
        for party_id in party_ids
        if party_id in parties
    )
    metadata = (
        conversation.metadata_ if isinstance(conversation.metadata_, dict) else {}
    )
    correction = metadata.get("identity_correction")
    correction_data = correction if isinstance(correction, dict) else {}
    return IdentityReview(
        conversation_id=conversation_id,
        disposition=evidence.disposition,
        channel_type=evidence.identity.channel_type,
        endpoint=evidence.identity.normalized_endpoint,
        conflict_reason=evidence.conflict_reason,
        evidence_digest=identity_evidence_digest(evidence),
        matches=matches,
        correction_status=identity_correction_status(conversation),
        correction_reason=str(correction_data.get("reason") or "") or None,
    )


def open_identity_corrections(
    db: Session, *, limit: int = 50, offset: int = 0
) -> tuple[IdentityCorrectionQueueItem, ...]:
    """Bounded administrator worklist of durable open correction requests."""
    rows = db.scalars(
        select(InboxConversation)
        .where(
            InboxConversation.is_active.is_(True),
            InboxConversation.metadata_["identity_correction"]["status"].as_string()
            == IdentityCorrectionStatus.open.value,
        )
        .order_by(InboxConversation.updated_at.desc(), InboxConversation.id)
        .limit(max(1, min(limit, 50)))
        .offset(max(0, offset))
    ).all()
    result: list[IdentityCorrectionQueueItem] = []
    for conversation in rows:
        metadata = (
            conversation.metadata_ if isinstance(conversation.metadata_, dict) else {}
        )
        correction = metadata.get("identity_correction")
        data = correction if isinstance(correction, dict) else {}
        result.append(
            IdentityCorrectionQueueItem(
                conversation_id=conversation.id,
                subject=conversation.subject or "Untitled conversation",
                channel_type=conversation.channel_type,
                requested_at=str(data.get("requested_at") or ""),
                reason=str(data.get("reason") or ""),
            )
        )
    return tuple(result)


def _correction_actor(
    db: Session,
    *,
    context: CommandContext,
    actor_system_user_id: UUID,
    admin_required: bool,
) -> AuditActor:
    if context.actor != f"user:{actor_system_user_id}":
        raise ContactLinkError(
            "An authenticated staff identity is required.", suffix="actor_required"
        )
    staff_user = db.get(SystemUser, actor_system_user_id)
    if staff_user is None or not staff_user.is_active:
        raise ContactLinkError(
            "An active staff account is required.", suffix="actor_required"
        )
    identity = staff_provisioning.resolve_staff_display_identities(
        db,
        query=staff_provisioning.StaffDisplayIdentityQuery(
            user_ids=frozenset({actor_system_user_id})
        ),
    ).identities
    if len(identity) != 1 or not identity[0].display_name.strip():
        raise ContactLinkError(
            "The staff account needs a canonical display name.",
            suffix="actor_required",
        )
    if admin_required and "admin" not in system_user_assignments.system_user_role_names(
        db, actor_system_user_id
    ):
        raise ContactLinkError(
            "Only an administrator may correct Inbox identity matches.",
            suffix="admin_required",
        )
    return AuditActor.user(str(actor_system_user_id), label=identity[0].display_name)


def request_identity_correction(
    db: Session, command: RequestIdentityCorrectionCommand
) -> IdentityCorrectionOutcome:
    """Durably flag an incorrect exact match for administrator review."""

    def operation() -> IdentityCorrectionOutcome:
        conversation: InboxConversation | None = db.scalar(
            select(InboxConversation)
            .where(
                InboxConversation.id == command.conversation_id,
                InboxConversation.is_active.is_(True),
            )
            .with_for_update()
        )
        if conversation is None:
            raise ConversationContactLinkError()
        if (
            conversation.subscriber_id is not None
            or db.scalar(
                select(InboxConversationLeadLink.id).where(
                    InboxConversationLeadLink.conversation_id == conversation.id,
                    InboxConversationLeadLink.is_active.is_(True),
                )
            )
            is not None
        ):
            raise ContactLinkError(
                "This conversation already has a reviewed Customer or Lead.",
                suffix="already_identified",
            )
        actor = _correction_actor(
            db,
            context=command.context,
            actor_system_user_id=command.actor_system_user_id,
            admin_required=False,
        )
        reason = command.reason.strip()
        if len(reason) < 10 or len(reason) > 2000:
            raise ContactLinkError(
                "Explain why none of the matching records belongs to the sender (10–2000 characters).",
                suffix="review_reason_required",
            )
        evidence = lock_conversation_identity_evidence(db, conversation)
        if identity_evidence_digest(evidence) != command.expected_evidence_digest:
            raise ContactLinkError(
                "Contact matches changed. Refresh the review before continuing.",
                suffix="stale_identity_review",
            )
        if evidence.disposition is IdentityEvidenceDisposition.no_match:
            raise ContactLinkError(
                "No matching record currently needs correction.",
                suffix="no_match",
            )
        if identity_correction_status(conversation) is IdentityCorrectionStatus.open:
            return IdentityCorrectionOutcome(
                conversation.id, IdentityCorrectionStatus.open, True
            )
        metadata = dict(conversation.metadata_ or {})
        metadata["identity_correction"] = {
            "status": IdentityCorrectionStatus.open.value,
            "reason": reason,
            "requested_by_principal_id": str(command.actor_system_user_id),
            "requested_at": datetime.now(UTC).isoformat(),
            "evidence_digest": command.expected_evidence_digest,
        }
        conversation.metadata_ = metadata
        stage_audit_event(
            db,
            action="inbox.identity_correction_requested",
            entity_type="inbox_conversation",
            entity_id=str(conversation.id),
            actor=actor,
            request_id=str(command.context.command_id),
            metadata={"evidence_digest": command.expected_evidence_digest},
            details={"reason": reason},
        )
        emit_event(
            db,
            EventType.custom,
            {
                "name": "team_inbox.identity_correction_requested.v1",
                "conversation_id": str(conversation.id),
            },
            actor=command.context.actor,
        )
        db.flush()
        return IdentityCorrectionOutcome(
            conversation.id, IdentityCorrectionStatus.open, False
        )

    return execute_owner_command(
        db,
        definition=_IDENTITY_CORRECTION_COMMAND,
        context=command.context,
        operation=operation,
    )


def clear_identity_correction(
    db: Session, command: ClearIdentityCorrectionCommand
) -> IdentityCorrectionOutcome:
    """Administrator confirms that exact endpoint ownership is clear."""

    def operation() -> IdentityCorrectionOutcome:
        conversation: InboxConversation | None = db.scalar(
            select(InboxConversation)
            .where(
                InboxConversation.id == command.conversation_id,
                InboxConversation.is_active.is_(True),
            )
            .with_for_update()
        )
        if conversation is None:
            raise ConversationContactLinkError()
        actor = _correction_actor(
            db,
            context=command.context,
            actor_system_user_id=command.actor_system_user_id,
            admin_required=True,
        )
        if (
            identity_correction_status(conversation)
            is not IdentityCorrectionStatus.open
        ):
            raise ContactLinkError(
                "There is no open identity correction request.",
                suffix="correction_not_open",
            )
        reason = command.reason.strip()
        if len(reason) < 10 or len(reason) > 2000:
            raise ContactLinkError(
                "Record what was corrected (10–2000 characters).",
                suffix="review_reason_required",
            )
        evidence = lock_conversation_identity_evidence(db, conversation)
        canonical = endpoint_identity_evidence(db, evidence.identity)
        if canonical.disposition is not IdentityEvidenceDisposition.no_match:
            raise ContactLinkError(
                "The sender detail still matches another record. Correct all wrong matches first.",
                suffix="identity_still_matched",
            )
        metadata = dict(conversation.metadata_ or {})
        correction = dict(metadata["identity_correction"])
        correction.update(
            {
                "status": IdentityCorrectionStatus.cleared.value,
                "cleared_by_principal_id": str(command.actor_system_user_id),
                "cleared_at": datetime.now(UTC).isoformat(),
                "clear_reason": reason,
            }
        )
        metadata["identity_correction"] = correction
        resolution = metadata.get("contact_resolution")
        if isinstance(resolution, dict) and resolution.get("status") == "ambiguous":
            updated_resolution = dict(resolution)
            updated_resolution["status"] = "reviewed_no_match"
            metadata["contact_resolution"] = updated_resolution
        conversation.metadata_ = metadata
        stage_audit_event(
            db,
            action="inbox.identity_correction_cleared",
            entity_type="inbox_conversation",
            entity_id=str(conversation.id),
            actor=actor,
            request_id=str(command.context.command_id),
            metadata={"requested_evidence_digest": correction.get("evidence_digest")},
            details={"reason": reason},
        )
        emit_event(
            db,
            EventType.custom,
            {
                "name": "team_inbox.identity_correction_cleared.v1",
                "conversation_id": str(conversation.id),
            },
            actor=command.context.actor,
        )
        db.flush()
        return IdentityCorrectionOutcome(
            conversation.id, IdentityCorrectionStatus.cleared, False
        )

    return execute_owner_command(
        db,
        definition=_IDENTITY_CORRECTION_COMMAND,
        context=command.context,
        operation=operation,
    )


def resolve_identity_correction_by_selection(
    db: Session,
    *,
    conversation: InboxConversation,
    context: CommandContext,
    actor_system_user_id: UUID,
    selected_kind: str,
    selected_id: UUID,
) -> None:
    """Flush-only participant when a reviewed existing identity ends a request."""
    if not owner_command_active(db):
        raise ContactLinkError(
            "Identity review requires an active owner command.",
            suffix="owner_command_required",
        )
    if identity_correction_status(conversation) is not IdentityCorrectionStatus.open:
        return
    if selected_kind not in {"customer", "lead"}:
        raise ContactLinkError(
            "Unsupported identity selection.", suffix="invalid_selection"
        )
    actor = _correction_actor(
        db,
        context=context,
        actor_system_user_id=actor_system_user_id,
        admin_required=False,
    )
    metadata = dict(conversation.metadata_ or {})
    correction = dict(metadata["identity_correction"])
    correction.update(
        {
            "status": IdentityCorrectionStatus.resolved_existing.value,
            "selected_kind": selected_kind,
            "selected_id": str(selected_id),
            "cleared_by_principal_id": str(actor_system_user_id),
            "cleared_at": datetime.now(UTC).isoformat(),
        }
    )
    metadata["identity_correction"] = correction
    conversation.metadata_ = metadata
    stage_audit_event(
        db,
        action="inbox.identity_correction_resolved_existing",
        entity_type="inbox_conversation",
        entity_id=str(conversation.id),
        actor=actor,
        request_id=str(context.command_id),
        metadata={"selected_kind": selected_kind, "selected_id": str(selected_id)},
    )
    emit_event(
        db,
        EventType.custom,
        {
            "name": "team_inbox.identity_correction_resolved_existing.v1",
            "conversation_id": str(conversation.id),
            "selected_kind": selected_kind,
            "selected_id": str(selected_id),
        },
        actor=context.actor,
    )
    db.flush()


def remove_incorrect_party_contact(
    db: Session, command: RemoveIncorrectPartyContactCommand
) -> IdentityCorrectionOutcome:
    """Let an administrator remove a wrong match on a Party without a sales role."""

    def operation() -> IdentityCorrectionOutcome:
        conversation: InboxConversation | None = db.scalar(
            select(InboxConversation)
            .where(
                InboxConversation.id == command.conversation_id,
                InboxConversation.is_active.is_(True),
            )
            .with_for_update()
        )
        if conversation is None:
            raise ConversationContactLinkError()
        actor = _correction_actor(
            db,
            context=command.context,
            actor_system_user_id=command.actor_system_user_id,
            admin_required=True,
        )
        if (
            identity_correction_status(conversation)
            is not IdentityCorrectionStatus.open
        ):
            raise ContactLinkError(
                "Request a correction before changing a contact match.",
                suffix="correction_not_open",
            )
        reason = command.reason.strip()
        if len(reason) < 10 or len(reason) > 2000:
            raise ContactLinkError(
                "Record why this contact detail is wrong (10–2000 characters).",
                suffix="review_reason_required",
            )
        evidence = lock_conversation_identity_evidence(db, conversation)
        if identity_evidence_digest(evidence) != command.expected_evidence_digest:
            raise ContactLinkError(
                "Contact matches changed. Refresh the review before continuing.",
                suffix="stale_identity_review",
            )
        subject = next(
            (
                item
                for item in evidence.subjects
                if item.party_contact_point_id == command.contact_point_id
            ),
            None,
        )
        if subject is None or subject.party_id is None:
            raise ContactLinkError(
                "The selected contact point no longer matches the sender.",
                suffix="stale_identity_review",
            )
        party_id = subject.party_id
        if (
            evidence.identity.channel_type not in _PROVIDER_SCOPED_IDENTITY_CHANNELS
            and (
                db.scalar(select(Subscriber.id).where(Subscriber.party_id == party_id))
                or db.scalar(select(Reseller.id).where(Reseller.party_id == party_id))
                or db.scalar(select(Lead.id).where(Lead.party_id == party_id))
            )
        ):
            raise ContactLinkError(
                "Edit this Customer or Lead in its own record to correct the contact detail.",
                suffix="canonical_editor_required",
            )
        point = db.get(PartyContactPoint, command.contact_point_id)
        if point is None:
            raise ContactLinkError(
                "The selected contact point is unavailable.",
                suffix="stale_identity_review",
            )
        try:
            party_service.revoke_incorrect_contact_point(
                db,
                party_service.RevokeIncorrectContactPoint(
                    point_id=point.id,
                    party_id=party_id,
                    channel_type=PartyContactPointType(point.channel_type),
                    normalized_value=point.normalized_value,
                    source=OWNER,
                ),
            )
        except (party_service.PartyInvariantError, ValueError) as exc:
            raise ContactLinkError(
                "The contact record changed. Refresh and review it again.",
                suffix="stale_identity_review",
            ) from exc
        stage_audit_event(
            db,
            action="inbox.incorrect_party_contact_removed",
            entity_type="party_contact_point",
            entity_id=str(point.id),
            actor=actor,
            request_id=str(command.context.command_id),
            metadata={
                "conversation_id": str(conversation.id),
                "party_id": str(party_id),
            },
            details={"reason": reason},
        )
        emit_event(
            db,
            EventType.custom,
            {
                "name": "team_inbox.incorrect_party_contact_removed.v1",
                "conversation_id": str(conversation.id),
                "party_id": str(party_id),
                "contact_point_id": str(point.id),
            },
            actor=command.context.actor,
        )
        return IdentityCorrectionOutcome(
            conversation.id, IdentityCorrectionStatus.open, False
        )

    return execute_owner_command(
        db,
        definition=_IDENTITY_CORRECTION_COMMAND,
        context=command.context,
        operation=operation,
    )


def lock_conversation_identity_evidence(
    db: Session,
    conversation: InboxConversation,
) -> IdentityEvidence:
    """Serialize exact endpoint ownership decisions for the current transaction."""

    identity = observed_inbound_identity(db, conversation)
    if db.get_bind().dialect.name == "postgresql":
        digest = hashlib.sha256(
            ":".join(
                (
                    "team-inbox-party-identity",
                    identity.channel_type,
                    identity.provider or "",
                    identity.provider_account_id or "",
                    identity.external_subject_id or "",
                    identity.normalized_endpoint,
                )
            ).encode()
        ).digest()[:8]
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": int.from_bytes(digest, byteorder="big", signed=True)},
        )
    return conversation_identity_evidence(db, conversation)


def _lead_endpoint_repair_finding(
    db: Session,
    *,
    link: InboxConversationLeadLink,
    conversation: InboxConversation,
) -> LeadEndpointRepairFinding:
    identity = observed_inbound_identity(db, conversation)
    evidence = endpoint_identity_evidence(db, identity)
    party_points = tuple(
        db.scalars(
            select(PartyContactPoint.id)
            .where(
                PartyContactPoint.party_id == link.party_id,
                PartyContactPoint.is_active.is_(True),
            )
            .order_by(PartyContactPoint.created_at, PartyContactPoint.id)
        ).all()
    )
    if evidence.exact_party_id == link.party_id:
        point_id = evidence.exact_party_contact_point_id
        participant_bound = (
            point_id is not None
            and db.scalar(
                select(InboxConversationParticipant.id)
                .where(
                    InboxConversationParticipant.conversation_id == conversation.id,
                    InboxConversationParticipant.party_contact_point_id == point_id,
                    InboxConversationParticipant.is_active.is_(True),
                )
                .limit(1)
            )
            is not None
        )
        disposition = (
            LeadEndpointRepairDisposition.already_correct
            if participant_bound
            else LeadEndpointRepairDisposition.safe_bind_existing_point
        )
        action = (
            "none"
            if participant_bound
            else "bind the existing exact Party contact point to the conversation"
        )
    elif evidence.disposition is IdentityEvidenceDisposition.no_match:
        disposition = LeadEndpointRepairDisposition.safe_create_point
        action = "create the exact Party contact point and bind it to the conversation"
    else:
        disposition = LeadEndpointRepairDisposition.conflict_requires_review
        action = "human review required; no automatic Party merge or repoint"
    return LeadEndpointRepairFinding(
        conversation_id=conversation.id,
        lead_id=link.lead_id,
        party_id=link.party_id,
        channel_type=identity.channel_type,
        inbound_endpoint=identity.normalized_endpoint,
        provider_account_scope=identity.provider_account_scope,
        existing_party_contact_points=party_points,
        disposition=disposition,
        proposed_action=action,
    )


def _repair_lead_endpoint(
    db: Session,
    *,
    link: InboxConversationLeadLink,
    conversation: InboxConversation,
) -> bool:
    evidence = lock_conversation_identity_evidence(db, conversation)
    identity = evidence.identity
    if evidence.exact_party_id == link.party_id:
        point_id = evidence.exact_party_contact_point_id
        if point_id is None:
            return False
    elif evidence.disposition is IdentityEvidenceDisposition.no_match:
        mapped_channel = _INBOX_PARTY_CONTACT_CHANNELS.get(identity.channel_type)
        if mapped_channel is None:
            return False
        social = identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
        point = party_service.add_contact_point(
            db,
            party_id=link.party_id,
            channel_type=mapped_channel,
            normalized_value=identity.normalized_endpoint,
            display_value=identity.normalized_endpoint,
            scope_key=(
                f"{identity.provider}:{identity.provider_account_id}"
                if social
                else "default"
            ),
            provider=identity.provider if social else None,
            provider_account_id=identity.provider_account_id if social else None,
            external_subject_id=identity.external_subject_id if social else None,
            metadata={
                "captured_by": OWNER,
                "origin_conversation_id": str(conversation.id),
                "identity_provenance": "reviewed_inbox_lead_endpoint_repair",
            },
        )
        point_id = point.id
    else:
        return False
    team_inbox_participants.bind_endpoint_to_contact_point(
        db,
        team_inbox_participants.BindEndpointContactPointCommand(
            conversation_id=conversation.id,
            channel_type=identity.channel_type,
            normalized_endpoint=identity.normalized_endpoint,
            provider_account_scope=identity.provider_account_scope,
            party_contact_point_id=point_id,
            relationship_type=team_inbox_participants.InboxParticipantRelationship.contact,
            source=OWNER,
            reason="Reviewed Inbox Lead endpoint identity repair",
        ),
    )
    return True


def repair_inbox_lead_endpoints(
    db: Session,
    command: RepairInboxLeadEndpointsCommand,
) -> RepairInboxLeadEndpointsOutcome:
    """Diagnose or explicitly repair Inbox-origin Leads missing endpoint binding."""

    def operation() -> RepairInboxLeadEndpointsOutcome:
        links = tuple(
            db.scalars(
                select(InboxConversationLeadLink)
                .where(
                    InboxConversationLeadLink.is_active.is_(True),
                    InboxConversationLeadLink.link_source.in_(
                        ("inbox_lead_authoring", "inbox_lead_intake")
                    ),
                )
                .order_by(
                    InboxConversationLeadLink.linked_at,
                    InboxConversationLeadLink.id,
                )
                .limit(max(1, min(int(command.limit), 10000)))
            ).all()
        )
        findings: list[LeadEndpointRepairFinding] = []
        repaired = errors = 0
        for link in links:
            conversation = db.get(InboxConversation, link.conversation_id)
            if conversation is None:
                errors += 1
                continue
            try:
                finding = _lead_endpoint_repair_finding(
                    db, link=link, conversation=conversation
                )
                findings.append(finding)
                if not command.dry_run and finding.disposition in {
                    LeadEndpointRepairDisposition.safe_bind_existing_point,
                    LeadEndpointRepairDisposition.safe_create_point,
                }:
                    changed = execute_owner_savepoint(
                        db,
                        partial(
                            _repair_lead_endpoint,
                            db,
                            link=link,
                            conversation=conversation,
                        ),
                    )
                    repaired += int(changed)
            except Exception:  # noqa: BLE001 - repair reports isolated row failures
                errors += 1
                logger.exception(
                    "team_inbox_lead_endpoint_repair_failed",
                    extra={
                        "event": "team_inbox_lead_endpoint_repair_failed",
                        "conversation_id": str(link.conversation_id),
                        "lead_id": str(link.lead_id),
                    },
                )
        already = sum(
            item.disposition is LeadEndpointRepairDisposition.already_correct
            for item in findings
        )
        safe = sum(
            item.disposition
            in {
                LeadEndpointRepairDisposition.safe_bind_existing_point,
                LeadEndpointRepairDisposition.safe_create_point,
            }
            for item in findings
        )
        conflicts = sum(
            item.disposition is LeadEndpointRepairDisposition.conflict_requires_review
            for item in findings
        )
        return RepairInboxLeadEndpointsOutcome(
            examined=len(links),
            already_correct=already,
            safe_candidates=safe,
            repaired=repaired,
            conflicts=conflicts,
            errors=errors,
            findings=tuple(findings),
        )

    return execute_owner_command(
        db,
        definition=_CONTACT_LINK_COMMAND,
        context=command.context,
        operation=operation,
    )


def lead_identity_collision_diagnostics(
    db: Session, *, limit: int = 10000
) -> LeadIdentityCollisionPreview:
    """Report exact endpoint ownership collisions without merging Parties."""

    rows = tuple(
        db.execute(
            select(PartyContactPoint, Lead.id)
            .join(Lead, Lead.party_id == PartyContactPoint.party_id)
            .where(
                PartyContactPoint.is_active.is_(True),
                Lead.is_active.is_(True),
                PartyContactPoint.channel_type.in_(
                    (
                        PartyContactPointType.phone.value,
                        PartyContactPointType.whatsapp.value,
                        PartyContactPointType.email.value,
                        PartyContactPointType.facebook_messenger.value,
                        PartyContactPointType.instagram_dm.value,
                    )
                ),
            )
            .order_by(PartyContactPoint.id, Lead.id)
            .limit(max(1, min(int(limit), 50000)))
        ).all()
    )
    grouped: dict[
        tuple[str, str, str | None, str | None, str | None],
        tuple[set[UUID], set[UUID]],
    ] = {}
    for point, lead_id in rows:
        social = point.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
        key = (
            point.channel_type,
            point.normalized_value,
            point.provider if social else None,
            point.provider_account_id if social else None,
            point.external_subject_id if social else None,
        )
        parties, leads = grouped.setdefault(key, (set(), set()))
        parties.add(point.party_id)
        leads.add(lead_id)
    collisions = tuple(
        LeadIdentityCollision(
            channel_type=key[0],
            normalized_endpoint=key[1],
            provider=key[2],
            provider_account_id=key[3],
            external_subject_id=key[4],
            party_ids=tuple(sorted(parties, key=str)),
            lead_ids=tuple(sorted(leads, key=str)),
            disposition=LeadEndpointRepairDisposition.conflict_requires_review,
        )
        for key, (parties, leads) in grouped.items()
        if len(parties) > 1
    )
    return LeadIdentityCollisionPreview(
        examined_contact_points=len(rows),
        collisions=collisions,
    )


def _target(
    db: Session,
    *,
    subscriber_id: str | UUID | None,
    reseller_id: str | UUID | None,
) -> tuple[Subscriber | None, Reseller | None]:
    subscriber_uuid = coerce_uuid(subscriber_id)
    reseller_uuid = coerce_uuid(reseller_id)
    if bool(subscriber_uuid) == bool(reseller_uuid):
        raise ContactLinkError("Provide exactly one of subscriber_id or reseller_id.")
    subscriber = (
        db.scalar(
            select(Subscriber).where(Subscriber.id == subscriber_uuid).with_for_update()
        )
        if subscriber_uuid
        else None
    )
    reseller = (
        db.scalar(
            select(Reseller).where(Reseller.id == reseller_uuid).with_for_update()
        )
        if reseller_uuid
        else None
    )
    if subscriber_uuid and subscriber is None:
        raise ContactLinkError("Subscriber not found.")
    if subscriber is not None and not subscriber.is_active:
        raise ContactLinkError("Cannot link an inactive Customer.")
    if reseller_uuid and reseller is None:
        raise ContactLinkError("Reseller not found.")
    if reseller is not None and not reseller.is_active:
        raise ContactLinkError("Cannot link an inactive reseller.")
    return subscriber, reseller


def associate_represented_customer(
    db: Session,
    command: AssociateRepresentedCustomerCommand,
) -> RepresentedCustomerAssociation:
    """Link only this conversation to the Customer another person represents.

    Unlike ``link_conversation_contact``, this deliberately creates no
    ``InboxContactLink`` and performs no historical repair. A representative's
    endpoint may be used for several different Customers, so treating it as a
    reusable Customer route would silently misidentify future conversations.
    """

    reason = command.reason.strip()
    if not reason:
        raise ContactLinkError("Explain why this person represents the Customer.")
    if len(reason) > 2000:
        raise ContactLinkError("Representative link reason is too long.")
    conversation = db.scalars(
        select(InboxConversation)
        .where(
            InboxConversation.id == command.conversation_id,
            InboxConversation.is_active.is_(True),
        )
        .with_for_update()
    ).one_or_none()
    if conversation is None:
        raise ConversationContactLinkError("Conversation not found.")
    subscriber = db.get(Subscriber, command.subscriber_id)
    if subscriber is None or not subscriber.is_active:
        raise ContactLinkError("Choose an active Customer.")
    if (
        conversation.subscriber_id is not None
        and conversation.subscriber_id != subscriber.id
    ):
        raise ContactLinkError(
            "This conversation is already linked to another Customer. Use the "
            "reviewed identity correction workflow."
        )

    participant = team_inbox_participants.mark_representative(
        db,
        team_inbox_participants.MarkRepresentativeCommand(
            conversation_id=conversation.id,
            participant_id=command.participant_id,
            actor_person_id=command.actor_person_id,
            source="communications.team_inbox_contact_resolution",
            reason=reason,
        ),
    )
    already_linked = conversation.subscriber_id == subscriber.id
    conversation.subscriber_id = subscriber.id
    metadata = dict(conversation.metadata_ or {})
    contact_resolution = dict(metadata.get("contact_resolution") or {})
    contact_resolution.update(
        {
            "status": "represented_customer",
            "subscriber_id": str(subscriber.id),
            "representative_participant_id": str(participant.participant_id),
            "decision_source": "reviewed_conversation_representation",
        }
    )
    metadata["contact_resolution"] = contact_resolution
    conversation.metadata_ = metadata
    db.flush()
    return RepresentedCustomerAssociation(
        conversation_id=conversation.id,
        participant_id=participant.participant_id,
        subscriber_id=subscriber.id,
        already_linked=already_linked and participant.already_classified,
    )


class ConversationOnlyLinkProvenance(StrEnum):
    """Why a conversation was linked without remembering the sender endpoint."""

    customer_confirmed_in_chat = "customer_confirmed_in_chat"
    staff_reviewed_claim = "staff_reviewed_claim"
    reseller_represented_customer = "reseller_represented_customer"


CONVERSATION_ONLY_LINK_STATUSES = frozenset(
    provenance.value for provenance in ConversationOnlyLinkProvenance
)
# The link decision lives under its own key.  ``contact_resolution`` is the
# latest sender observation and every channel receiver replaces it on the next
# inbound message, so a decision stored there would silently disappear while
# ``conversation.subscriber_id`` stays set.
CONVERSATION_ONLY_LINK_KEY = "conversation_only_link"


def conversation_only_link_provenance(
    conversation: InboxConversation,
) -> ConversationOnlyLinkProvenance | None:
    """The chat-only link decision for the conversation's current Customer.

    ``None`` when the conversation is unlinked, was linked some other way, or
    has since been relinked to a different Customer.
    """

    if conversation.subscriber_id is None:
        return None
    raw = (conversation.metadata_ or {}).get(CONVERSATION_ONLY_LINK_KEY)
    if not isinstance(raw, dict):
        return None
    if str(raw.get("subscriber_id") or "") != str(conversation.subscriber_id):
        return None
    try:
        return ConversationOnlyLinkProvenance(str(raw.get("provenance") or ""))
    except ValueError:
        return None


def resolve_conversation_only_link(
    db: Session, conversation_id: UUID
) -> ConversationOnlyLinkProvenance | None:
    """Read-only lookup of :func:`conversation_only_link_provenance` by id."""

    conversation = db.get(InboxConversation, conversation_id)
    if conversation is None:
        return None
    return conversation_only_link_provenance(conversation)


@dataclass(frozen=True, slots=True)
class ReviewableAccountClaim:
    claim_id: UUID
    subscriber_id: UUID
    account_number: str | None

    @classmethod
    def from_conversation(
        cls, conversation: InboxConversation
    ) -> ReviewableAccountClaim | None:
        intake = (conversation.metadata_ or {}).get("ai_intake")
        claim = intake.get("claimed_account") if isinstance(intake, dict) else None
        if not isinstance(claim, dict):
            return None
        try:
            subscriber_id = UUID(str(claim.get("subscriber_id")))
            raw_claim_id = claim.get("claim_id")
            # Claims recorded before the review action had no explicit version.
            # Give that legacy snapshot a stable ID distinct from new claims.
            claim_id = (
                UUID(str(raw_claim_id))
                if raw_claim_id
                else uuid5(conversation.id, f"legacy-account-claim:{subscriber_id}")
            )
        except ValueError:
            return None
        account_number = claim.get("account_number")
        return cls(
            claim_id,
            subscriber_id,
            account_number if isinstance(account_number, str) else None,
        )


def resolve_reviewable_account_claim(
    db: Session, *, conversation_id: UUID
) -> ReviewableAccountClaim | None:
    conversation = db.get(InboxConversation, conversation_id)
    if conversation is None or conversation.subscriber_id is not None:
        return None
    return ReviewableAccountClaim.from_conversation(conversation)


@dataclass(frozen=True, slots=True)
class ClaimedAccountReview:
    claim_id: UUID
    actor_person_id: UUID


@dataclass(frozen=True, slots=True)
class LinkConversationOnlyCommand:
    """Link one conversation using the evidence required by its provenance."""

    context: CommandContext
    conversation_id: UUID
    subscriber_id: UUID
    provenance: ConversationOnlyLinkProvenance
    ai_session_id: UUID | None
    reseller_id: UUID | None = None
    staff_review: ClaimedAccountReview | None = None


@dataclass(frozen=True, slots=True)
class ConversationOnlyLink:
    conversation_id: UUID
    subscriber_id: UUID
    provenance: ConversationOnlyLinkProvenance
    already_linked: bool


def link_conversation_only(
    db: Session, command: LinkConversationOnlyCommand
) -> ConversationOnlyLink:
    """Link only this conversation; never create a reusable contact route.

    The sender proved knowledge of the account (confirmed its name) or is the
    reseller that owns it, which is enough to help in *this* conversation but
    not enough to bind the sender endpoint to the Customer for every future
    conversation.  So, unlike ``link_conversation_contact``, this creates no
    ``InboxContactLink`` and performs no historical repair.  It is flush-only
    and runs inside the calling owner command.
    """

    if not owner_command_active(db):
        raise ContactLinkError(
            "Contact links require an active owner command.",
            suffix="owner_command_required",
        )
    conversation = db.scalars(
        select(InboxConversation)
        .where(
            InboxConversation.id == command.conversation_id,
            InboxConversation.is_active.is_(True),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one_or_none()
    if conversation is None:
        raise ConversationContactLinkError("Conversation not found.")
    subscriber = db.get(Subscriber, command.subscriber_id, populate_existing=True)
    if subscriber is None or not subscriber.is_active:
        raise ContactLinkError("Choose an active Customer.")
    if (
        conversation.subscriber_id is not None
        and conversation.subscriber_id != subscriber.id
    ):
        raise ContactLinkError(
            "This conversation is already linked to another Customer. Use the "
            "reviewed identity correction workflow.",
            suffix="stale_contact_link",
        )
    metadata = dict(conversation.metadata_ or {})
    is_staff_review = (
        command.provenance is ConversationOnlyLinkProvenance.staff_reviewed_claim
    )
    review = command.staff_review
    if is_staff_review != (review is not None) or (
        not is_staff_review and command.ai_session_id is None
    ):
        raise ContactLinkError("Conversation-only link evidence is required.")
    if review is not None:
        ai_intake = dict(metadata.get("ai_intake") or {})
        claim = ReviewableAccountClaim.from_conversation(conversation)
        previous_link = dict(metadata.get(CONVERSATION_ONLY_LINK_KEY) or {})
        expected_claim_id = str(review.claim_id) if review else None
        replayed = (
            conversation.subscriber_id == subscriber.id
            and conversation_only_link_provenance(conversation) is command.provenance
            and previous_link.get("claim_id") == expected_claim_id
        )
        if not replayed and (
            conversation.subscriber_id is not None
            or claim is None
            or claim.claim_id != review.claim_id
            or claim.subscriber_id != subscriber.id
        ):
            raise ContactLinkError(
                "The claimed account changed. Reload the conversation and review it again.",
                suffix="stale_contact_link",
            )
        ai_intake["claimed_account"] = None
        metadata["ai_intake"] = ai_intake

    if conversation.subscriber_id == subscriber.id:
        return ConversationOnlyLink(
            conversation_id=conversation.id,
            subscriber_id=subscriber.id,
            provenance=conversation_only_link_provenance(conversation)
            or command.provenance,
            already_linked=True,
        )

    decision_source = (
        "staff_reviewed_account_claim"
        if is_staff_review
        else "ai_intake_identity_confirmation"
    )
    ai_session_id = str(command.ai_session_id) if command.ai_session_id else None
    contact_resolution = dict(metadata.get("contact_resolution") or {})
    if (
        command.provenance
        is ConversationOnlyLinkProvenance.reseller_represented_customer
    ):
        recorded_reseller_id = str(contact_resolution.get("reseller_id") or "")
        if (
            command.reseller_id is None
            or recorded_reseller_id != str(command.reseller_id)
            or subscriber.reseller_id != command.reseller_id
        ):
            raise ContactLinkError(
                "The Customer does not belong to the reseller on this conversation.",
                suffix="stale_contact_route",
            )

    conversation.subscriber_id = subscriber.id
    contact_resolution.update(
        {
            "status": command.provenance.value,
            "subscriber_id": str(subscriber.id),
            "reseller_id": (
                str(subscriber.reseller_id) if subscriber.reseller_id else None
            ),
            "decision_source": decision_source,
            "ai_session_id": ai_session_id,
        }
    )
    metadata["contact_resolution"] = contact_resolution
    metadata[CONVERSATION_ONLY_LINK_KEY] = {
        "provenance": command.provenance.value,
        "subscriber_id": str(subscriber.id),
        "reseller_id": (
            str(command.reseller_id) if command.reseller_id is not None else None
        ),
        "ai_session_id": ai_session_id,
        "claim_id": str(review.claim_id) if review else None,
        "decided_at": datetime.now(UTC).isoformat(),
    }
    conversation.metadata_ = metadata
    db.flush()
    stage_audit_event(
        db,
        action="inbox_contact_identity_decided",
        entity_type="inbox_conversation",
        entity_id=str(conversation.id),
        actor=AuditActor(
            actor_type=AuditActorType.user if review else AuditActorType.service,
            actor_id=str(review.actor_person_id)
            if review
            else "communications.team_inbox_contact_resolution",
        ),
        metadata={
            "decision_source": decision_source,
            "provenance": command.provenance.value,
            "selected_customer_id": str(subscriber.id),
            "ai_session_id": ai_session_id,
            "claim_id": str(review.claim_id) if review else None,
            "contact_route_created": False,
        },
    )
    emit_event(
        db,
        EventType.custom,
        {
            "name": "team_inbox.conversation_only_link_created.v1",
            "conversation_id": str(conversation.id),
            "subscriber_id": str(subscriber.id),
            "provenance": command.provenance.value,
        },
        actor=command.context.actor,
    )
    return ConversationOnlyLink(
        conversation_id=conversation.id,
        subscriber_id=subscriber.id,
        provenance=command.provenance,
        already_linked=False,
    )


def bind_contact_link_party_contact_point(
    db: Session,
    *,
    contact_link_id: UUID,
    party_contact_point_id: UUID,
    source: str,
    reason: str,
) -> InboxContactLink:
    """Bind an existing Inbox route to reviewed canonical reachability.

    This shadow projection does not change the active route, target account,
    conversation resolution, verification, consent, or authorization. Current
    inbound readers continue to use channel/normalized_contact until a separate
    parity-gated cutover.
    """

    normalized_source = source.strip()
    normalized_reason = reason.strip()
    if not normalized_source:
        raise ContactLinkError("source is required")
    if not normalized_reason:
        raise ContactLinkError("reason is required")
    link = db.get(InboxContactLink, contact_link_id)
    if link is None:
        raise ContactLinkError("Inbox contact link not found.")
    point = db.get(PartyContactPoint, party_contact_point_id)
    if point is None:
        raise ContactLinkError("Party contact point not found.")
    party = db.get(Party, point.party_id)
    if party is None or party.status in {
        PartyIdentityStatus.merged.value,
        PartyIdentityStatus.archived.value,
    }:
        raise ContactLinkError("Party contact point has no routable Party.")
    if not point.is_active:
        raise ContactLinkError("Party contact point is inactive.")
    expected_channel = _INBOX_PARTY_CONTACT_CHANNELS.get(link.channel_type)
    if expected_channel is None:
        raise ContactLinkError(
            f"Inbox channel '{link.channel_type}' has no canonical contact-point "
            "projection contract."
        )
    if point.channel_type != expected_channel:
        raise ContactLinkError(
            "Party contact point channel does not match the Inbox contact link."
        )
    normalized_values = {
        value
        for value in (
            _normalize_contact(db, link.channel_type, point.normalized_value),
            _normalize_contact(db, link.channel_type, point.external_subject_id),
        )
        if value
    }
    if link.normalized_contact not in normalized_values:
        raise ContactLinkError(
            "Party contact point does not match the Inbox normalized contact."
        )
    if link.channel_type in {
        "facebook_messenger",
        "instagram_dm",
    } and not (
        (point.provider or "").strip()
        and (point.provider_account_id or "").strip()
        and (point.external_subject_id or "").strip()
    ):
        raise ContactLinkError(
            "Social Party contact point lacks immutable provider identity scope."
        )
    target_party_id = None
    if link.subscriber_id is not None:
        subscriber = db.get(Subscriber, link.subscriber_id)
        target_party_id = subscriber.party_id if subscriber is not None else None
    elif link.reseller_id is not None:
        reseller = db.get(Reseller, link.reseller_id)
        target_party_id = reseller.party_id if reseller is not None else None
    if target_party_id is None:
        raise ContactLinkError(
            "Inbox contact-link target must have a reviewed Party binding first."
        )
    target_party = db.get(Party, target_party_id)
    if target_party is None or target_party.status in {
        PartyIdentityStatus.merged.value,
        PartyIdentityStatus.archived.value,
    }:
        raise ContactLinkError("Inbox contact-link target has no routable Party.")
    if point.party_id != target_party_id:
        routed_relationship = (
            db.query(PartyRelationship.id)
            .filter(
                PartyRelationship.subject_party_id == point.party_id,
                PartyRelationship.object_party_id == target_party_id,
                PartyRelationship.relationship_type.in_(
                    _ROUTABLE_CONTACT_RELATIONSHIPS
                ),
                PartyRelationship.status == PartyRelationshipStatus.active.value,
            )
            .scalar()
        )
        if routed_relationship is None:
            raise ContactLinkError(
                "Party contact point owner has no active contact relationship to "
                "the Inbox target Party."
            )
    if link.party_contact_point_id is not None:
        if link.party_contact_point_id != point.id:
            raise ContactLinkError(
                "Inbox contact link is already bound to another Party contact "
                "point; use the reviewed merge/repoint workflow."
            )
        if not (
            link.party_contact_point_bound_at is not None
            and (link.party_contact_point_binding_source or "").strip()
            and (link.party_contact_point_binding_reason or "").strip()
        ):
            raise ContactLinkError(
                "Inbox contact link has incomplete Party contact-point evidence."
            )
        return link
    link.party_contact_point_id = point.id
    link.party_contact_point_bound_at = datetime.now(UTC)
    link.party_contact_point_binding_source = normalized_source
    link.party_contact_point_binding_reason = normalized_reason
    db.flush()
    return link


def _contact_route_lock_key(identity: ObservedInboundIdentity) -> int:
    digest = hashlib.sha256(
        (
            "team-inbox-contact-link:"
            f"{identity.channel_type}:{identity.normalized_endpoint}:"
            f"{identity.provider or ''}:{identity.provider_account_id or ''}:"
            f"{identity.external_subject_id or ''}"
        ).encode()
    ).digest()[:8]
    return int.from_bytes(digest, byteorder="big", signed=True)


def scoped_contact_link_clauses(
    identity: ObservedInboundIdentity,
) -> tuple[ColumnElement[bool], ...]:
    clauses: list[ColumnElement[bool]] = [
        InboxContactLink.channel_type == identity.channel_type,
        InboxContactLink.normalized_contact == identity.normalized_endpoint,
        InboxContactLink.is_active.is_(True),
    ]
    if identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS:
        if not (
            identity.provider
            and identity.provider_account_id
            and identity.external_subject_id
        ):
            clauses.extend(
                (
                    InboxContactLink.provider.is_(None),
                    InboxContactLink.provider_account_id.is_(None),
                    InboxContactLink.external_subject_id.is_(None),
                )
            )
        else:
            clauses.extend(
                (
                    InboxContactLink.provider == identity.provider,
                    InboxContactLink.provider_account_id
                    == identity.provider_account_id,
                    InboxContactLink.external_subject_id
                    == identity.external_subject_id,
                )
            )
    return tuple(clauses)


def active_contact_link_id(db: Session, conversation: InboxConversation) -> UUID | None:
    """Return the reviewed route version used for optimistic concurrency."""

    try:
        identity = observed_inbound_identity(db, conversation)
    except ContactLinkError:
        return None
    return db.scalar(
        select(InboxContactLink.id).where(*scoped_contact_link_clauses(identity))
    )


def active_contact_link_id_for_conversation(
    db: Session, conversation_id: UUID
) -> UUID | None:
    """Resolve active contact-link evidence without leaking ORM reads to adapters."""

    conversation = db.get(InboxConversation, conversation_id)
    if conversation is None or not conversation.is_active:
        return None
    return active_contact_link_id(db, conversation)


def _repair_contact_history_batch(
    db: Session,
    *,
    source_conversation: InboxConversation,
    contact_link: InboxContactLink,
    subscriber: Subscriber,
    linked_reseller_id: UUID | None,
    after_created_at: datetime | None = None,
    after_conversation_id: UUID | None = None,
    limit: int = 100,
) -> HistoricalContactRepairResult:
    identity = observed_inbound_identity(db, source_conversation)
    query = (
        db.query(InboxConversation)
        .filter(InboxConversation.id != source_conversation.id)
        .filter(InboxConversation.channel_type == source_conversation.channel_type)
        .filter(InboxConversation.contact_address == identity.normalized_endpoint)
        .filter(InboxConversation.subscriber_id.is_(None))
        .filter(InboxConversation.is_active.is_(True))
    )
    if after_created_at is not None and after_conversation_id is not None:
        query = query.filter(
            or_(
                InboxConversation.created_at > after_created_at,
                and_(
                    InboxConversation.created_at == after_created_at,
                    InboxConversation.id > after_conversation_id,
                ),
            )
        )
    rows = (
        query.order_by(InboxConversation.created_at, InboxConversation.id)
        .with_for_update()
        .limit(max(1, min(limit, 200)) + 1)
        .all()
    )
    batch = rows[: max(1, min(limit, 200))]
    repaired: list[UUID] = []
    now = datetime.now(UTC)
    for historical in batch:
        if (
            identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
            and observed_inbound_identity(db, historical) != identity
        ):
            continue
        historical.subscriber_id = subscriber.id
        metadata = dict(historical.metadata_ or {})
        resolution = dict(metadata.get("contact_resolution") or {})
        resolution.update(
            {
                "status": "linked_subscriber",
                "normalized_contact": identity.normalized_endpoint,
                "subscriber_id": str(subscriber.id),
                "reseller_id": str(linked_reseller_id) if linked_reseller_id else None,
                "manual_contact_link_id": str(contact_link.id),
                "repair_source_conversation_id": str(source_conversation.id),
            }
        )
        metadata["contact_resolution"] = resolution
        metadata["subscriber_link_repaired_at"] = now.isoformat()
        historical.metadata_ = metadata
        repaired.append(historical.id)
    if batch:
        next_created_at = batch[-1].created_at
        next_conversation_id = batch[-1].id
    else:
        next_created_at = None
        next_conversation_id = None
    db.flush()
    return HistoricalContactRepairResult(
        scanned=len(batch),
        repaired_conversation_ids=tuple(repaired),
        next_created_at=next_created_at,
        next_conversation_id=next_conversation_id,
        has_more=len(rows) > len(batch),
    )


def schedule_contact_history_repair_after_commit(
    db: Session,
    *,
    contact_link_id: UUID,
    source_conversation_id: UUID,
    cursor: HistoricalContactRepairResult,
) -> None:
    next_created_at = cursor.next_created_at
    next_conversation_id = cursor.next_conversation_id
    if not cursor.has_more or next_created_at is None or next_conversation_id is None:
        return

    def enqueue(_callback_db: Session) -> None:
        from app.tasks.team_inbox import repair_contact_link_history

        repair_contact_link_history.apply_async(
            kwargs={
                "contact_link_id": str(contact_link_id),
                "source_conversation_id": str(source_conversation_id),
                "after_created_at": next_created_at.isoformat(),
                "after_conversation_id": str(next_conversation_id),
                "limit": 200,
            },
            retry=False,
        )

    run_after_commit(db, enqueue)


def _repair_contact_link_history_batch(
    db: Session,
    *,
    contact_link_id: UUID,
    source_conversation_id: UUID,
    after_created_at: datetime,
    after_conversation_id: UUID,
    limit: int = 200,
) -> HistoricalContactRepairResult:
    contact_link = db.scalar(
        select(InboxContactLink)
        .where(
            InboxContactLink.id == contact_link_id,
            InboxContactLink.is_active.is_(True),
        )
        .with_for_update()
    )
    source = db.get(InboxConversation, source_conversation_id)
    if contact_link is None or source is None or contact_link.subscriber_id is None:
        return HistoricalContactRepairResult(0, (), None, None, False)
    subscriber = db.get(Subscriber, contact_link.subscriber_id)
    if subscriber is None:
        return HistoricalContactRepairResult(0, (), None, None, False)
    return _repair_contact_history_batch(
        db,
        source_conversation=source,
        contact_link=contact_link,
        subscriber=subscriber,
        linked_reseller_id=subscriber.reseller_id,
        after_created_at=after_created_at,
        after_conversation_id=after_conversation_id,
        limit=limit,
    )


def repair_contact_link_history_batch(
    db: Session, command: RepairContactLinkHistoryCommand
) -> HistoricalContactRepairResult:
    return execute_owner_command(
        db,
        definition=_CONTACT_LINK_COMMAND,
        context=command.context,
        operation=lambda: _repair_contact_link_history_batch(
            db,
            contact_link_id=command.contact_link_id,
            source_conversation_id=command.source_conversation_id,
            after_created_at=command.after_created_at,
            after_conversation_id=command.after_conversation_id,
            limit=command.limit,
        ),
    )


def lock_conversation_contact_route(
    db: Session, *, conversation_id: UUID
) -> tuple[InboxConversation, str]:
    """Lock an endpoint before its conversation so route-wide repair cannot race."""

    snapshot = db.get(InboxConversation, conversation_id)
    if snapshot is None or not snapshot.is_active:
        raise ConversationContactLinkError()
    if not snapshot.channel_type or not snapshot.contact_address:
        raise ContactLinkError("Conversation does not have a linkable contact address.")
    normalized_contact = _normalize_contact(
        db, snapshot.channel_type, snapshot.contact_address
    )
    if not normalized_contact:
        raise ContactLinkError("Conversation contact address cannot be normalized.")
    channel_type = snapshot.channel_type
    identity = observed_inbound_identity(db, snapshot)
    if db.get_bind().dialect.name == "postgresql":
        db.execute(
            text("SELECT pg_advisory_xact_lock(:key)"),
            {"key": _contact_route_lock_key(identity)},
        )
    conversation = db.scalar(
        select(InboxConversation)
        .where(
            InboxConversation.id == conversation_id,
            InboxConversation.is_active.is_(True),
        )
        .with_for_update()
    )
    if conversation is None:
        raise ConversationContactLinkError()
    locked_normalized = _normalize_contact(
        db, conversation.channel_type, conversation.contact_address or ""
    )
    if (
        conversation.channel_type != channel_type
        or locked_normalized != normalized_contact
    ):
        raise ContactLinkError(
            "The conversation contact route changed. Refresh and try again.",
            suffix="stale_contact_route",
        )
    if observed_inbound_identity(db, conversation) != identity:
        raise ContactLinkError(
            "The provider identity scope changed. Refresh and try again.",
            suffix="stale_contact_route",
        )
    return conversation, normalized_contact


def link_conversation_contact(
    db: Session, command: LinkConversationContactCommand
) -> ContactLinkResult:
    """Apply a reviewed endpoint association inside an active owner command."""

    if not owner_command_active(db):
        raise ContactLinkError(
            "Contact links require an active owner command.",
            suffix="owner_command_required",
        )
    conversation: InboxConversation
    normalized_contact: str
    conversation, normalized_contact = lock_conversation_contact_route(
        db,
        conversation_id=command.conversation_id,
    )
    identity = observed_inbound_identity(db, conversation)
    if command.expected_identity_evidence_digest is not None:
        evidence = lock_conversation_identity_evidence(db, conversation)
        if (
            identity_evidence_digest(evidence)
            != command.expected_identity_evidence_digest
        ):
            raise ContactLinkError(
                "Contact matches changed. Refresh the review before continuing.",
                suffix="stale_identity_review",
            )
    subscriber, reseller = _target(
        db,
        subscriber_id=(
            command.target.target_id
            if command.target.target_type is ContactLinkTargetType.subscriber
            else None
        ),
        reseller_id=(
            command.target.target_id
            if command.target.target_type is ContactLinkTargetType.reseller
            else None
        ),
    )
    if command.expected_identity_evidence_digest is not None:
        selected_party_id = (
            subscriber.party_id
            if subscriber is not None
            else reseller.party_id
            if reseller is not None
            else None
        )
        if selected_party_id not in evidence.authoritative_party_ids:
            raise ContactLinkError(
                "The selected Customer no longer matches the sender.",
                suffix="customer_not_matched",
            )

    now = datetime.now(UTC)
    deactivated: list[UUID] = []
    active_link: InboxContactLink | None = db.scalar(
        select(InboxContactLink)
        .where(*scoped_contact_link_clauses(identity))
        .with_for_update()
    )
    if command.check_expected_active_link and (
        (active_link.id if active_link is not None else None)
        != command.expected_active_link_id
    ):
        raise ContactLinkError(
            "The reviewed contact link changed. Refresh and try again.",
            suffix="stale_contact_link",
        )
    same_target = bool(
        active_link is not None
        and active_link.subscriber_id == (subscriber.id if subscriber else None)
        and active_link.reseller_id == (reseller.id if reseller else None)
    )
    if active_link is not None and not same_target:
        active_link.is_active = False
        metadata = dict(active_link.metadata_ or {})
        metadata["deactivated_at"] = now.isoformat()
        metadata["deactivated_by_person_id"] = (
            str(command.actor_person_id) if command.actor_person_id else None
        )
        metadata["deactivated_for_conversation_id"] = str(conversation.id)
        active_link.metadata_ = metadata
        deactivated.append(active_link.id)
        # PostgreSQL must observe the partial-index release before the
        # replacement INSERT. A single combined flush can insert first.
        db.flush()

    contact_link = active_link if same_target else None
    if contact_link is None:
        provider_scoped = bool(
            identity.channel_type in _PROVIDER_SCOPED_IDENTITY_CHANNELS
            and identity.provider
            and identity.provider_account_id
            and identity.external_subject_id
        )
        contact_link = InboxContactLink(
            channel_type=conversation.channel_type,
            normalized_contact=normalized_contact,
            provider=identity.provider if provider_scoped else None,
            provider_account_id=(
                identity.provider_account_id if provider_scoped else None
            ),
            external_subject_id=(
                identity.external_subject_id if provider_scoped else None
            ),
            subscriber_id=subscriber.id if subscriber is not None else None,
            reseller_id=reseller.id if reseller is not None else None,
            linked_by_person_id=command.actor_person_id,
            source=command.source.value,
            is_active=True,
            metadata_={
                "conversation_id": str(conversation.id),
                "note": command.note,
            },
        )
        db.add(contact_link)
        db.flush()

    prior_subscriber_id = conversation.subscriber_id
    prior_metadata = dict(conversation.metadata_ or {})
    conversation.subscriber_id = subscriber.id if subscriber is not None else None
    metadata = dict(conversation.metadata_ or {})
    contact_resolution = dict(metadata.get("contact_resolution") or {})
    linked_reseller_id = reseller.id if reseller is not None else None
    if subscriber is not None and subscriber.reseller_id is not None:
        linked_reseller_id = subscriber.reseller_id
    contact_resolution.update(
        {
            "status": "linked_subscriber" if subscriber else "linked_reseller",
            "normalized_contact": normalized_contact,
            "subscriber_id": str(subscriber.id) if subscriber else None,
            "reseller_id": str(linked_reseller_id) if linked_reseller_id else None,
            "manual_contact_link_id": str(contact_link.id),
        }
    )
    metadata["contact_resolution"] = contact_resolution
    # A reviewed staff link supersedes any chat-only decision on this thread.
    metadata.pop(CONVERSATION_ONLY_LINK_KEY, None)
    existing_manual_link = metadata.get("manual_contact_link")
    if not (
        same_target
        and isinstance(existing_manual_link, dict)
        and existing_manual_link.get("id") == str(contact_link.id)
    ):
        metadata["manual_contact_link"] = {
            "id": str(contact_link.id),
            "linked_at": now.isoformat(),
            "linked_by_person_id": (
                str(command.actor_person_id) if command.actor_person_id else None
            ),
            "note": command.note,
        }
    conversation.metadata_ = metadata

    repaired_conversation_ids: list[UUID] = []
    if subscriber is not None:
        repair = _repair_contact_history_batch(
            db,
            source_conversation=conversation,
            contact_link=contact_link,
            subscriber=subscriber,
            linked_reseller_id=linked_reseller_id,
            limit=100,
        )
        repaired_conversation_ids.extend(repair.repaired_conversation_ids)
        schedule_contact_history_repair_after_commit(
            db,
            contact_link_id=contact_link.id,
            source_conversation_id=conversation.id,
            cursor=repair,
        )

    current_changed = (
        prior_subscriber_id != conversation.subscriber_id or prior_metadata != metadata
    )
    changed = bool(
        deactivated or not same_target or repaired_conversation_ids or current_changed
    )
    if changed:
        emit_event(
            db,
            EventType.custom,
            {
                "name": "team_inbox.contact_link_changed.v1",
                "conversation_id": str(conversation.id),
                "contact_link_id": str(contact_link.id),
                "target_type": command.target.target_type.value,
                "target_id": str(command.target.target_id),
                "source": command.source.value,
                "disposition": (
                    ContactLinkDisposition.replaced.value
                    if deactivated
                    else ContactLinkDisposition.created.value
                    if not same_target
                    else ContactLinkDisposition.repaired.value
                ),
                "repaired_conversation_count": len(repaired_conversation_ids),
            },
            actor=command.context.actor,
        )
    disposition = (
        ContactLinkDisposition.replaced
        if deactivated
        else ContactLinkDisposition.created
        if not same_target
        else ContactLinkDisposition.repaired
        if changed
        else ContactLinkDisposition.reused
    )
    return ContactLinkResult(
        contact_link_id=contact_link.id,
        channel_type=contact_link.channel_type,
        normalized_contact=contact_link.normalized_contact,
        subscriber_id=contact_link.subscriber_id,
        reseller_id=contact_link.reseller_id,
        previous_link_ids_deactivated=tuple(deactivated),
        repaired_conversation_ids=tuple(repaired_conversation_ids),
        disposition=disposition,
        replayed=not changed,
    )


def link_conversation_contact_by_id(
    db: Session,
    command: LinkConversationContactCommand,
) -> ContactLinkResult:
    return link_conversation_contact(db, command)


def link_conversation_contact_by_id_committed(
    db: Session,
    command: LinkConversationContactCommand,
) -> ContactLinkResult:
    return execute_owner_command(
        db,
        definition=_CONTACT_LINK_COMMAND,
        context=command.context,
        operation=lambda: link_conversation_contact_by_id(db, command),
    )
