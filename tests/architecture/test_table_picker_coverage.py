"""Keep the shared picker attached to header-driven Sub data tables."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLE = re.compile(r"<table\b[^>]*>.*?</table>", re.I | re.S)


def test_header_driven_tables_use_the_shared_picker() -> None:
    missing: list[str] = []
    for path in sorted((ROOT / "templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        for ordinal, match in enumerate(TABLE.finditer(source), start=1):
            block = match.group(0)
            if "<thead" not in block and "{{ table_head(" not in block:
                continue
            if "data-dmui-table=" not in block.split(">", 1)[0]:
                missing.append(f"{path.relative_to(ROOT)}:{ordinal}")
        if "data-dmui-table=" in source and "data_grid.html" not in path.name:
            assert "table_column_picker" in source, path
    assert not missing, "Tables missing stable picker keys: " + ", ".join(missing)


def test_generic_table_call_sites_supply_stable_keys() -> None:
    missing = []
    for path in sorted((ROOT / "templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        for call in re.findall(r"{% call data_table\((.*?)\) %}", source):
            if "table_id=" not in call:
                missing.append(str(path.relative_to(ROOT)))
    assert not missing, "Generic data tables missing keys: " + ", ".join(missing)


def test_standalone_table_pages_load_shared_picker_assets() -> None:
    missing: list[str] = []
    for path in sorted((ROOT / "templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        if "<html" not in source.lower() or "data-dmui-table=" not in source:
            continue
        if (
            "dotmac_ui_table_columns_url" not in source
            or "dotmac_ui_stylesheet_url" not in source
        ):
            missing.append(str(path.relative_to(ROOT)))
    assert not missing, "Standalone table pages missing picker assets: " + ", ".join(
        missing
    )
