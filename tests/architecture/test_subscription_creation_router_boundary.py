"""External subscription create adapters must request the owner's NAS gate."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _requires_router(path: str, function_name: str) -> bool:
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == function_name
    )
    return any(
        keyword.arg == "nas_requirement"
        and ast.unparse(keyword.value) == "SubscriptionNasRequirement.required"
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "create"
        for keyword in node.keywords
    )


def test_external_subscription_create_adapters_request_router_gate() -> None:
    assert _requires_router("app/api/catalog.py", "create_subscription")
    assert _requires_router(
        "app/services/web_catalog_subscriptions.py", "create_subscription"
    )
