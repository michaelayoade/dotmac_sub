"""Service helpers for admin reseller management routes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models.auth import UserCredential
from app.models.billing import Invoice, Payment, PaymentStatus
from app.models.catalog import (
    CatalogOffer,
    OfferStatus,
    Subscription,
    SubscriptionStatus,
)
from app.models.offer_availability import OfferResellerAvailability
from app.models.rbac import Role
from app.models.subscriber import Reseller, ResellerUser, Subscriber, UserType
from app.models.support import Ticket
from app.schemas.subscriber import ResellerCreate, ResellerUpdate
from app.services import catalog as catalog_service
from app.services import rbac_catalog, reseller_onboarding
from app.services import subscriber as subscriber_service
from app.services.common import coerce_uuid
from app.services.customer_support_links import ticket_customer_any_link_select_filter
from app.services.invoice_collectibility import (
    invoice_balance_sum,
    invoice_balance_sum_by_currency,
    open_invoice_filters,
    overdue_debt_filters,
)
from app.services.list_query import ListDefinition, ListFieldDefinition, ListQuery
from app.services.owner_commands import CommandContext
from app.services.status_presentation import (
    invoice_status_presentation,
    payment_status_presentation,
)

TERMINAL_TICKET_STATUSES = {
    "closed",
    "canceled",
    "merged",
}


@dataclass(frozen=True, slots=True)
class ResellerCatalogOfferOption:
    offer_id: UUID
    name: str
    code: str | None
    plan_family: str | None
    assigned_to_reseller: bool
    active_assignment_count: int

    @property
    def is_restricted(self) -> bool:
        return self.active_assignment_count > 0


@dataclass(frozen=True, slots=True)
class ResellerPortalUserView:
    """Operator-facing identity and access state for one reseller principal."""

    principal_type: str
    principal_id: UUID
    display_name: str
    email: str | None
    username: str | None
    is_active: bool
    invite_pending: bool
    can_send_reset: bool
    can_remove: bool


def _roles_for_form(db: Session) -> list[Role]:
    return list(
        rbac_catalog.list_roles(
            db=db,
            is_active=True,
            order_by="name",
            order_dir="asc",
            limit=500,
            offset=0,
        )
    )


def _portal_invite_form_context(db: Session) -> dict[str, object]:
    policy = reseller_onboarding.get_reseller_portal_invite_policy()
    return {
        "portal_invite_policy": policy,
        "roles": (
            _roles_for_form(db) if policy.subscriber_role_assignment_supported else ()
        ),
    }


def _policy_sets_for_form(db: Session) -> list:
    return list(
        catalog_service.policy_sets.list(
            db=db,
            is_active=True,
            order_by="name",
            order_dir="asc",
            limit=500,
            offset=0,
        )
    )


RESELLER_LIST_DEFINITION = ListDefinition(
    key="resellers",
    fields=(
        ListFieldDefinition("name", "Reseller", sortable=True),
        ListFieldDefinition("status", "Status", filterable=True),
        ListFieldDefinition("created_at", "Created", sortable=True),
    ),
    default_sort="name",
    default_sort_dir="asc",
    per_page_options=(10, 25, 50, 100, 200),
)

_RESELLER_STATUS_FILTERS = {"active", "inactive", "all"}


def build_reseller_list_query(
    *,
    status: str | None = None,
    page: int = 1,
    per_page: int | None = None,
) -> ListQuery:
    """Normalize the admin reseller list through its declared capabilities.

    ui.reseller_list_projection owns the filterable/sortable fields and pagination;
    the route submits raw request values and does not rebuild those rules.
    """
    normalized_status = (status or "active").strip().lower()
    if normalized_status not in _RESELLER_STATUS_FILTERS:
        normalized_status = "active"
    effective_per_page = per_page or RESELLER_LIST_DEFINITION.default_per_page
    if effective_per_page not in RESELLER_LIST_DEFINITION.per_page_options:
        effective_per_page = RESELLER_LIST_DEFINITION.default_per_page
    return RESELLER_LIST_DEFINITION.build_query(
        search=None,
        filters={"status": normalized_status},
        page=max(1, page),
        per_page=effective_per_page,
    )


def list_page_context(
    db: Session,
    *,
    page: int,
    per_page: int,
    status_filter: str = "active",
) -> dict[str, object]:
    list_query = build_reseller_list_query(
        status=status_filter, page=page, per_page=per_page
    )
    normalized_status = list_query.filter_value("status") or "active"
    active_filter = (
        True
        if normalized_status == "active"
        else False
        if normalized_status == "inactive"
        else None
    )
    per_page = list_query.per_page
    query = db.query(Reseller)
    if active_filter is not None:
        query = query.filter(Reseller.is_active.is_(active_filter))
    total = int(query.with_entities(func.count(Reseller.id)).scalar() or 0)
    total_pages = max(1, (total + per_page - 1) // per_page)
    safe_page = min(list_query.page, total_pages)
    offset = (safe_page - 1) * per_page
    resellers = query.order_by(Reseller.name.asc()).limit(per_page).offset(offset).all()
    return {
        "resellers": resellers,
        "reseller_subscriber_counts": count_subscribers_by_reseller_ids(
            db,
            [str(item.id) for item in resellers],
        ),
        "page": safe_page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
        "status_filter": normalized_status,
    }


def new_form_context(db: Session) -> dict[str, object]:
    return {
        "reseller": None,
        "action_url": "/admin/resellers",
        "policy_sets": _policy_sets_for_form(db),
        **_portal_invite_form_context(db),
    }


def edit_form_context(db: Session, *, reseller_id: str) -> dict[str, object]:
    reseller = subscriber_service.resellers.get(db=db, reseller_id=reseller_id)
    return {
        "reseller": reseller,
        "action_url": f"/admin/resellers/{reseller.id}",
        "policy_sets": _policy_sets_for_form(db),
    }


def create_form_error_context(
    db: Session,
    *,
    payload: dict[str, object],
    error: str,
) -> dict[str, object]:
    return {
        "reseller": payload,
        "action_url": "/admin/resellers",
        "policy_sets": _policy_sets_for_form(db),
        "error": error,
        **_portal_invite_form_context(db),
    }


def update_form_error_context(
    db: Session,
    *,
    reseller_id: str,
    payload: dict[str, object],
    error: str,
) -> dict[str, object]:
    payload.update({"id": reseller_id})
    return {
        "reseller": payload,
        "action_url": f"/admin/resellers/{reseller_id}",
        "policy_sets": _policy_sets_for_form(db),
        "error": error,
    }


def parse_reseller_payload(form) -> dict[str, object]:
    def form_str(key: str, default: str = "") -> str:
        value = form.get(key, default)
        return value if isinstance(value, str) else default

    return {
        "name": form_str("name").strip(),
        "code": form_str("code").strip() or None,
        "contact_email": form_str("contact_email").strip() or None,
        "contact_phone": form_str("contact_phone").strip() or None,
        "policy_set_id": form_str("policy_set_id").strip() or None,
        "notes": form_str("notes").strip() or None,
        "is_active": bool(form.get("is_active")),
        # Checked = opt into assigned-only (True); unchecked = inherit the
        # global reseller_default_catalog_open setting (NULL).
        "restrict_to_assigned_offers": (
            True if form.get("restrict_to_assigned_offers") else None
        ),
    }


def parse_create_user_payload(form) -> dict[str, str | None] | None:
    if not bool(form.get("create_user")):
        return None

    def form_str(key: str, default: str = "") -> str:
        value = form.get(key, default)
        return value if isinstance(value, str) else default

    return {
        "first_name": form_str("user_first_name").strip(),
        "last_name": form_str("user_last_name").strip(),
        "email": form_str("user_email").strip(),
        "username": form_str("user_username").strip() or None,
        "role": form_str("user_role").strip() or None,
    }


def validate_create_user_payload(
    user_payload: dict[str, str | None] | None,
) -> str | None:
    if not user_payload:
        return None
    missing = [
        key for key, value in user_payload.items() if key != "role" and not value
    ]
    if missing:
        return "Provide first name, last name, email, and username to create a reseller portal user."
    return None


def create_reseller_from_form(
    db: Session,
    form,
    *,
    context: CommandContext,
    assignment_context: CommandContext | None = None,
) -> tuple[reseller_onboarding.ResellerOnboardingOutcome, str | None]:
    payload = parse_reseller_payload(form)
    try:
        data = ResellerCreate.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(
            exc.errors()[0].get("msg", "Invalid reseller details.")
        ) from exc
    user_payload = parse_create_user_payload(form)
    user_spec = (
        reseller_onboarding.ResellerPortalUserSpec(
            first_name=user_payload["first_name"] or "",
            last_name=user_payload["last_name"] or "",
            email=user_payload["email"] or "",
            username=user_payload.get("username"),
            role_name=user_payload.get("role"),
            send_invite=True,
        )
        if user_payload
        else None
    )
    outcome = reseller_onboarding.create_reseller(
        db,
        reseller_onboarding.CreateResellerCommand(
            context=context,
            reseller=data,
            portal_user=user_spec,
            assignment_context=assignment_context,
        ),
    )
    return outcome, "Invitation queued." if outcome.invite_requested else None


def update_reseller_from_form(db: Session, *, reseller_id: str, form) -> None:
    payload = parse_reseller_payload(form)
    try:
        data = ResellerUpdate.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(
            exc.errors()[0].get("msg", "Invalid reseller details.")
        ) from exc
    subscriber_service.resellers.update(db=db, reseller_id=reseller_id, payload=data)


def update_reseller_active_status(
    db: Session, *, reseller_id: str, is_active: bool
) -> Reseller:
    reseller = get_reseller_by_id(db, reseller_id)
    if not reseller:
        raise ValueError("Reseller not found.")
    reseller.is_active = is_active
    db.commit()
    db.refresh(reseller)
    return reseller


def list_reseller_subscribers(
    db: Session,
    reseller_id: str,
) -> list[ResellerUser]:
    """List managed subscriber accounts linked to the reseller."""

    subscribers = list(
        db.scalars(
            select(Subscriber)
            .where(Subscriber.reseller_id == coerce_uuid(reseller_id))
            .where(Subscriber.user_type != UserType.reseller)
            .where(Subscriber.user_type != UserType.system_user)
            .order_by(Subscriber.created_at.desc())
        ).all()
    )
    links: list[ResellerUser] = []
    for subscriber in subscribers:
        link = cast(
            ResellerUser,
            SimpleNamespace(
                id=subscriber.id,
                reseller_id=subscriber.reseller_id,
                subscriber_id=subscriber.id,
                person_id=subscriber.id,
                is_active=subscriber.is_active,
                created_at=subscriber.created_at,
                person=subscriber,
            ),
        )
        links.append(link)
    return links


def count_reseller_subscribers(db: Session, reseller_id: str) -> int:
    """Count managed subscriber accounts linked to the reseller."""
    count = db.scalar(
        select(func.count(Subscriber.id))
        .where(Subscriber.reseller_id == coerce_uuid(reseller_id))
        .where(Subscriber.user_type != UserType.reseller)
        .where(Subscriber.user_type != UserType.system_user)
    )
    return int(count or 0)


def count_subscribers_by_reseller_ids(
    db: Session,
    reseller_ids: list[str],
) -> dict[str, int]:
    """Return subscriber counts keyed by reseller_id for list pages."""
    if not reseller_ids:
        return {}
    reseller_uuids = [coerce_uuid(item) for item in reseller_ids]
    rows = db.execute(
        select(
            Subscriber.reseller_id,
            func.count(Subscriber.id),
        )
        .where(Subscriber.reseller_id.in_(reseller_uuids))
        .where(Subscriber.user_type != UserType.reseller)
        .where(Subscriber.user_type != UserType.system_user)
        .group_by(Subscriber.reseller_id)
    ).all()
    counts: dict[str, int] = {str(row[0]): int(row[1]) for row in rows if row[0]}
    return counts


def list_reseller_subscribers_page(
    db: Session,
    reseller_id: str,
    *,
    limit: int,
    offset: int,
) -> list[ResellerUser]:
    """List a page of managed subscriber accounts linked to the reseller."""
    subscribers = list(
        db.scalars(
            select(Subscriber)
            .where(Subscriber.reseller_id == coerce_uuid(reseller_id))
            .where(Subscriber.user_type != UserType.reseller)
            .where(Subscriber.user_type != UserType.system_user)
            .order_by(Subscriber.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    )
    links: list[ResellerUser] = []
    for subscriber in subscribers:
        link = cast(
            ResellerUser,
            SimpleNamespace(
                id=subscriber.id,
                reseller_id=subscriber.reseller_id,
                subscriber_id=subscriber.id,
                person_id=subscriber.id,
                is_active=subscriber.is_active,
                created_at=subscriber.created_at,
                person=subscriber,
            ),
        )
        links.append(link)
    return links


def list_reseller_people(db: Session) -> list[Subscriber]:
    """List person-type subscribers for linking to resellers."""
    return cast(
        list[Subscriber],
        subscriber_service.subscribers.list(
            db=db,
            business_account_id=None,
            subscriber_type="person",
            order_by="created_at",
            order_dir="asc",
            limit=500,
            offset=0,
        ),
    )


def get_reseller_detail_context(
    db: Session,
    reseller_id: str,
    *,
    page: int = 1,
    per_page: int = 50,
) -> dict | None:
    """Load reseller detail page data: reseller with linked subscribers list.

    Returns None if the reseller is not found.
    """
    reseller = get_reseller_by_id(db, reseller_id)
    if not reseller:
        return None
    reseller_uuid = coerce_uuid(reseller_id)
    linked_subscriber_ids = (
        select(Subscriber.id)
        .where(Subscriber.reseller_id == reseller_uuid)
        .where(Subscriber.user_type != UserType.reseller)
        .where(Subscriber.user_type != UserType.system_user)
    )
    total_subscribers = count_reseller_subscribers(db, reseller_id)
    safe_per_page = max(10, min(per_page, 200))
    safe_page = max(1, page)
    total_pages = max(1, (total_subscribers + safe_per_page - 1) // safe_per_page)
    if safe_page > total_pages:
        safe_page = total_pages
    offset = (safe_page - 1) * safe_per_page
    reseller_subscribers = list_reseller_subscribers_page(
        db,
        reseller_id,
        limit=safe_per_page,
        offset=offset,
    )
    subscriber_status_counts: dict[str, int] = {}
    for status, count in db.execute(
        select(Subscriber.status, func.count(Subscriber.id))
        .where(Subscriber.id.in_(linked_subscriber_ids))
        .group_by(Subscriber.status)
    ):
        key = getattr(status, "value", str(status))
        subscriber_status_counts[key] = count

    portal_user_links = list(
        db.scalars(
            select(ResellerUser)
            .where(ResellerUser.reseller_id == reseller_uuid)
            .order_by(ResellerUser.created_at.asc())
        ).all()
    )
    legacy_principal_ids = [
        link.subscriber_id
        for link in portal_user_links
        if link.subscriber_id is not None
    ]
    first_class_principal_ids = [
        link.id for link in portal_user_links if link.subscriber_id is None
    ]
    legacy_principals = {
        subscriber.id: subscriber
        for subscriber in db.scalars(
            select(Subscriber).where(
                Subscriber.id.in_(legacy_principal_ids or [UUID(int=0)])
            )
        ).all()
    }
    credentials = list(
        db.scalars(
            select(UserCredential).where(
                or_(
                    UserCredential.subscriber_id.in_(
                        legacy_principal_ids or [UUID(int=0)]
                    ),
                    UserCredential.reseller_user_id.in_(
                        first_class_principal_ids or [UUID(int=0)]
                    ),
                )
            )
        ).all()
    )
    credential_by_principal: dict[UUID, UserCredential] = {}
    for credential_row in credentials:
        credential_principal_id = (
            credential_row.reseller_user_id or credential_row.subscriber_id
        )
        if credential_principal_id is not None:
            credential_by_principal[credential_principal_id] = credential_row
    portal_user_views: list[ResellerPortalUserView] = []
    for link in portal_user_links:
        if link.subscriber_id is None:
            principal_type = "reseller_user"
            principal_id = link.id
            display_name = link.full_name or "Unnamed reseller user"
            email = link.email
        else:
            principal = legacy_principals.get(link.subscriber_id)
            if principal is None:
                continue
            principal_type = "subscriber"
            principal_id = principal.id
            display_name = principal.display_name or (
                f"{principal.first_name} {principal.last_name}".strip()
            )
            email = principal.email
        credential = credential_by_principal.get(principal_id)
        is_active = bool(
            link.is_active and credential is not None and credential.is_active
        )
        portal_user_views.append(
            ResellerPortalUserView(
                principal_type=principal_type,
                principal_id=principal_id,
                display_name=display_name or "Unnamed reseller user",
                email=email,
                username=credential.username if credential is not None else None,
                is_active=is_active,
                invite_pending=bool(
                    is_active
                    and credential is not None
                    and credential.must_change_password
                ),
                can_send_reset=bool(is_active and email),
                can_remove=bool(link.is_active),
            )
        )
    reseller_portal_users = sum(1 for view in portal_user_views if view.is_active)

    active_services = 0
    pending_services = 0
    suspended_services = 0
    subscriptions_total = 0
    outstanding_balance = Decimal("0.00")
    outstanding_balance_by_currency: list[dict[str, object]] = []
    overdue_invoices = 0
    recent_invoices: list[Invoice] = []
    recent_payments: list[Payment] = []
    recent_tickets: list[Ticket] = []
    recent_subscriptions: list[Subscription] = []
    explicit_available_offers: list[CatalogOffer] = []
    explicit_available_offers_total = 0
    payments_30d_total = Decimal("0.00")
    payments_30d_count = 0
    open_tickets = 0

    if total_subscribers:
        subscriptions_total = int(
            db.scalar(
                select(func.count(Subscription.id)).where(
                    Subscription.subscriber_id.in_(linked_subscriber_ids)
                )
            )
            or 0
        )
        active_services = int(
            db.scalar(
                select(func.count(Subscription.id))
                .where(Subscription.subscriber_id.in_(linked_subscriber_ids))
                .where(Subscription.status == SubscriptionStatus.active)
            )
            or 0
        )
        pending_services = int(
            db.scalar(
                select(func.count(Subscription.id))
                .where(Subscription.subscriber_id.in_(linked_subscriber_ids))
                .where(Subscription.status == SubscriptionStatus.pending)
            )
            or 0
        )
        suspended_services = int(
            db.scalar(
                select(func.count(Subscription.id))
                .where(Subscription.subscriber_id.in_(linked_subscriber_ids))
                .where(Subscription.status == SubscriptionStatus.suspended)
            )
            or 0
        )
        recent_subscriptions = list(
            db.query(Subscription)
            .options(
                joinedload(Subscription.offer), joinedload(Subscription.subscriber)
            )
            .filter(Subscription.subscriber_id.in_(linked_subscriber_ids))
            .order_by(Subscription.created_at.desc())
            .limit(5)
            .all()
        )

        outstanding_balance = invoice_balance_sum(
            db, (Invoice.account_id.in_(linked_subscriber_ids), *open_invoice_filters())
        )
        outstanding_balance_by_currency = [
            {"currency": str(currency or ""), "amount": amount}
            for currency, amount in invoice_balance_sum_by_currency(
                db,
                (
                    Invoice.account_id.in_(linked_subscriber_ids),
                    *open_invoice_filters(),
                ),
            )
        ]
        overdue_invoices = int(
            db.scalar(
                select(func.count(Invoice.id)).where(
                    Invoice.account_id.in_(linked_subscriber_ids),
                    *overdue_debt_filters(),
                )
            )
            or 0
        )
        recent_invoices = list(
            db.query(Invoice)
            .options(joinedload(Invoice.account))
            .filter(Invoice.account_id.in_(linked_subscriber_ids))
            .order_by(Invoice.created_at.desc())
            .limit(5)
            .all()
        )

        payments_since = datetime.now(UTC) - timedelta(days=30)
        payments_30d_total = db.scalar(
            select(func.coalesce(func.sum(Payment.amount), 0))
            .where(Payment.account_id.in_(linked_subscriber_ids))
            .where(Payment.status == PaymentStatus.succeeded)
            .where(Payment.created_at >= payments_since)
        ) or Decimal("0.00")
        payments_30d_count = int(
            db.scalar(
                select(func.count(Payment.id))
                .where(Payment.account_id.in_(linked_subscriber_ids))
                .where(Payment.status == PaymentStatus.succeeded)
                .where(Payment.created_at >= payments_since)
            )
            or 0
        )
        recent_payments = list(
            db.query(Payment)
            .options(joinedload(Payment.account))
            .filter(Payment.account_id.in_(linked_subscriber_ids))
            .order_by(Payment.created_at.desc())
            .limit(5)
            .all()
        )

        ticket_scope = ticket_customer_any_link_select_filter(
            Ticket, linked_subscriber_ids
        )
        open_tickets = int(
            db.scalar(
                select(func.count(Ticket.id))
                .where(ticket_scope)
                .where(Ticket.status.notin_(list(TERMINAL_TICKET_STATUSES)))
            )
            or 0
        )
        recent_tickets = list(
            db.query(Ticket)
            .filter(ticket_scope)
            .order_by(Ticket.updated_at.desc())
            .limit(5)
            .all()
        )

    explicit_available_offers_total = int(
        db.scalar(
            select(func.count(OfferResellerAvailability.id))
            .where(OfferResellerAvailability.reseller_id == reseller_uuid)
            .where(OfferResellerAvailability.is_active.is_(True))
        )
        or 0
    )
    explicit_available_offers = list(
        db.query(CatalogOffer)
        .join(
            OfferResellerAvailability,
            OfferResellerAvailability.offer_id == CatalogOffer.id,
        )
        .filter(OfferResellerAvailability.reseller_id == reseller_uuid)
        .filter(OfferResellerAvailability.is_active.is_(True))
        .filter(CatalogOffer.is_active.is_(True))
        .order_by(CatalogOffer.name.asc())
        .limit(8)
        .all()
    )
    reseller_catalog_offer_options = list_reseller_catalog_offer_options(
        db,
        reseller_id=reseller_uuid,
    )
    return {
        "reseller": reseller,
        "reseller_subscribers": reseller_subscribers,
        "reseller_subscribers_total": total_subscribers,
        "reseller_portal_users": reseller_portal_users,
        "reseller_portal_user_views": tuple(portal_user_views),
        "subscriber_status_counts": subscriber_status_counts,
        "active_services": active_services,
        "pending_services": pending_services,
        "suspended_services": suspended_services,
        "subscriptions_total": subscriptions_total,
        "outstanding_balance": outstanding_balance,
        "outstanding_balance_by_currency": outstanding_balance_by_currency,
        "overdue_invoices": overdue_invoices,
        "payments_30d_total": payments_30d_total,
        "payments_30d_count": payments_30d_count,
        "open_tickets": open_tickets,
        "recent_invoices": recent_invoices,
        "invoice_status_presentations": {
            str(invoice.id): invoice_status_presentation(invoice.status)
            for invoice in recent_invoices
        },
        "recent_payments": recent_payments,
        "payment_status_presentations": {
            str(payment.id): payment_status_presentation(payment.status)
            for payment in recent_payments
        },
        "recent_tickets": recent_tickets,
        "recent_subscriptions": recent_subscriptions,
        "explicit_available_offers": explicit_available_offers,
        "explicit_available_offers_total": explicit_available_offers_total,
        "reseller_catalog_offer_options": reseller_catalog_offer_options,
        "policy_sets": _policy_sets_for_form(db),
        **_portal_invite_form_context(db),
        "reseller_urls": {
            "billing_overview": f"/admin/billing?partner_id={reseller.id}",
            "invoices": f"/admin/billing/invoices?partner_id={reseller.id}",
            "payments": f"/admin/billing/payments?partner_id={reseller.id}",
            "accounts": f"/admin/billing/accounts?reseller_id={reseller.id}",
            "provisioning": f"/admin/provisioning/migrate?reseller_id={reseller.id}",
            "settings": f"/admin/resellers/{reseller.id}#reseller-details",
            "subscribers": f"/admin/resellers/{reseller.id}#linked-subscribers",
            "support": f"/admin/resellers/{reseller.id}#support-activity",
            "catalog": f"/admin/resellers/{reseller.id}#catalog-access",
            "services": f"/admin/resellers/{reseller.id}#service-activity",
        },
        "page": safe_page,
        "per_page": safe_per_page,
        "total_pages": total_pages,
    }


def list_reseller_catalog_offer_options(
    db: Session,
    *,
    reseller_id: UUID,
) -> tuple[ResellerCatalogOfferOption, ...]:
    """Return active offers with explicit-assignment scope for one reseller."""
    offers = tuple(
        db.scalars(
            select(CatalogOffer)
            .where(CatalogOffer.is_active.is_(True))
            .where(CatalogOffer.status == OfferStatus.active)
            .order_by(CatalogOffer.name.asc(), CatalogOffer.id.asc())
            .limit(500)
        ).all()
    )
    if not offers:
        return ()

    offer_ids = tuple(offer.id for offer in offers)
    assignment_rows = tuple(
        db.execute(
            select(
                OfferResellerAvailability.offer_id,
                OfferResellerAvailability.reseller_id,
            ).where(
                OfferResellerAvailability.is_active.is_(True),
                OfferResellerAvailability.offer_id.in_(offer_ids),
            )
        ).all()
    )
    assignment_counts: dict[UUID, int] = {}
    assigned_offer_ids: set[UUID] = set()
    for offer_id, assigned_reseller_id in assignment_rows:
        assignment_counts[offer_id] = assignment_counts.get(offer_id, 0) + 1
        if assigned_reseller_id == reseller_id:
            assigned_offer_ids.add(offer_id)

    return tuple(
        ResellerCatalogOfferOption(
            offer_id=offer.id,
            name=offer.name,
            code=offer.code,
            plan_family=offer.plan_family,
            assigned_to_reseller=offer.id in assigned_offer_ids,
            active_assignment_count=assignment_counts.get(offer.id, 0),
        )
        for offer in offers
    )


def link_existing_subscriber_to_reseller(
    db: Session,
    *,
    reseller_id: str,
    subscriber_id: str,
) -> bool:
    """Link an existing subscriber account to a reseller."""
    r_uuid = coerce_uuid(reseller_id)
    s_uuid = coerce_uuid(subscriber_id)

    subscriber = db.get(Subscriber, s_uuid)
    if not subscriber:
        raise ValueError("Subscriber not found.")
    user_type_value = str(getattr(subscriber.user_type, "value", subscriber.user_type))
    if user_type_value in {"system_user", "reseller"}:
        raise ValueError("Only customer subscribers can be linked to a reseller.")
    if subscriber.reseller_id == r_uuid:
        raise ValueError("Subscriber is already linked to this reseller.")
    subscriber.reseller_id = r_uuid
    db.commit()
    return True


def create_and_link_reseller_user(
    db: Session,
    *,
    reseller_id: str,
    first_name: str,
    last_name: str,
    email: str,
    username: str | None = None,
    role: str | None = None,
    context: CommandContext,
    assignment_context: CommandContext | None = None,
) -> reseller_onboarding.ResellerOnboardingOutcome:
    """Translate the admin form into the canonical onboarding command."""

    return reseller_onboarding.provision_reseller_user(
        db,
        reseller_onboarding.ProvisionResellerUserCommand(
            context=context,
            reseller_id=coerce_uuid(reseller_id),
            portal_user=reseller_onboarding.ResellerPortalUserSpec(
                first_name=first_name,
                last_name=last_name,
                email=email,
                username=username,
                role_name=role,
                send_invite=True,
            ),
            assignment_context=assignment_context,
        ),
    )


def get_reseller_by_id(db: Session, reseller_id: str) -> Reseller | None:
    """Fetch a reseller by ID, returning None if not found."""
    return db.get(Reseller, coerce_uuid(reseller_id))
