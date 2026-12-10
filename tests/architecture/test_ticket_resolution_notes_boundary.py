"""Every closure uses the support-owned evidence guard; clients only submit intent."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_final_status_writer_requires_current_resolution_evidence():
    tree = ast.parse((ROOT / "app/services/support.py").read_text(encoding="utf-8"))
    writer = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_write_ticket_status"
    )
    guards = [
        node.lineno
        for node in ast.walk(writer)
        if isinstance(node, ast.Call)
        and ast.unparse(node.func) == "resolution_notes_service.require_current_note"
    ]
    writes = [
        node.lineno
        for node in ast.walk(writer)
        if isinstance(node, ast.Assign)
        and any(ast.unparse(target) == "ticket.status" for target in node.targets)
        and ast.unparse(node.value) == "raw"
    ]
    assert guards and writes and max(guards) < min(writes)


def test_resolution_notes_policy_is_registered_and_clients_do_not_decide_it():
    template = (ROOT / "templates/admin/support/tickets/detail.html").read_text(
        encoding="utf-8"
    )
    assert "resolution_notes_policy.max_length" in template
    assert 'minlength="{{ resolution_notes_policy.min_length }}"' in template
    assert "resolution_notes_policy.help_text" in template
    assert "Save resolution and close" in template
    assert "closure_form_contract.consequences" in template
    assert "ticket.resolution_cycle" in template
    source = (ROOT / "app/services/ticket_resolution_notes.py").read_text(
        encoding="utf-8"
    )
    assert "resolve_integer" in source
    assert "resolve_string" in source
    assert "db.commit(" not in source
    assert "len(body) < limits.min_length" in source
    for path in (
        "app/web/admin/support_resolution.py",
        "app/services/workqueue/web.py",
    ):
        assert "min_length=" in (ROOT / path).read_text(encoding="utf-8")
