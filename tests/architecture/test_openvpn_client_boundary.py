"""Prevent a parallel OpenVPN JSON writer or unbounded dashboard reader returning."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_runtime_adapter_never_reads_or_writes_legacy_client_collection() -> None:
    source = (ROOT / "app/services/web_vpn_management.py").read_text(encoding="utf-8")
    assert "list_openvpn_clients" not in source
    assert '"openvpn_clients"' in source  # Render key remains compatible.
    assert "OPENVPN_CLIENTS_KEY" not in source
    assert "openvpn_owner.page(" in source and "openvpn_owner.create(" in source


def test_owner_has_one_typed_admission_transaction_and_no_helper_completion() -> None:
    source = (ROOT / "app/services/openvpn_clients.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    assert source.count("return execute_owner_command(") == 1
    assert (
        "command: CreateOpenVPNClient" in source
        and "query: OpenVPNClientsQuery" in source
    )
    assert "audit_adapter.stage(" in source and "stage_owner_output(" in source
    for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
        if isinstance(call.func, ast.Attribute):
            assert call.func.attr not in {"commit", "rollback", "begin", "begin_nested"}


def test_backfill_retains_evidence_verifies_counts_and_freezes_old_writer() -> None:
    source = (ROOT / "alembic/versions/721_openvpn_client_store.py").read_text(
        encoding="utf-8"
    )
    assert "legacy_payload" in source and "WITH ORDINALITY" in source
    assert "OpenVPN backfill count mismatch" in source
    assert "BEFORE INSERT OR UPDATE OR DELETE ON domain_settings" in source
    assert "backfill_fingerprint" in source
    assert "DELETE FROM domain_settings" not in source


def test_openvpn_model_and_raw_mutations_remain_inside_the_owner() -> None:
    allowed = {
        "app/services/openvpn_clients.py",
        "app/models/openvpn.py",
        "app/models/__init__.py",
    }
    failures: list[str] = []
    for directory in (ROOT / "app", ROOT / "scripts"):
        for path in directory.rglob("*.py"):
            relative = path.relative_to(ROOT).as_posix()
            if relative in allowed:
                continue
            source = path.read_text(encoding="utf-8")
            if "from app.models.openvpn import" in source or any(
                verb + " OPENVPN_CLIENTS" in " ".join(source.upper().split())
                for verb in ("INSERT INTO", "UPDATE", "DELETE FROM")
            ):
                failures.append(relative)
    assert not failures, f"Parallel OpenVPN model/mutation boundary: {failures}"
