"""Render the admin-only invoice selector without changing the usage form."""

import unittest
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT = Path(__file__).resolve().parents[1]
CUSTOMER_ID = "11111111-2222-4333-8444-555555555555"


@dataclass(frozen=True)
class UsageTemplateInput:
    usage_source: str = "recorded"
    usage_records: tuple[()] = ()
    period: str = "custom"
    page: int = 1
    per_page: int = 25
    total_pages: int = 1
    usage_summary: None = None
    filtered_totals: None = None
    fup_status: None = None
    chart_records: tuple[()] = ()
    has_subscription: bool = False
    start_date: str = "2026-09-01"
    end_date: str = "2026-09-30"


class Elements(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.form_depth = 0
        self.forms: list[dict[str, str | None]] = []
        self.fields: list[dict[str, str | None]] = []
        self.selects: list[tuple[int, dict[str, str | None]]] = []
        self.card_bodies: list[str] = []
        self.pairs: list[dict[str, str | None]] = []

    def handle_starttag(
        self, tag: str, attributes: list[tuple[str, str | None]]
    ) -> None:
        attrs = dict(attributes)
        if tag == "form":
            self.form_depth += 1
            self.forms.append(attrs)
        if tag == "input":
            self.fields.append(attrs)
        if tag == "select":
            self.selects.append((self.form_depth, attrs))
        if attrs.get("data-availability-content"):
            self.card_bodies.append(attrs["data-availability-content"] or "")
        if attrs.get("data-availability-customer"):
            self.pairs.append(attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.form_depth -= 1


class CustomerAvailabilityPeriodTemplateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.env = Environment(
            loader=FileSystemLoader(ROOT / "templates"),
            autoescape=select_autoescape(),
        )
        self.env.filters["portal_datetime"] = str

    def admin_html(self) -> str:
        return self.env.get_template("admin/customers/_stats_panel.html").render(
            customer_id=CUSTOMER_ID,
            usage_portal=asdict(UsageTemplateInput()),
            availability_stats=None,
            availability_message="Availability evidence could not be loaded.",
            usage_subscription_id=None,
            bandwidth_chart_initial_stats=None,
            usage_view="table",
        )

    def test_selector_is_outside_the_existing_usage_date_form(self) -> None:
        elements = Elements()
        elements.feed(self.admin_html())
        self.assertEqual(len(elements.forms), 1)
        self.assertEqual(
            elements.forms[0]["action"],
            f"/admin/customers/person/{CUSTOMER_ID}#stats",
        )
        values = {field["name"]: field.get("value") for field in elements.fields}
        self.assertEqual(values["usage_start_date"], "2026-09-01")
        self.assertEqual(values["usage_end_date"], "2026-09-30")
        self.assertEqual(values["usage_period"], "custom")
        self.assertNotIn("availability_period", values)
        self.assertEqual(len(elements.selects), 1)
        depth, selector = elements.selects[0]
        self.assertEqual(depth, 0)
        self.assertEqual(selector["aria-label"], "Availability service period")

    def test_response_exposes_only_two_replaceable_card_bodies(self) -> None:
        elements = Elements()
        elements.feed(self.admin_html())
        self.assertEqual(elements.card_bodies, ["uptime", "downtime"])
        self.assertEqual(len(elements.pairs), 1)
        self.assertEqual(
            elements.pairs[0]["data-availability-customer"], CUSTOMER_ID
        )
        self.assertEqual(
            elements.pairs[0]["data-availability-subscriptions"], "[]"
        )

    def test_unavailable_values_remain_explicit_and_day_precision_is_disclosed(self) -> None:
        html = self.admin_html()
        self.assertIn("Availability evidence could not be loaded.", html)
        self.assertIn("Figures use whole UTC reporting days.", html)
        self.assertIn("Previous figures remain shown.", html)
        self.assertIn('role="status"', html)
        self.assertIn('role="alert"', html)
        self.assertIn("Apply date range", html)
        self.assertIn(
            "usage_start_date=2026-09-01&amp;usage_end_date=2026-09-30", html
        )

    def test_customer_portal_keeps_its_existing_filter(self) -> None:
        context = asdict(UsageTemplateInput())
        context["usage_summary"] = {}
        html = self.env.get_template("customer/usage/_content.html").render(
            **context, usage_filter_enabled=True, availability_stats=None
        )
        self.assertNotIn("CustomerAvailabilityPeriods", html)
        self.assertNotIn("Availability service period", html)
        self.assertIn("Apply date range", html)
        self.assertIn("Last Period", html)


if __name__ == "__main__":
    unittest.main()
