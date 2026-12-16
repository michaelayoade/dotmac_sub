"""PON list must page native scalar identities before web enrichment."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_pon_adapter_has_no_full_fleet_collection_path() -> None:
    source = (ROOT / "app/services/web_network_pon_interfaces.py").read_text(
        encoding="utf-8"
    )
    assert "snapshot_page(" in source and "query=PonSnapshotQuery(" in source
    assert "_load_monitoring_interfaces" not in source
    assert "_resolve_monitoring_devices" not in source
    assert "table_rows" not in source


def test_pon_projection_counts_in_sql_and_limits_the_result() -> None:
    source = (ROOT / "app/services/network/pon_snapshot.py").read_text(encoding="utf-8")
    assert "union_all(modeled, discovered)" in source
    assert "PageMeta.from_query" in source and ".limit(state.per_page)" in source
    assert "func.count().filter" in source
    assert "SnapshotKey(PonPort.name)" in source
    assert ".commit(" not in source and ".rollback(" not in source
