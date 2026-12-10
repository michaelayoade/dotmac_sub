"""Keep the plan report on its one read owner and bounded page contract."""

import ast
from pathlib import Path


def _function(path: str, name: str) -> ast.FunctionDef:
    module = ast.parse(Path(path).read_text(encoding="utf-8"))
    return next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def test_usage_by_plan_route_only_presents_the_owned_page() -> None:
    route = _function("app/web/admin/reports.py", "reports_usage_by_plan")
    calls = [node for node in ast.walk(route) if isinstance(node, ast.Call)]
    assert any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "get_usage_by_plan_data"
        for call in calls
    )
    assert not any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr in {"execute", "scalar", "query"}
        for call in calls
    )


def test_usage_by_plan_owner_applies_limit_before_returning_rows() -> None:
    owner = _function(
        "app/services/billing/reporting.py", "get_subscription_count_by_offer"
    )
    assert isinstance(owner.returns, ast.Name)
    assert owner.returns.id == "UsageByPlanPage"
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "limit"
        for node in ast.walk(owner)
    )
