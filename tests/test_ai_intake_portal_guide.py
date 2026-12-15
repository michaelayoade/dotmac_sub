"""The AI intake portal guide only names pages that exist and suit the reader.

The assistant points customers and resellers to their own portal instead of
stating balances or invoices, so every guide path must be a served route and a
customer must never be sent to a reseller page (or the other way round).
"""

from __future__ import annotations

from fastapi.routing import APIRoute

from app.services import ai_intake_portal_guide as guide
from app.services.ai_intake_portal_guide import PortalAudience


def _registered_paths() -> set[str]:
    from app.main import _DEFERRED_API_ROUTER_SPECS, _load_router_object, app

    paths: set[str] = set()

    def _collect(routes, prefix: str = "") -> None:
        for route in routes:
            if isinstance(route, APIRoute):
                if "GET" in (route.methods or set()):
                    paths.add(prefix + route.path)
            elif hasattr(route, "routes"):
                _collect(route.routes, prefix + getattr(route, "path", ""))

    _collect(app.routes)
    for module_name, attr_name, mount_kind, _mode in _DEFERRED_API_ROUTER_SPECS:
        router = _load_router_object(module_name, attr_name)
        prefix = "/api/v1" if mount_kind == "api" else ""
        if mount_kind == "admin":
            prefix = "/admin"
        _collect(router.routes, prefix)
    return paths


def test_every_guide_path_is_a_served_page():
    missing = sorted(guide.all_paths() - _registered_paths())

    assert not missing, f"portal guide names pages that are not served: {missing}"


def test_guide_never_mixes_customer_and_reseller_pages():
    for entry in guide.PORTAL_GUIDE:
        expected = (
            "/reseller/" if entry.audience is PortalAudience.reseller else "/portal/"
        )
        assert entry.path.startswith(expected), entry
        assert entry.steps, entry
        assert all(step.strip() for step in entry.steps), entry


def test_guide_entries_are_bounded_and_audience_specific():
    for audience, prefix in (
        (PortalAudience.customer, "/portal/"),
        (PortalAudience.reseller, "/reseller/"),
    ):
        for intent, category in (
            ("billing_issue", "invoice_request"),
            ("subscription_renewal", "renewal_request"),
            ("account_access", "login_problem"),
            ("billing_issue", "unknown"),
        ):
            entries = guide.guide_entries(audience, intent=intent, category=category)
            assert 0 < len(entries) <= guide.MAX_GUIDE_ENTRIES
            assert all(entry.path.startswith(prefix) for entry in entries)


def test_guide_text_never_states_an_amount():
    for entry in guide.PORTAL_GUIDE:
        text = " ".join((entry.title, *entry.steps)).lower()
        assert "₦" not in text and "naira" not in text, entry


def test_absolute_link_uses_the_deployed_origin_only_when_known():
    assert (
        guide.absolute_link("https://portal.example.test/", "/portal/billing")
        == "https://portal.example.test/portal/billing"
    )
    assert guide.absolute_link("", "/portal/billing") == "/portal/billing"
