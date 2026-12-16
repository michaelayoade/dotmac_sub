"""OLT row enrichment must follow the canonical live SQL page."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_olt_adapter_enriches_only_selected_page_and_six_attention_ids() -> None:
    source = (ROOT / "app/services/web_network_core_devices_inventory.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    function = next(
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name == "olts_list_page_data"
    )
    body = ast.get_source_segment(source, function)
    assert body and "olt_fleet_page.page(" in body
    assert "selected = (*result.identities, *result.attention)" in body
    assert "NetworkDevice.id.in_(monitoring_ids)" in body
    assert "OLTDevice.id.in_(olt_ids)" in body
    assert "filtered_olts.sort" not in body and "raw_olts" not in body


def test_status_projection_belongs_to_canonical_device_state_owner() -> None:
    from app.services.sot_registry.registry import service_relationship

    service = service_relationship("network.device_state")
    assert (
        "app.services.device_operational_status_sql" in service.implementation_modules
    )
    source = (ROOT / "app/services/network/olt_fleet_page.py").read_text(
        encoding="utf-8"
    )
    assert "olt_status_expressions(" in source
    assert ".limit(state.per_page)" in source and ".limit(6)" in source
    assert ".commit(" not in source
