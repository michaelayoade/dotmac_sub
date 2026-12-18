"""The financial tab remains a typed read projection of the backoffice owner."""

import ast
from pathlib import Path

from app.services.sot_registry.registry import all_services


def test_financial_view_owner_is_contracted_and_read_only() -> None:
    service = next(s for s in all_services() if s.name == "ui.ncc_financial_report")
    assert service.contract is not None
    assert service.contract.transaction.mode.value == "read_only"
    assert service.depends_on == ("integration.backoffice_adapter",)


def test_financial_query_and_adapter_do_not_write_or_construct_provider_clients() -> (
    None
):
    tree = ast.parse(
        Path("app/services/ncc_financial_report.py").read_text(encoding="utf-8")
    )
    calls = [node.func for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert not any(
        isinstance(call, ast.Attribute)
        and call.attr
        in {
            "commit",
            "flush",
            "add",
            "execute",
            "get_ncc_financials",
            "build_regulatory_pack",
        }
        for call in calls
    )
    assert any(
        isinstance(call, ast.Attribute) and call.attr == "read_ncc_financials"
        for call in calls
    )


def test_financial_template_has_no_raw_payload_or_recalculated_totals() -> None:
    text = Path("templates/admin/reports/ncc_financials.html").read_text(
        encoding="utf-8"
    )
    assert "|safe" not in text
    assert "|sum" not in text
    assert "report.source" in text
    assert 'can(request, "reports:ncc:export")' in text


def test_route_has_financial_branch_before_full_pack_read() -> None:
    tree = ast.parse(Path("app/web/admin/reports.py").read_text(encoding="utf-8"))
    route = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "reports_ncc_pack_page"
    )
    branch = next(node for node in route.body if isinstance(node, ast.If))
    calls = [node.func for node in ast.walk(branch) if isinstance(node, ast.Call)]
    assert any(
        isinstance(call, ast.Attribute) and call.attr == "query_report"
        for call in calls
    )
    assert not any(
        isinstance(call, ast.Attribute) and call.attr == "build_regulatory_pack"
        for call in calls
    )
    assert any(isinstance(node, ast.Return) for node in ast.walk(branch))
