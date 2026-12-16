"""Keep customer ledger paging inside its native financial owner."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_customer_tab_uses_bounded_typed_owner_and_shared_table_shell() -> None:
    source = (ROOT / "app/services/web_billing_ledger.py").read_text(encoding="utf-8")
    function = next(
        node
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
        and node.name == "build_customer_ledger_view"
    )
    body = ast.get_source_segment(source, function)
    assert (
        body
        and "financial_page.page(" in body
        and "CustomerFinancialPageQuery(" in body
    )
    assert "list_customer_financial_events(" not in body
    template = (ROOT / "templates/admin/customers/_billing_ledger.html").read_text(
        encoding="utf-8"
    )
    assert (
        "call list_table(" in template
        and "hx_target='#customer-billing-ledger'" in template
    )


def test_page_shares_canonical_cohorts_and_opening_correction_without_full_hydration() -> (
    None
):
    source = (ROOT / "app/services/customer_financial_event_page.py").read_text(
        encoding="utf-8"
    )
    assert "ledger._native_financial_queries(" in source
    assert "ledger._prepaid_consumption_amount_expr(" in source
    assert "rows=(None, 0)" in source
    assert ".limit(state.per_page).offset(state.offset)" in source.replace(
        "\n", ""
    ).replace("    ", "")
    assert "list_customer_financial_events(" not in source
    assert "Splynx" not in source and "raw: Any" not in source
