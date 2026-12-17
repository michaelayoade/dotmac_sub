"""Keep picker wiring valid while reachable HTML tables are migrated in batches."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLE = re.compile(r"<table\b[^>]*>.*?</table>", re.I | re.S)


def test_keyed_header_tables_import_the_shared_picker() -> None:
    for path in sorted((ROOT / "templates").rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        for match in TABLE.finditer(source):
            block = match.group(0)
            if "<thead" not in block and "{{ table_head(" not in block:
                continue
            opening = block.split(">", 1)[0]
            if "data-dmui-table=" not in opening:
                continue
            assert "table_column_picker" in source, path


def test_generic_table_macro_composes_picker_and_matching_table_key() -> None:
    source = (ROOT / "templates/components/ui/macros.html").read_text(encoding="utf-8")
    assert "table_column_picker(table_id)" in source
    assert 'data-dmui-table="{{ table_id }}"' in source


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
