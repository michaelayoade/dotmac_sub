from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import getaddresses
from uuid import UUID

from sqlalchemy.orm import Session

from app.models.team_inbox import (
    InboxConversation,
    InboxConversationTeam,
    InboxTeamRole,
    InboxTeamSource,
    TeamInboxAiRoute,
    TeamInboxChannelRoute,
    TeamInboxEmailRoute,
)
from app.services import team_outbound
from app.services.domain_errors import DomainError


@dataclass(frozen=True, slots=True)
class AiRoutePatch:
    route_id: UUID
    service_team_id: UUID | None = None
    display_name: str | None = None
    confidence_threshold: float | None = None
    priority: int | None = None
    is_active: bool | None = None
    expected_updated_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.confidence_threshold is not None and (
            not math.isfinite(self.confidence_threshold)
            or not 0 <= self.confidence_threshold <= 1
        ):
            raise DomainError(
                code="communications.team_inbox_routing.invalid_route_threshold",
                message="Confidence must be between zero and one.",
            )


@dataclass(frozen=True, slots=True)
class AiRouteUpdateOutcome:
    route_id: UUID
    service_team_id: UUID
    is_active: bool


@dataclass(frozen=True, slots=True)
class MailboxRouteEdit:
    route_id: UUID
    expected_updated_at: datetime
    email_address: str
    service_team_id: UUID
    priority: int
    is_primary: bool
    outbound_email_sender_key: str | None

    def __post_init__(self) -> None:
        if not 0 <= self.priority <= 1000:
            raise EmailRouteError("Priority must be between 0 and 1000.")


@dataclass(frozen=True, slots=True)
class MailboxRouteEditOutcome:
    route_id: UUID
    service_team_id: UUID
    email_address: str
    is_primary: bool


def _route_time(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


@dataclass(frozen=True)
class EmailTeamRecipientMatch:
    service_team_id: str
    email_address: str
    recipient_kind: str
    is_primary_route: bool
    priority: int
    metadata: dict


@dataclass(frozen=True)
class EmailTeamRoutingPlan:
    primary_service_team_id: str | None
    participant_service_team_ids: list[str]
    matches: list[EmailTeamRecipientMatch]
    unmatched_recipients: list[str]


def normalize_email_address(value: str | None) -> str | None:
    if not value:
        return None
    parsed = getaddresses([value])
    address = parsed[0][1] if parsed else value
    normalized = address.strip().lower()
    return normalized or None


def normalize_email_addresses(values: list[str] | tuple[str, ...] | None) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        for _name, address in getaddresses([str(raw)]):
            value = normalize_email_address(address)
            if value and value not in seen:
                seen.add(value)
                normalized.append(value)
    return normalized


def _coerce_uuid(value: str | UUID | None) -> str | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return str(value)
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError):
        return None


def owned_mailbox_addresses(db: Session) -> frozenset[str]:
    """Every normalized address that belongs to us rather than to a customer.

    The routing table is the register of our mailboxes, so this owner answers
    "is this one of ours?" — a participant projection must not admit our own
    support address as a party to the conversation, and neither should any
    later reply-to or recipient rule.

    Includes deactivated routes deliberately: a mailbox we have retired is
    still not a customer, and old messages carry it in their headers.
    """
    routed = {
        str(address).strip().lower()
        for (address,) in db.query(TeamInboxEmailRoute.email_address).all()
        if str(address or "").strip()
    }
    from app.config import settings

    configured = {
        normalized
        for normalized in (
            normalize_email_address(value)
            for value in settings.team_inbox_smtp_inbound_recipients.split(",")
        )
        if normalized
    }
    probe = normalize_email_address(settings.team_inbox_smtp_probe_recipient)
    if probe:
        configured.add(probe)
    return frozenset(routed | configured)


def default_service_team_id(db: Session) -> str | None:
    """Owning team for inbound traffic that carries no address to route on.

    Email routes on the recipient mailbox; WhatsApp and the Meta social
    channels have no equivalent, so without a declared default they arrive
    owned by nobody. This reads the one setting and confirms the team is still
    active — it does not invent a second routing authority beside
    ``TeamInboxEmailRoute``.
    """
    from app.config import settings
    from app.models.service_team import ServiceTeam

    configured = _coerce_uuid(
        settings.team_inbox_channel_fallback_service_team_id or None
    )
    if configured is None:
        return None
    team = db.get(ServiceTeam, UUID(configured))
    if team is None or not team.is_active:
        return None
    return configured


def build_email_team_routing_plan(
    db: Session,
    *,
    to_addresses: list[str] | tuple[str, ...] | None = None,
    cc_addresses: list[str] | tuple[str, ...] | None = None,
    fallback_service_team_id: str | UUID | None = None,
) -> EmailTeamRoutingPlan:
    to_normalized = normalize_email_addresses(to_addresses)
    cc_normalized = normalize_email_addresses(cc_addresses)
    all_recipients = list(dict.fromkeys([*to_normalized, *cc_normalized]))
    fallback_team_id = _coerce_uuid(fallback_service_team_id)

    if not all_recipients:
        return EmailTeamRoutingPlan(
            primary_service_team_id=fallback_team_id,
            participant_service_team_ids=[fallback_team_id] if fallback_team_id else [],
            matches=[],
            unmatched_recipients=[],
        )

    routes = (
        db.query(TeamInboxEmailRoute)
        .filter(TeamInboxEmailRoute.is_active.is_(True))
        .filter(TeamInboxEmailRoute.email_address.in_(all_recipients))
        .all()
    )

    matched_addresses = {route.email_address for route in routes}
    matches = [
        EmailTeamRecipientMatch(
            service_team_id=str(route.service_team_id),
            email_address=route.email_address,
            recipient_kind="to" if route.email_address in to_normalized else "cc",
            is_primary_route=route.is_primary,
            priority=route.priority,
            metadata=route.metadata_ if isinstance(route.metadata_, dict) else {},
        )
        for route in routes
    ]
    matches.sort(
        key=lambda match: (
            0 if match.recipient_kind == "to" else 1,
            match.priority,
            0 if match.is_primary_route else 1,
            match.email_address,
        )
    )

    participant_ids: list[str] = []
    for match in matches:
        if match.service_team_id not in participant_ids:
            participant_ids.append(match.service_team_id)
    if fallback_team_id and fallback_team_id not in participant_ids:
        participant_ids.append(fallback_team_id)

    primary_team_id = matches[0].service_team_id if matches else fallback_team_id
    return EmailTeamRoutingPlan(
        primary_service_team_id=primary_team_id,
        participant_service_team_ids=participant_ids,
        matches=matches,
        unmatched_recipients=[
            address for address in all_recipients if address not in matched_addresses
        ],
    )


def build_operator_email_team_routing_plan(
    db: Session,
    *,
    service_team_id: UUID | None,
) -> EmailTeamRoutingPlan:
    """Route an operator-started email through the team's primary mailbox.

    The new-conversation form selects a team rather than receiving mail at a
    mailbox address.  Resolve that team's active primary route explicitly so
    its outbound sender metadata is preserved on the owner link.  Teams with
    no primary mailbox deliberately inherit the application default sender.
    """

    if service_team_id is None:
        return EmailTeamRoutingPlan(
            primary_service_team_id=None,
            participant_service_team_ids=[],
            matches=[],
            unmatched_recipients=[],
        )

    route = (
        db.query(TeamInboxEmailRoute)
        .filter(TeamInboxEmailRoute.service_team_id == service_team_id)
        .filter(TeamInboxEmailRoute.is_active.is_(True))
        .filter(TeamInboxEmailRoute.is_primary.is_(True))
        .order_by(TeamInboxEmailRoute.priority, TeamInboxEmailRoute.email_address)
        .first()
    )
    matches = []
    if route is not None:
        matches.append(
            EmailTeamRecipientMatch(
                service_team_id=str(service_team_id),
                email_address=route.email_address,
                recipient_kind="routing_rule",
                is_primary_route=True,
                priority=route.priority,
                metadata=(route.metadata_ if isinstance(route.metadata_, dict) else {}),
            )
        )
    return EmailTeamRoutingPlan(
        primary_service_team_id=str(service_team_id),
        participant_service_team_ids=[str(service_team_id)],
        matches=matches,
        unmatched_recipients=[],
    )


def apply_email_routing_plan(
    db: Session,
    *,
    conversation: InboxConversation,
    plan: EmailTeamRoutingPlan,
) -> InboxConversation:
    primary_team_id = (
        str(conversation.primary_service_team_id)
        if conversation.primary_service_team_id is not None
        else _coerce_uuid(plan.primary_service_team_id)
    )
    if primary_team_id:
        conversation.primary_service_team_id = UUID(primary_team_id)

    for team_id in plan.participant_service_team_ids:
        normalized_team_id = _coerce_uuid(team_id)
        if not normalized_team_id:
            continue
        team_uuid = UUID(normalized_team_id)
        role = (
            InboxTeamRole.owner.value
            if normalized_team_id == primary_team_id
            else InboxTeamRole.participant.value
        )
        match = next(
            (
                item
                for item in plan.matches
                if item.service_team_id == normalized_team_id
            ),
            None,
        )
        source = (
            InboxTeamSource.recipient_to.value
            if match and match.recipient_kind == "to"
            else InboxTeamSource.recipient_cc.value
            if match and match.recipient_kind == "cc"
            else InboxTeamSource.routing_rule.value
        )
        metadata = dict(match.metadata) if match and match.metadata else {}
        if match:
            metadata["route_email_address"] = match.email_address
            metadata["route_recipient_kind"] = match.recipient_kind
        metadata = _outbound_metadata(metadata)
        link = (
            db.query(InboxConversationTeam)
            .filter(InboxConversationTeam.conversation_id == conversation.id)
            .filter(InboxConversationTeam.service_team_id == team_uuid)
            .first()
        )
        if link is None:
            db.add(
                InboxConversationTeam(
                    conversation_id=conversation.id,
                    service_team_id=team_uuid,
                    role=role,
                    source=source,
                    is_active=True,
                    metadata_=metadata or None,
                )
            )
            continue
        link.role = role
        link.source = source
        link.is_active = True
        if metadata:
            link.metadata_ = {**(link.metadata_ or {}), **metadata}
    db.flush()
    return conversation


def _outbound_metadata(metadata: dict) -> dict:
    allowed = {
        team_outbound.OUTBOUND_EMAIL_ACTIVITY_METADATA_KEY,
        team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY,
        "route_email_address",
        "route_recipient_kind",
        *team_outbound.LEGACY_EMAIL_SENDER_METADATA_KEYS,
    }
    return {key: value for key, value in metadata.items() if key in allowed and value}


class EmailRouteError(ValueError):
    """Rejected email-route change, safe for an admin adapter to render."""


@dataclass(frozen=True)
class EmailRouteRow:
    id: str
    service_team_id: str
    service_team_name: str | None
    email_address: str
    is_primary: bool
    priority: int
    is_active: bool
    outbound_email_sender_key: str | None
    updated_at: datetime


@dataclass(frozen=True)
class ChannelRouteRow:
    id: str
    channel_type: str
    provider: str
    account_scope: str
    display_name: str | None
    service_team_id: str
    service_team_name: str | None
    allow_ai_routing: bool
    priority: int
    is_active: bool
    csat_enabled: bool
    csat_style: str
    csat_message: str
    csat_include_labels: str
    csat_exclude_labels: str
    conversation_mode: str


@dataclass(frozen=True, slots=True)
class ChannelThreadPolicy:
    """The exact inbox route's customer-thread presentation policy.

    ``continuous`` changes presentation only. A newly received issue still
    creates a new conversation record so assignment, SLA, CSAT and reporting
    retain an independent service episode.
    """

    channel_route_id: str | None
    conversation_mode: str


@dataclass(frozen=True)
class AiRouteRow:
    id: str
    channel_type: str
    intent_key: str
    display_name: str | None
    service_team_id: str
    service_team_name: str | None
    confidence_threshold: float
    priority: int
    is_active: bool
    updated_at: datetime


@dataclass(frozen=True)
class ChannelRoutingDecision:
    primary_service_team_id: str | None
    channel_service_team_id: str | None
    ai_service_team_id: str | None
    channel_route_id: str | None
    ai_route_id: str | None
    ai_routing_allowed: bool
    ai_intent_key: str | None
    ai_confidence: float | None
    reason: str


def list_email_routes(
    db: Session, *, include_inactive: bool = True
) -> list[EmailRouteRow]:
    """Every configured inbound mailbox, newest team grouping first.

    This table decides which service team owns an inbound email. It had a model
    and a consumer (``build_email_team_routing_plan``) but no API, so the only
    way to populate it was a direct INSERT — which is why production carried no
    rows against live mailboxes.
    """
    from app.models.service_team import ServiceTeam

    query = (
        db.query(TeamInboxEmailRoute, ServiceTeam)
        .outerjoin(ServiceTeam, ServiceTeam.id == TeamInboxEmailRoute.service_team_id)
        .order_by(
            TeamInboxEmailRoute.priority.asc(),
            TeamInboxEmailRoute.email_address.asc(),
        )
    )
    if not include_inactive:
        query = query.filter(TeamInboxEmailRoute.is_active.is_(True))
    return [
        EmailRouteRow(
            id=str(route.id),
            service_team_id=str(route.service_team_id),
            service_team_name=team.name if team is not None else None,
            email_address=route.email_address,
            is_primary=bool(route.is_primary),
            priority=int(route.priority),
            is_active=bool(route.is_active),
            outbound_email_sender_key=str(
                (route.metadata_ or {}).get(
                    team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY
                )
                or ""
            ).strip()
            or None,
            updated_at=route.updated_at,
        )
        for route, team in query.all()
    ]


def _normalize_key(value: str | None) -> str | None:
    text = "_".join(str(value or "").strip().lower().replace("-", "_").split())
    return text or None


def _normalize_provider(value: str | None) -> str:
    return _normalize_key(value) or "default"


def _normalize_account_scope(value: str | None) -> str:
    return str(value or "default").strip()[:160] or "default"


def _conversation_mode(value: str | None) -> str:
    normalized = _normalize_key(value) or "separate"
    if normalized not in {"separate", "continuous"}:
        raise EmailRouteError("Choose separate conversations or one continuous thread.")
    return normalized


def _active_channel_route(
    db: Session,
    *,
    channel_type: str,
    provider: str | None,
    account_scope: str | None,
) -> TeamInboxChannelRoute | None:
    channel = _valid_channel(channel_type)
    return (
        db.query(TeamInboxChannelRoute)
        .filter(TeamInboxChannelRoute.is_active.is_(True))
        .filter(TeamInboxChannelRoute.channel_type == channel)
        .filter(TeamInboxChannelRoute.provider == _normalize_provider(provider))
        .filter(
            TeamInboxChannelRoute.account_scope
            == _normalize_account_scope(account_scope)
        )
        .order_by(TeamInboxChannelRoute.priority.asc())
        .first()
    )


def resolve_channel_thread_policy(
    db: Session,
    *,
    channel_type: str,
    provider: str | None = None,
    account_scope: str | None = None,
) -> ChannelThreadPolicy:
    """Read the exact route policy; an absent route fails safe to separate."""

    route = _active_channel_route(
        db,
        channel_type=channel_type,
        provider=provider,
        account_scope=account_scope,
    )
    if route is None:
        return ChannelThreadPolicy(
            channel_route_id=None,
            conversation_mode="separate",
        )
    return ChannelThreadPolicy(
        channel_route_id=str(route.id),
        conversation_mode=_conversation_mode(
            str((route.metadata_ or {}).get("conversation_mode") or "separate")
        ),
    )


def _valid_channel(value: str | None, *, allow_any: bool = False) -> str:
    normalized = _normalize_key(value)
    if allow_any and normalized == "any":
        return "any"
    from app.models.team_inbox import InboxChannelType

    allowed = {item.value for item in InboxChannelType}
    if normalized not in allowed:
        raise EmailRouteError("Choose a supported inbox channel.")
    return normalized


def _active_team(db: Session, service_team_id: str | UUID):
    from app.models.service_team import ServiceTeam

    team_uuid = _coerce_uuid(service_team_id)
    if team_uuid is None:
        raise EmailRouteError("Choose a service team.")
    team = db.get(ServiceTeam, UUID(team_uuid))
    if team is None or not team.is_active:
        raise EmailRouteError("Service team not found.")
    return team


def list_channel_routes(
    db: Session, *, include_inactive: bool = True
) -> list[ChannelRouteRow]:
    from app.models.service_team import ServiceTeam

    query = (
        db.query(TeamInboxChannelRoute, ServiceTeam)
        .outerjoin(ServiceTeam, ServiceTeam.id == TeamInboxChannelRoute.service_team_id)
        .order_by(
            TeamInboxChannelRoute.priority.asc(),
            TeamInboxChannelRoute.channel_type.asc(),
            TeamInboxChannelRoute.provider.asc(),
            TeamInboxChannelRoute.account_scope.asc(),
        )
    )
    if not include_inactive:
        query = query.filter(TeamInboxChannelRoute.is_active.is_(True))
    return [
        ChannelRouteRow(
            id=str(route.id),
            channel_type=route.channel_type,
            provider=route.provider,
            account_scope=route.account_scope,
            display_name=route.display_name,
            service_team_id=str(route.service_team_id),
            service_team_name=team.name if team is not None else None,
            allow_ai_routing=bool(route.allow_ai_routing),
            priority=int(route.priority),
            is_active=bool(route.is_active),
            csat_enabled=bool((route.metadata_ or {}).get("csat_enabled", True)),
            csat_style=str((route.metadata_ or {}).get("csat_style") or "stars"),
            csat_message=str(
                (route.metadata_ or {}).get("csat_message")
                or "How would you rate this conversation?"
            ),
            csat_include_labels=", ".join(
                str(value)
                for value in ((route.metadata_ or {}).get("csat_include_labels") or [])
            ),
            csat_exclude_labels=", ".join(
                str(value)
                for value in ((route.metadata_ or {}).get("csat_exclude_labels") or [])
            ),
            conversation_mode=_conversation_mode(
                str((route.metadata_ or {}).get("conversation_mode") or "separate")
            ),
        )
        for route, team in query.all()
    ]


def create_channel_route(
    db: Session,
    *,
    channel_type: str,
    provider: str | None,
    account_scope: str | None,
    service_team_id: str | UUID,
    display_name: str | None = None,
    allow_ai_routing: bool = True,
    priority: int = 100,
    csat_enabled: bool = True,
    csat_style: str = "stars",
    csat_message: str | None = None,
    csat_include_labels: tuple[str, ...] = (),
    csat_exclude_labels: tuple[str, ...] = (),
    conversation_mode: str = "separate",
) -> TeamInboxChannelRoute:
    channel = _valid_channel(channel_type)
    normalized_conversation_mode = _conversation_mode(conversation_mode)
    provider_key = _normalize_provider(provider)
    scope = _normalize_account_scope(account_scope)
    team = _active_team(db, service_team_id)
    existing = (
        db.query(TeamInboxChannelRoute)
        .filter(TeamInboxChannelRoute.channel_type == channel)
        .filter(TeamInboxChannelRoute.provider == provider_key)
        .filter(TeamInboxChannelRoute.account_scope == scope)
        .one_or_none()
    )
    if existing is not None:
        raise EmailRouteError("This channel account is already routed.")
    route = TeamInboxChannelRoute(
        channel_type=channel,
        provider=provider_key,
        account_scope=scope,
        display_name=str(display_name or "").strip()[:160] or None,
        service_team_id=team.id,
        allow_ai_routing=bool(allow_ai_routing),
        priority=int(priority),
        is_active=True,
        metadata_={
            "csat_enabled": bool(csat_enabled),
            "csat_style": "emoji" if csat_style == "emoji" else "stars",
            "csat_message": str(csat_message or "").strip()[:200]
            or "How would you rate this conversation?",
            "csat_include_labels": list(csat_include_labels),
            "csat_exclude_labels": list(csat_exclude_labels),
            "conversation_mode": normalized_conversation_mode,
        },
    )
    db.add(route)
    db.flush()
    return route


def update_channel_route(
    db: Session,
    route_id: str | UUID,
    *,
    service_team_id: str | UUID | None = None,
    display_name: str | None = None,
    allow_ai_routing: bool | None = None,
    priority: int | None = None,
    is_active: bool | None = None,
    csat_enabled: bool | None = None,
    csat_style: str | None = None,
    csat_message: str | None = None,
    csat_include_labels: tuple[str, ...] | None = None,
    csat_exclude_labels: tuple[str, ...] | None = None,
    conversation_mode: str | None = None,
) -> TeamInboxChannelRoute:
    normalized_conversation_mode = (
        _conversation_mode(conversation_mode) if conversation_mode is not None else None
    )
    route_uuid = _coerce_uuid(route_id)
    route = db.get(TeamInboxChannelRoute, UUID(route_uuid)) if route_uuid else None
    if route is None:
        raise EmailRouteError("Channel route not found.")
    if service_team_id:
        route.service_team_id = _active_team(db, service_team_id).id
    if display_name is not None:
        route.display_name = str(display_name or "").strip()[:160] or None
    if allow_ai_routing is not None:
        route.allow_ai_routing = bool(allow_ai_routing)
    if priority is not None:
        route.priority = int(priority)
    if is_active is not None:
        route.is_active = bool(is_active)
    metadata = dict(route.metadata_ or {})
    if csat_enabled is not None:
        metadata["csat_enabled"] = bool(csat_enabled)
    if csat_style is not None:
        metadata["csat_style"] = "emoji" if csat_style == "emoji" else "stars"
    if csat_message is not None:
        metadata["csat_message"] = str(csat_message).strip()[:200] or (
            "How would you rate this conversation?"
        )
    if csat_include_labels is not None:
        metadata["csat_include_labels"] = list(csat_include_labels)
    if csat_exclude_labels is not None:
        metadata["csat_exclude_labels"] = list(csat_exclude_labels)
    if normalized_conversation_mode is not None:
        metadata["conversation_mode"] = normalized_conversation_mode
    route.metadata_ = metadata or None
    db.flush()
    return route


def delete_channel_route(db: Session, route_id: str | UUID) -> None:
    update_channel_route(db, route_id, is_active=False)


def list_ai_routes(db: Session, *, include_inactive: bool = True) -> list[AiRouteRow]:
    from app.models.service_team import ServiceTeam

    query = (
        db.query(TeamInboxAiRoute, ServiceTeam)
        .outerjoin(ServiceTeam, ServiceTeam.id == TeamInboxAiRoute.service_team_id)
        .order_by(
            TeamInboxAiRoute.priority.asc(),
            TeamInboxAiRoute.channel_type.asc(),
            TeamInboxAiRoute.intent_key.asc(),
        )
    )
    if not include_inactive:
        query = query.filter(TeamInboxAiRoute.is_active.is_(True))
    return [
        AiRouteRow(
            id=str(route.id),
            channel_type=route.channel_type,
            intent_key=route.intent_key,
            display_name=route.display_name,
            service_team_id=str(route.service_team_id),
            service_team_name=team.name if team is not None else None,
            confidence_threshold=float(route.confidence_threshold),
            priority=int(route.priority),
            is_active=bool(route.is_active),
            updated_at=route.updated_at,
        )
        for route, team in query.all()
    ]


def create_ai_route(
    db: Session,
    *,
    channel_type: str,
    intent_key: str,
    service_team_id: str | UUID,
    display_name: str | None = None,
    confidence_threshold: float = 0.75,
    priority: int = 100,
) -> TeamInboxAiRoute:
    channel = _valid_channel(channel_type, allow_any=True)
    intent = _normalize_key(intent_key)
    if not intent:
        raise EmailRouteError("AI intent is required.")
    team = _active_team(db, service_team_id)
    threshold = min(max(float(confidence_threshold), 0.0), 1.0)
    existing = (
        db.query(TeamInboxAiRoute)
        .filter(TeamInboxAiRoute.channel_type == channel)
        .filter(TeamInboxAiRoute.intent_key == intent)
        .one_or_none()
    )
    if existing is not None:
        raise EmailRouteError("This AI intake route already exists.")
    route = TeamInboxAiRoute(
        channel_type=channel,
        intent_key=intent,
        display_name=str(display_name or "").strip()[:160] or None,
        service_team_id=team.id,
        confidence_threshold=threshold,
        priority=int(priority),
        is_active=True,
    )
    db.add(route)
    db.flush()
    return route


def update_ai_route(db: Session, *, patch: AiRoutePatch) -> AiRouteUpdateOutcome:
    route = (
        db.query(TeamInboxAiRoute)
        .filter(TeamInboxAiRoute.id == patch.route_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )
    if route is None:
        raise DomainError(
            code="communications.team_inbox_routing.route_not_found",
            message="AI route not found.",
        )
    if patch.expected_updated_at is not None and _route_time(
        route.updated_at
    ) != _route_time(patch.expected_updated_at):
        raise DomainError(
            code="communications.team_inbox_routing.route_changed",
            message="This route changed. Reload settings before editing it.",
        )
    if patch.service_team_id is not None:
        try:
            route.service_team_id = _active_team(db, patch.service_team_id).id
        except EmailRouteError as exc:
            raise DomainError(
                code="communications.team_inbox_routing.invalid_route_team",
                message=str(exc),
            ) from exc
    if patch.display_name is not None:
        route.display_name = patch.display_name.strip()[:160] or None
    if patch.confidence_threshold is not None:
        route.confidence_threshold = patch.confidence_threshold
    if patch.priority is not None:
        route.priority = patch.priority
    if patch.is_active is not None:
        route.is_active = patch.is_active
    db.flush()
    return AiRouteUpdateOutcome(route.id, route.service_team_id, route.is_active)


def _metadata_text(metadata: dict | None, *keys: str) -> str | None:
    if not isinstance(metadata, dict):
        return None
    for key in keys:
        value = metadata.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _metadata_float(metadata: dict | None, *keys: str) -> float | None:
    value = _metadata_text(metadata, *keys)
    if value is None:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def _active_team_id(db: Session, *, team_id: str | None = None) -> str | None:
    """Resolve only an active canonical team identifier.

    AI intake supplies a policy-selected UUID.  It must never recover a team
    from an advisory department label.
    """
    from app.models.service_team import ServiceTeam

    normalized_id = _coerce_uuid(team_id)
    if normalized_id is not None:
        team = db.get(ServiceTeam, UUID(normalized_id))
        if team is not None and team.is_active:
            return normalized_id
    return None


def resolve_channel_routing_decision(
    db: Session,
    *,
    channel_type: str,
    provider: str | None = None,
    account_scope: str | None = None,
    fallback_service_team_id: str | UUID | None = None,
    metadata: dict | None = None,
) -> ChannelRoutingDecision:
    channel = _valid_channel(channel_type)
    provider_key = _normalize_provider(provider)
    scope = _normalize_account_scope(account_scope)
    route = _active_channel_route(
        db,
        channel_type=channel,
        provider=provider_key,
        account_scope=scope,
    )
    channel_team_id = str(route.service_team_id) if route is not None else None
    ai_allowed = route.allow_ai_routing if route is not None else True
    base_team_id = channel_team_id or _coerce_uuid(fallback_service_team_id)
    status = _normalize_key(_metadata_text(metadata, "ai_intake_status"))
    intent = _normalize_key(_metadata_text(metadata, "ai_intent", "intent"))
    category = _normalize_key(_metadata_text(metadata, "ai_category", "category"))
    confidence = _metadata_float(
        metadata, "ai_confidence", "classification_confidence", "confidence"
    )
    if status in {"awaiting_follow_up", "classifying"}:
        return ChannelRoutingDecision(
            primary_service_team_id=None,
            channel_service_team_id=channel_team_id,
            ai_service_team_id=None,
            channel_route_id=str(route.id) if route is not None else None,
            ai_route_id=None,
            ai_routing_allowed=ai_allowed,
            ai_intent_key=intent,
            ai_confidence=confidence,
            reason=(
                "ai_awaiting_follow_up"
                if status == "awaiting_follow_up"
                else "ai_classifying"
            ),
        )
    if status in {"fallback", "failed", "escalated"}:
        fallback_team_id = _active_team_id(
            db,
            team_id=_metadata_text(metadata, "ai_intake_fallback_team_id"),
        )
        selected = fallback_team_id or base_team_id
        return ChannelRoutingDecision(
            primary_service_team_id=selected,
            channel_service_team_id=channel_team_id,
            ai_service_team_id=None,
            channel_route_id=str(route.id) if route is not None else None,
            ai_route_id=None,
            ai_routing_allowed=ai_allowed,
            ai_intent_key=intent,
            ai_confidence=confidence,
            reason="ai_intake_fallback",
        )

    ai_route = None
    route_candidates: list[TeamInboxAiRoute] = []
    intent_keys = [item for item in (intent, category) if item]
    if (
        ai_allowed
        and intent_keys
        and confidence is not None
        and status in {None, "classified"}
    ):
        route_candidates = (
            db.query(TeamInboxAiRoute)
            .filter(TeamInboxAiRoute.is_active.is_(True))
            .filter(TeamInboxAiRoute.intent_key.in_(intent_keys))
            .filter(TeamInboxAiRoute.channel_type.in_((channel, "any")))
            .order_by(
                TeamInboxAiRoute.priority.asc(),
                TeamInboxAiRoute.channel_type.desc(),
            )
            .all()
        )
        ai_route = next(
            (
                item
                for item in route_candidates
                if float(item.confidence_threshold) <= confidence
            ),
            None,
        )
    if ai_route is not None:
        return ChannelRoutingDecision(
            primary_service_team_id=str(ai_route.service_team_id),
            channel_service_team_id=channel_team_id,
            ai_service_team_id=str(ai_route.service_team_id),
            channel_route_id=str(route.id) if route is not None else None,
            ai_route_id=str(ai_route.id),
            ai_routing_allowed=ai_allowed,
            ai_intent_key=intent,
            ai_confidence=confidence,
            reason="ai_intake_route",
        )
    if (
        ai_allowed
        and status == "classified"
        and confidence is not None
        and not route_candidates
    ):
        raw_department_team_id = _metadata_text(metadata, "ai_department_team_id")
        department_team_id = _active_team_id(
            db,
            team_id=raw_department_team_id,
        )
        if department_team_id is not None:
            return ChannelRoutingDecision(
                primary_service_team_id=department_team_id,
                channel_service_team_id=channel_team_id,
                ai_service_team_id=department_team_id,
                channel_route_id=str(route.id) if route is not None else None,
                ai_route_id=None,
                ai_routing_allowed=ai_allowed,
                ai_intent_key=intent,
                ai_confidence=confidence,
                reason="ai_intake_department",
            )
        if _metadata_text(metadata, "ai_department") is not None:
            return ChannelRoutingDecision(
                primary_service_team_id=base_team_id,
                channel_service_team_id=channel_team_id,
                ai_service_team_id=None,
                channel_route_id=str(route.id) if route is not None else None,
                ai_route_id=None,
                ai_routing_allowed=ai_allowed,
                ai_intent_key=intent,
                ai_confidence=confidence,
                reason=(
                    "ai_intake_invalid_team_id"
                    if raw_department_team_id
                    else "ai_intake_missing_team_id"
                ),
            )
    return ChannelRoutingDecision(
        primary_service_team_id=base_team_id,
        channel_service_team_id=channel_team_id,
        ai_service_team_id=None,
        channel_route_id=str(route.id) if route is not None else None,
        ai_route_id=None,
        ai_routing_allowed=ai_allowed,
        ai_intent_key=intent,
        ai_confidence=confidence,
        reason="channel_route" if channel_team_id else "fallback_route",
    )


def resolve_account_status_routing_decision(
    db: Session,
    *,
    channel_type: str,
    provider: str | None = None,
    account_scope: str | None = None,
    fallback_service_team_id: str | UUID | None = None,
    intent_key: str,
) -> ChannelRoutingDecision:
    """Route by an authoritative account status, never by classifier output.

    Used when an identified account's status (for example blocked or
    suspended) already decides the destination.  The classifier's confidence
    and suggested department are deliberately ignored: the highest-priority
    active AI intake route for ``intent_key`` on this channel is used, and when
    none exists (or its team is inactive) the explicit fallback team, then the
    channel team, receives the conversation.  The reason records which path
    was taken.
    """

    channel = _valid_channel(channel_type)
    route = _active_channel_route(
        db,
        channel_type=channel,
        provider=_normalize_provider(provider),
        account_scope=_normalize_account_scope(account_scope),
    )
    channel_team_id = str(route.service_team_id) if route is not None else None
    ai_allowed = route.allow_ai_routing if route is not None else True
    intent = _normalize_key(intent_key)
    status_route = None
    status_team_id = None
    if ai_allowed and intent:
        status_route = (
            db.query(TeamInboxAiRoute)
            .filter(TeamInboxAiRoute.is_active.is_(True))
            .filter(TeamInboxAiRoute.intent_key == intent)
            .filter(TeamInboxAiRoute.channel_type.in_((channel, "any")))
            .order_by(
                TeamInboxAiRoute.priority.asc(),
                TeamInboxAiRoute.channel_type.desc(),
            )
            .first()
        )
        if status_route is not None:
            status_team_id = _active_team_id(
                db, team_id=str(status_route.service_team_id)
            )
    if status_route is not None and status_team_id is not None:
        return ChannelRoutingDecision(
            primary_service_team_id=status_team_id,
            channel_service_team_id=channel_team_id,
            ai_service_team_id=status_team_id,
            channel_route_id=str(route.id) if route is not None else None,
            ai_route_id=str(status_route.id),
            ai_routing_allowed=ai_allowed,
            ai_intent_key=intent,
            ai_confidence=None,
            reason="account_status_route",
        )
    fallback_team_id = (
        _active_team_id(db, team_id=_coerce_uuid(fallback_service_team_id))
        or channel_team_id
    )
    return ChannelRoutingDecision(
        primary_service_team_id=fallback_team_id,
        channel_service_team_id=channel_team_id,
        ai_service_team_id=None,
        channel_route_id=str(route.id) if route is not None else None,
        ai_route_id=None,
        ai_routing_allowed=ai_allowed,
        ai_intent_key=intent,
        ai_confidence=None,
        reason="account_status_fallback",
    )


def _demote_other_primaries(
    db: Session, *, service_team_id: UUID, keep_id: UUID | None = None
) -> None:
    """One primary per team: a second primary would make routing ambiguous."""
    query = (
        db.query(TeamInboxEmailRoute)
        .filter(TeamInboxEmailRoute.service_team_id == service_team_id)
        .filter(TeamInboxEmailRoute.is_primary.is_(True))
    )
    if keep_id is not None:
        query = query.filter(TeamInboxEmailRoute.id != keep_id)
    for row in query.all():
        row.is_primary = False


def create_email_route(
    db: Session,
    *,
    service_team_id: str | UUID,
    email_address: str,
    is_primary: bool = False,
    priority: int = 100,
) -> TeamInboxEmailRoute:
    from app.models.service_team import ServiceTeam

    team_uuid = _coerce_uuid(service_team_id)
    if team_uuid is None:
        raise EmailRouteError("Choose a service team for this mailbox.")
    normalized = normalize_email_address(email_address)
    if not normalized:
        raise EmailRouteError("Enter a valid mailbox address.")

    team = db.get(ServiceTeam, UUID(team_uuid))
    if team is None or not team.is_active:
        raise EmailRouteError("Service team not found.")

    existing = (
        db.query(TeamInboxEmailRoute)
        .filter(TeamInboxEmailRoute.service_team_id == UUID(team_uuid))
        .filter(TeamInboxEmailRoute.email_address == normalized)
        .one_or_none()
    )
    if existing is not None:
        raise EmailRouteError(f"{normalized} is already routed to this team.")

    if is_primary:
        _demote_other_primaries(db, service_team_id=UUID(team_uuid))

    route = TeamInboxEmailRoute(
        service_team_id=UUID(team_uuid),
        email_address=normalized,
        is_primary=bool(is_primary),
        priority=int(priority),
        is_active=True,
    )
    db.add(route)
    db.flush()
    return route


def update_email_route(
    db: Session,
    route_id: str | UUID,
    *,
    is_primary: bool | None = None,
    priority: int | None = None,
    is_active: bool | None = None,
    outbound_email_sender_key: str | None = None,
    update_outbound_email_sender: bool = False,
) -> TeamInboxEmailRoute:
    route_uuid = _coerce_uuid(route_id)
    route = db.get(TeamInboxEmailRoute, UUID(route_uuid)) if route_uuid else None
    if route is None:
        raise EmailRouteError("Email route not found.")

    if update_outbound_email_sender:
        from app.services.email import list_smtp_sender_options

        sender_key = str(outbound_email_sender_key or "").strip().lower()
        active_keys = {option.sender_key for option in list_smtp_sender_options(db)}
        if sender_key and sender_key not in active_keys:
            raise EmailRouteError("Choose an active SMTP sender profile.")
        metadata = dict(route.metadata_ or {})
        if sender_key:
            metadata[team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY] = sender_key
        else:
            metadata.pop(team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY, None)
        route.metadata_ = metadata or None

    if priority is not None:
        route.priority = int(priority)
    if is_active is not None:
        route.is_active = bool(is_active)
        # A deactivated mailbox cannot remain the team's primary route.
        if not route.is_active:
            route.is_primary = False
    if is_primary is not None and is_primary and route.is_active:
        _demote_other_primaries(
            db, service_team_id=route.service_team_id, keep_id=route.id
        )
        route.is_primary = True
    elif is_primary is not None and not is_primary:
        route.is_primary = False
    db.flush()
    return route


def edit_mailbox_route(
    db: Session, *, edit: MailboxRouteEdit
) -> MailboxRouteEditOutcome:
    from app.models.service_team import ServiceTeam
    from app.services.email import list_smtp_sender_options

    route = (
        db.query(TeamInboxEmailRoute)
        .filter(TeamInboxEmailRoute.id == edit.route_id)
        .with_for_update()
        .populate_existing()
        .one_or_none()
    )
    if route is None:
        raise EmailRouteError("Mailbox route not found.")
    if _route_time(route.updated_at) != _route_time(edit.expected_updated_at):
        raise EmailRouteError(
            "This mailbox route changed. Reload settings before editing it."
        )
    normalized = normalize_email_address(edit.email_address)
    if (
        normalized is None
        or normalized.count("@") != 1
        or any(char.isspace() for char in normalized)
        or not all(normalized.split("@"))
    ):
        raise EmailRouteError("Enter a valid mailbox address.")
    team = db.get(ServiceTeam, edit.service_team_id)
    if team is None or not team.is_active:
        raise EmailRouteError("Choose an active service team.")
    duplicate = (
        db.query(TeamInboxEmailRoute.id)
        .filter(TeamInboxEmailRoute.service_team_id == edit.service_team_id)
        .filter(TeamInboxEmailRoute.email_address == normalized)
        .filter(TeamInboxEmailRoute.id != edit.route_id)
        .first()
    )
    if duplicate is not None:
        raise EmailRouteError(f"{normalized} is already routed to this team.")
    sender_key = str(edit.outbound_email_sender_key or "").strip().lower()
    if sender_key and sender_key not in {
        option.sender_key for option in list_smtp_sender_options(db)
    }:
        raise EmailRouteError("Choose an active SMTP sender profile.")
    metadata = dict(route.metadata_ or {})
    if sender_key:
        metadata[team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY] = sender_key
    else:
        metadata.pop(team_outbound.OUTBOUND_EMAIL_SENDER_METADATA_KEY, None)
    route.metadata_ = metadata or None
    route.email_address = normalized
    route.service_team_id = edit.service_team_id
    route.priority = edit.priority
    route.is_primary = edit.is_primary and route.is_active
    if route.is_primary:
        _demote_other_primaries(
            db, service_team_id=edit.service_team_id, keep_id=route.id
        )
    db.flush()
    return MailboxRouteEditOutcome(
        route_id=route.id,
        service_team_id=route.service_team_id,
        email_address=route.email_address,
        is_primary=route.is_primary,
    )


def delete_email_route(db: Session, route_id: str | UUID) -> None:
    """Deactivate rather than drop: an inactive route keeps the audit trail of
    which mailbox once belonged to which team."""
    update_email_route(db, route_id, is_active=False, is_primary=False)
