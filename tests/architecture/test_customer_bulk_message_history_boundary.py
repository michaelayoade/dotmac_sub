"""Bulk history is read-only and delegates interpretation to its existing owner."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_history_routes_only_delegate_to_typed_owner() -> None:
    source = (ROOT / "app/web/admin/notifications.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in {
            "notification_bulk_history",
            "notification_bulk_history_detail",
        }:
            body = ast.get_source_segment(source, node)
            assert body is not None
            decorators = " ".join(ast.unparse(item) for item in node.decorator_list)
            assert "communications:customer:send" in decorators
            assert "notification:read" in decorators
            assert "_require_bulk_history_staff(request)" in body
            assert "customer_bulk_messages." in body
            if node.name == "notification_bulk_history_detail":
                assert "customer_bulk_messages.BulkHistoryDetailQuery(" in body
                assert "customer_bulk_messages.build_recipient_query(" in body
                assert "detail.recipients" not in body
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
                    assert call.func.attr not in {
                        "execute",
                        "scalar",
                        "scalars",
                        "commit",
                        "flush",
                        "rollback",
                    }


def test_history_owner_never_writes_or_dispatches() -> None:
    source = (ROOT / "app/services/customer_bulk_messages.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in {
            "history",
            "history_detail",
            "_history_details",
        }:
            for call in ast.walk(node):
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
                    assert call.func.attr not in {
                        "add",
                        "delete",
                        "commit",
                        "flush",
                        "rollback",
                        "delay",
                        "apply_async",
                    }


def test_navigation_uses_breadcrumb_links_and_bulk_history_button() -> None:
    root = ROOT / "templates/admin/notifications"
    queue = (root / "queue.html").read_text(encoding="utf-8")
    history = (root / "history.html").read_text(encoding="utf-8")
    assert "_breadcrumbs.html" in queue and "_breadcrumbs.html" in history
    assert 'action_button("Templates"' not in queue
    assert 'href="/admin/notifications/templates"' not in history
    assert 'href="/admin/notifications/queue"' not in history
    assert 'href="/admin/notifications/bulk-message-history"' in history
    assert "Bulk history" in history
    assert '{% if can(request, "communications:customer:send") %}' in history


def test_bulk_history_requires_staff_principal_without_subscriber_fallback() -> None:
    source = (ROOT / "app/web/admin/notifications.py").read_text(encoding="utf-8")
    module = ast.parse(source)
    helper = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef)
        and node.name == "_require_bulk_history_staff"
    )
    body = ast.get_source_segment(source, helper)
    assert body is not None
    assert 'auth.get("principal_id")' in body
    assert 'auth.get("principal_type") != "system_user"' in body
    assert "subscriber_id" not in body
    assert "status_code=401" in body


def test_history_has_no_python_receipt_scan_or_orm_recipient_hydration() -> None:
    source = (ROOT / "app/services/customer_bulk_messages.py").read_text(
        encoding="utf-8"
    )
    module = ast.parse(source)
    for node in module.body:
        if isinstance(node, ast.FunctionDef) and node.name in {
            "history",
            "history_detail",
        }:
            assert not any(isinstance(child, ast.While) for child in ast.walk(node))
            body = ast.get_source_segment(source, node)
            assert body is not None and ".scalars(" not in body
    assert "_history_details" not in source
    assert "LIMIT :limit OFFSET :offset" in source
    assert "row_number() OVER" in source


def test_accepted_history_count_only_uses_submitted_outcomes() -> None:
    source = (ROOT / "app/services/customer_bulk_messages.py").read_text(
        encoding="utf-8"
    )
    assert "outcome='awaiting_confirmation') AS accepted" in source
    assert "p.accepted" in source
    assert "accepted=None if incomplete" in source


def test_admin_history_keeps_staff_sender_and_global_receipt_scope() -> None:
    source = (ROOT / "app/services/customer_bulk_messages.py").read_text(
        encoding="utf-8"
    )
    assert "WHERE j.job_type = :job_type" in source
    assert "j.owner_actor_id = :actor_id" not in source
    assert "LEFT JOIN system_users u" in source
    assert "j.owner_actor_id AS sender_ref" in source
    assert "sender_name=canonical_sender_name" in source


def test_bulk_history_revision_loads_without_sys_modules_registration() -> None:
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "bulk_history_revision_probe",
        ROOT / "alembic/versions/715_bulk_history_query_indexes.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.revision == "715_bulk_history_query_indexes"
    assert len(module.INDEXES) == 2
