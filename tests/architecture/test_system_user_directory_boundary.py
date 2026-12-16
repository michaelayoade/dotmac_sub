"""System-user identities must be SQL-paged before authentication enrichment."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_legacy_full_merge_is_retired_and_shared_shell_is_used() -> None:
    source = (ROOT / "app/services/web_system_users.py").read_text(encoding="utf-8")
    assert "directory.page(db=db, query=query)" in source
    assert "combined_users" not in source and "system_users_rows" not in source
    template = (ROOT / "templates/admin/system/users/_table_content.html").read_text(
        encoding="utf-8"
    )
    assert "call list_table(" in template and "hx_swap='outerHTML'" in template
    assert "hx_push_url=true" in template and "is_bulk_actionable" in (
        ROOT / "templates/admin/system/users/_table_rows.html"
    ).read_text(encoding="utf-8")


def test_sql_identity_page_precedes_page_scoped_authentication_reads() -> None:
    source = (ROOT / "app/services/system_user_directory.py").read_text(
        encoding="utf-8"
    )
    assert "union_all(staff, reseller)" in source
    assert source.index(".limit(state.per_page)") < source.index("credentials: dict")
    assert "UserCredential.system_user_id.in_(staff_ids)" in source
    assert "UserCredential.subscriber_id.in_(reseller_ids)" in source
    assert "UserCredential.password_hash" not in source
    assert ".commit(" not in source
