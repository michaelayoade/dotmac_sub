"""Values placed in inline handlers, Alpine state and map popups stay data."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

from jinja2 import Environment

ROOT = Path(__file__).resolve().parents[2]
TEMPLATES = ROOT / "templates"
TEXT = 'O\'Neil "A&B" <b>\\ Ltd'


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_device_type_state_is_one_encoded_string() -> None:
    source = _source("templates/admin/network/devices/index.html")
    [state] = re.findall(r'x-data="(\{ activeType: .*?\}\} \})"', source)

    def render(value: str | None) -> str:
        template = Environment(autoescape=True).from_string(state)
        return template.render(type=value)

    rendered = render(TEXT)
    assert '"' not in rendered
    script = html.unescape(rendered)
    value = script.removeprefix("{ activeType: ").removesuffix(" }")
    assert json.loads(value) == TEXT
    assert html.unescape(render(None)) == '{ activeType: "all" }'


def test_page_size_handlers_read_the_url_from_data_attributes() -> None:
    handlers = []
    for path in sorted(TEMPLATES.rglob("*.html")):
        source = path.read_text(encoding="utf-8")
        for handler in re.findall(r'onchange="(window\.location[^"]*)"', source):
            if "this.value" in handler:
                handlers.append((path, handler, source))
    assert handlers
    for path, handler, source in handlers:
        assert "{{" not in handler, path
        if "dataset.urlBefore" in handler:
            assert 'data-url-before="' in source and 'data-url-after="' in source


def test_map_popups_escape_stored_names() -> None:
    source = _source("templates/admin/gis/index.html")
    assert "function escapeHtml(value)" in source
    for value in ("m.name", "m.type", "props.name", "props.location_type"):
        for line in source.splitlines():
            if value in line and ("<" in line or "lines.push" in line):
                assert f"escapeHtml({value}" in line, line.strip()
    assert "addOverlay(overlay, layerMeta.name)" not in source
    assert "overlayMaps[layerMeta.name]" not in source


def test_route_search_popup_uses_text_content() -> None:
    source = _source("static/js/vendor-route-authoring.js")
    assert "bindPopup(label)" not in source
    assert "labelNode.textContent = label;" in source
