"""Approved portal navigation guide for AI intake replies.

The assistant answers "where do I find…" questions and billing questions by
pointing people to the right page of their own portal; it never states a
balance, invoice or amount itself.  This module is the only source of the
pages, menu names and steps it may mention, so it cannot invent a menu that
does not exist.  ``tests/test_ai_intake_portal_guide.py`` fails if any path
here stops being a served route.

Copy in this module is reviewed by the support manager.  Links are made
absolute with the deployed portal origin at runtime; no host is stored here.

A policy version may reword an entry's title and steps, switch an entry off,
or switch portal guidance off (``PortalGuideSettings``).  Paths are never
configurable: they stay here, where the route test checks them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum

DEFAULT_PORTAL_GUIDE_INTRO = "You can do this yourself in your portal."
PORTAL_GUIDE_INTRO_MAX_CHARS = 200
PORTAL_GUIDE_TITLE_MAX_CHARS = 120
PORTAL_GUIDE_STEP_MAX_CHARS = 240
PORTAL_GUIDE_MAX_STEPS = 6


class PortalAudience(StrEnum):
    customer = "customer"
    reseller = "reseller"


class PortalGuideTopic(StrEnum):
    login = "login"
    password_reset = "password_reset"
    billing_overview = "billing_overview"
    invoices = "invoices"
    pay_bill = "pay_bill"
    top_up = "top_up"
    statement = "statement"
    services = "services"
    usage = "usage"
    connection_status = "connection_status"
    speed_test = "speed_test"
    support_ticket = "support_ticket"
    profile = "profile"
    reseller_dashboard = "reseller_dashboard"
    reseller_accounts = "reseller_accounts"
    reseller_billing = "reseller_billing"
    reseller_service_requests = "reseller_service_requests"
    reseller_work_orders = "reseller_work_orders"
    reseller_revenue_report = "reseller_revenue_report"


@dataclass(frozen=True, slots=True)
class PortalGuideEntry:
    topic: PortalGuideTopic
    audience: PortalAudience
    title: str
    path: str
    steps: tuple[str, ...]


PORTAL_GUIDE: tuple[PortalGuideEntry, ...] = (
    # Customer portal ------------------------------------------------------
    PortalGuideEntry(
        PortalGuideTopic.login,
        PortalAudience.customer,
        "Log in to the customer portal",
        "/portal/auth/login",
        (
            "Open the customer portal login page.",
            "Enter your customer number, PPPoE username or email, then your password.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.password_reset,
        PortalAudience.customer,
        "Reset your portal password",
        "/portal/auth/forgot-password",
        (
            "Open the forgot-password page.",
            "Enter your account email and follow the link we send you.",
            "Never share your password with anyone, including our staff.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.billing_overview,
        PortalAudience.customer,
        "See your balance and billing",
        "/portal/billing",
        (
            "Log in to the portal.",
            "Open Billing from the main menu to see your balance and recent activity.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.invoices,
        PortalAudience.customer,
        "View or download invoices",
        "/portal/billing/invoices",
        (
            "Log in and open Billing.",
            "Open your invoices list and select an invoice to view or download it.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.pay_bill,
        PortalAudience.customer,
        "Pay your bill",
        "/portal/billing/pay",
        (
            "Log in and open Billing.",
            "Choose to pay, then follow the payment steps.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.top_up,
        PortalAudience.customer,
        "Add account credit",
        "/portal/billing/topup",
        (
            "Log in and open Billing.",
            "Choose Deposit Account Credit and follow the steps.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.statement,
        PortalAudience.customer,
        "Get your account statement",
        "/portal/billing/statement",
        (
            "Log in and open Billing.",
            "Open your statement to view or download it.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.services,
        PortalAudience.customer,
        "See your plan and services",
        "/portal/services",
        (
            "Log in to the portal.",
            "Open Services to see your plan and request a plan change.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.usage,
        PortalAudience.customer,
        "Check your data usage",
        "/portal/usage",
        ("Log in to the portal.", "Open Usage to see your data usage."),
    ),
    PortalGuideEntry(
        PortalGuideTopic.connection_status,
        PortalAudience.customer,
        "Check your connection status",
        "/portal/connection",
        (
            "Log in to the portal.",
            "Open Connection to see the current status of your service.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.speed_test,
        PortalAudience.customer,
        "Run a speed test",
        "/portal/speedtest",
        ("Log in to the portal.", "Open Speed Test and start the test."),
    ),
    PortalGuideEntry(
        PortalGuideTopic.support_ticket,
        PortalAudience.customer,
        "Open or follow a support ticket",
        "/portal/support",
        (
            "Log in to the portal.",
            "Open Support to follow your tickets or create a new one.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.profile,
        PortalAudience.customer,
        "Update your profile",
        "/portal/profile",
        (
            "Log in to the portal.",
            "Open your profile from the account menu to update your details.",
        ),
    ),
    # Reseller portal ------------------------------------------------------
    PortalGuideEntry(
        PortalGuideTopic.login,
        PortalAudience.reseller,
        "Log in to the reseller portal",
        "/reseller/auth/login",
        ("Open the reseller portal login page and sign in.",),
    ),
    PortalGuideEntry(
        PortalGuideTopic.password_reset,
        PortalAudience.reseller,
        "Reset your reseller portal password",
        "/reseller/auth/forgot-password",
        (
            "Open the reseller forgot-password page.",
            "Enter your account email and follow the link we send you.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_dashboard,
        PortalAudience.reseller,
        "Reseller dashboard",
        "/reseller/dashboard",
        ("Log in to the reseller portal to see your dashboard.",),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_accounts,
        PortalAudience.reseller,
        "Your customer accounts",
        "/reseller/accounts",
        (
            "Log in to the reseller portal.",
            "Open Accounts and select a customer to see their invoices and tickets.",
        ),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_billing,
        PortalAudience.reseller,
        "Reseller billing",
        "/reseller/billing",
        ("Log in to the reseller portal.", "Open Billing."),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_service_requests,
        PortalAudience.reseller,
        "Service requests",
        "/reseller/service-requests",
        ("Log in to the reseller portal.", "Open Service Requests."),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_work_orders,
        PortalAudience.reseller,
        "Work orders",
        "/reseller/work-orders",
        ("Log in to the reseller portal.", "Open Work Orders."),
    ),
    PortalGuideEntry(
        PortalGuideTopic.reseller_revenue_report,
        PortalAudience.reseller,
        "Revenue report",
        "/reseller/reports/revenue",
        ("Log in to the reseller portal.", "Open the revenue report."),
    ),
)

# Which guide topics answer which classified need.  Keys are classifier
# categories first, then intents; unknown needs get the general entry points.
_CUSTOMER_TOPICS_BY_NEED: dict[str, tuple[PortalGuideTopic, ...]] = {
    "invoice_request": (PortalGuideTopic.invoices, PortalGuideTopic.statement),
    "payment_not_reflected": (
        PortalGuideTopic.billing_overview,
        PortalGuideTopic.statement,
    ),
    "payment_confirmation": (
        PortalGuideTopic.billing_overview,
        PortalGuideTopic.statement,
    ),
    "subscription_expired": (PortalGuideTopic.pay_bill, PortalGuideTopic.top_up),
    "renewal_request": (PortalGuideTopic.pay_bill, PortalGuideTopic.top_up),
    "plan_change_request": (PortalGuideTopic.services,),
    "login_problem": (PortalGuideTopic.login, PortalGuideTopic.password_reset),
    "account_information": (PortalGuideTopic.profile, PortalGuideTopic.services),
    "other_billing_issue": (
        PortalGuideTopic.billing_overview,
        PortalGuideTopic.invoices,
    ),
    "billing_issue": (PortalGuideTopic.billing_overview, PortalGuideTopic.invoices),
    "subscription_renewal": (PortalGuideTopic.pay_bill, PortalGuideTopic.top_up),
    "plan_change": (PortalGuideTopic.services,),
    "account_access": (PortalGuideTopic.login, PortalGuideTopic.password_reset),
    "slow_internet": (PortalGuideTopic.speed_test, PortalGuideTopic.usage),
    "no_internet": (PortalGuideTopic.connection_status,),
    "technical_support": (PortalGuideTopic.connection_status,),
}
_CUSTOMER_DEFAULT_TOPICS = (
    PortalGuideTopic.login,
    PortalGuideTopic.billing_overview,
    PortalGuideTopic.support_ticket,
)
_RESELLER_DEFAULT_TOPICS = (
    PortalGuideTopic.login,
    PortalGuideTopic.reseller_accounts,
    PortalGuideTopic.reseller_billing,
    PortalGuideTopic.reseller_service_requests,
)
_RESELLER_TOPICS_BY_NEED: dict[str, tuple[PortalGuideTopic, ...]] = {
    "login_problem": (PortalGuideTopic.login, PortalGuideTopic.password_reset),
    "account_access": (PortalGuideTopic.login, PortalGuideTopic.password_reset),
    "billing_issue": (PortalGuideTopic.reseller_billing,),
    "invoice_request": (PortalGuideTopic.reseller_accounts,),
}

MAX_GUIDE_ENTRIES = 3


@dataclass(frozen=True, slots=True)
class PortalGuideEntryOverride:
    """Operator wording for one entry; empty values keep the reviewed copy."""

    title: str = ""
    steps: tuple[str, ...] = ()
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class PortalGuideSettings:
    enabled: bool = True
    intro: str = DEFAULT_PORTAL_GUIDE_INTRO
    entries: Mapping[str, PortalGuideEntryOverride] = field(default_factory=dict)


def entry_key(entry: PortalGuideEntry) -> str:
    """Stable policy key for an entry: ``audience:topic``."""

    return f"{entry.audience.value}:{entry.topic.value}"


def entry_keys() -> tuple[str, ...]:
    return tuple(entry_key(entry) for entry in PORTAL_GUIDE)


def _clean(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def portal_guide_settings(raw: Mapping[str, object] | None) -> PortalGuideSettings:
    """Read a policy's ``portal_guide`` mapping; unknown entries are dropped."""

    source = dict(raw or {})
    known = set(entry_keys())
    entries: dict[str, PortalGuideEntryOverride] = {}
    raw_entries = source.get("entries")
    if isinstance(raw_entries, Mapping):
        for key, value in raw_entries.items():
            if str(key) not in known or not isinstance(value, Mapping):
                continue
            raw_steps = value.get("steps")
            steps = tuple(
                step
                for step in (
                    _clean(item, PORTAL_GUIDE_STEP_MAX_CHARS)
                    for item in (raw_steps if isinstance(raw_steps, list) else [])
                )
                if step
            )[:PORTAL_GUIDE_MAX_STEPS]
            entries[str(key)] = PortalGuideEntryOverride(
                title=_clean(value.get("title"), PORTAL_GUIDE_TITLE_MAX_CHARS),
                steps=steps,
                enabled=value.get("enabled") is not False,
            )
    return PortalGuideSettings(
        enabled=source.get("enabled") is not False,
        intro=_clean(source.get("intro"), PORTAL_GUIDE_INTRO_MAX_CHARS)
        or DEFAULT_PORTAL_GUIDE_INTRO,
        entries=entries,
    )


def _apply_override(
    entry: PortalGuideEntry, settings: PortalGuideSettings
) -> PortalGuideEntry | None:
    override = settings.entries.get(entry_key(entry))
    if override is None:
        return entry
    if not override.enabled:
        return None
    return replace(
        entry,
        title=override.title or entry.title,
        steps=override.steps or entry.steps,
    )


def guide_entries(
    audience: PortalAudience,
    *,
    intent: str | None,
    category: str | None,
    settings: PortalGuideSettings | None = None,
) -> tuple[PortalGuideEntry, ...]:
    """Return the few guide entries that answer one classified need."""

    active = settings or PortalGuideSettings()
    if not active.enabled:
        return ()

    by_need = (
        _RESELLER_TOPICS_BY_NEED
        if audience is PortalAudience.reseller
        else _CUSTOMER_TOPICS_BY_NEED
    )
    topics = (
        by_need.get(str(category or ""))
        or by_need.get(str(intent or ""))
        or (
            _RESELLER_DEFAULT_TOPICS
            if audience is PortalAudience.reseller
            else _CUSTOMER_DEFAULT_TOPICS
        )
    )
    entries = [
        applied
        for topic in topics
        for entry in PORTAL_GUIDE
        if entry.topic is topic and entry.audience is audience
        if (applied := _apply_override(entry, active)) is not None
    ]
    return tuple(entries[:MAX_GUIDE_ENTRIES])


def absolute_link(origin: str, path: str) -> str:
    """Join the deployed portal origin and a guide path; relative if unknown."""

    base = str(origin or "").strip().rstrip("/")
    return f"{base}{path}" if base else path


def all_paths() -> frozenset[str]:
    return frozenset(entry.path for entry in PORTAL_GUIDE)
