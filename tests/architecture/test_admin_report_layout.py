from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.requests import Request

from app.services.list_query import ListPage
from app.services.sot_relationships import owning_service_for

ROOT = Path(__file__).resolve().parents[2]


def test_all_admin_report_pages_inherit_the_shared_shell() -> None:
    templates = ROOT / "templates"
    shared = '{% extends "layouts/report.html" %}'
    record_layout = '{% extends "admin/reports/_record_report.html" %}'
    assert shared in (templates / "admin/reports/_record_report.html").read_text(
        encoding="utf-8"
    )
    for template in (templates / "admin/reports").glob("*.html"):
        if not template.name.startswith("_"):
            assert template.read_text(encoding="utf-8").startswith(
                (shared, record_layout)
            ), template


def test_capped_record_queries_have_one_registered_replacement() -> None:
    owner = owning_service_for(
        "typed admin record report rows and matching export scope"
    )
    assert owner is not None
    assert owner.name == "ui.admin_report_records"
    old_projection = (ROOT / "app/services/web_reports_extended.py").read_text(
        encoding="utf-8"
    )
    for name in (
        "get_invoice_report_data",
        "get_new_services_data",
        "get_statements_data",
        "get_custom_pricing_data",
    ):
        assert f"def {name}(" not in old_projection


def test_independent_report_pager_preserves_the_other_sections_query() -> None:
    request = Request(
        {
            "type": "http",
            "scheme": "https",
            "server": ("test.example", 443),
            "headers": [],
            "path": "/admin/reports/inbox-performance",
            "query_string": b"team_page=2&agent_search=A%26B&agent_page=4&include_inactive=true",
        }
    )
    environment = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(),
    )
    template = environment.get_template("components/ui/report_macros.html")
    markup = template.make_module({"request": request}).report_page_navigation(
        "Teams", "Page 2 of 4", 2, True, True, parameter="team_page"
    )
    assert "team_page=3" in markup
    assert "agent_search=A%26B&amp;agent_page=4" in markup
    assert "include_inactive=true" in markup


def test_customer_partial_pager_points_back_to_report_and_keeps_filter_state() -> None:
    request = Request(
        {
            "type": "http",
            "scheme": "https",
            "server": ("test.example", 443),
            "headers": [],
            "path": "/admin/reports/customers/content",
            "query_string": b"status=active&page=2&region_page=3",
        }
    )
    page = ListPage.from_rows(range(17), page=1, per_page=15)
    last = ListPage.from_rows(range(17), page=99, per_page=15)
    assert page.rows == tuple(range(15))
    assert last.rows == (15, 16)
    assert last.meta.page == 2
    assert last.meta.start_item == 16
    environment = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(),
    )
    template = environment.get_template("components/ui/report_macros.html")
    markup = template.make_module({"request": request}).report_section_pagination(
        "Plan breakdown",
        page.meta,
        "plan_page",
        "/admin/reports/customers",
        "customer-plan-breakdown",
    )
    assert (
        'href="/admin/reports/customers?status=active&amp;page=2&amp;region_page=3&amp;plan_page=2#customer-plan-breakdown"'
        in markup
    )
