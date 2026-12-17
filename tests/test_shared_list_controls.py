"""The Sub list shell composes the published picker and owner URL contract."""

from pathlib import Path

import dotmac_ui
from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.services.list_query import ListDefinition, ListFieldDefinition, PageMeta

ROOT = Path(__file__).resolve().parents[1]


def test_shared_list_controls_preserve_query_state_and_picker() -> None:
    env = Environment(
        loader=FileSystemLoader(
            [str(ROOT / "templates"), str(dotmac_ui.template_dir())]
        ),
        autoescape=select_autoescape(["html"]),
    )
    definition = ListDefinition(
        key="shared-table-check",
        fields=(
            ListFieldDefinition("name", "Name", searchable=True, sortable=True),
            ListFieldDefinition("created_at", "Created", sortable=True),
            ListFieldDefinition("status", "Status", filterable=True),
        ),
        default_sort="created_at",
    )
    query = definition.build_query(
        search="router one",
        filters={"status": "open"},
        sort_by="name",
        sort_dir="asc",
        page=2,
        per_page=25,
    )
    page = PageMeta.from_query(query, 53)
    rendered = env.from_string(
        """{% from 'components/ui/list_macros.html' import list_filter_form, list_table %}
        {% call list_filter_form(query, '/admin/alerts', search_placeholder='Find alerts', control_id='alerts-key') %}
          <select name='status'><option value='open' selected>Open</option></select>
        {% endcall %}
        {% call list_table('alerts-key', query, page, '/admin/alerts', entity='alerts') %}
          <thead><tr><th>Name</th><th>Status</th></tr></thead>
          <tbody><tr><td>Router</td><td>Open</td></tr></tbody>
        {% endcall %}"""
    ).render(query=query, page=page)

    assert 'data-dmui-table-picker="alerts-key"' in rendered
    assert 'data-dmui-table="alerts-key"' in rendered
    assert rendered.count('class="dmui-table-scroll"') == 1
    assert 'id="alerts-key-search"' in rendered
    assert 'id="alerts-key-per-page"' in rendered
    assert 'value="name" selected' in rendered
    assert 'name="per_page" value="25"' in rendered
    assert "Showing 26 to 50 of 53 alerts" in rendered
    assert (
        "/admin/alerts?search=router+one&amp;status=open&amp;sort=name"
        "&amp;dir=asc&amp;page=3&amp;per_page=25"
    ) in rendered


def test_shared_list_shell_omits_page_controls_for_fixed_detail_table() -> None:
    env = Environment(
        loader=FileSystemLoader(
            [str(ROOT / "templates"), str(dotmac_ui.template_dir())]
        ),
        autoescape=select_autoescape(["html"]),
    )
    rendered = env.from_string(
        """{% from 'components/ui/list_macros.html' import list_table %}
        {% call list_table('detail-key') %}
          <thead><tr><th>Label</th></tr></thead><tbody><tr><td>Value</td></tr></tbody>
        {% endcall %}"""
    ).render()

    assert 'data-dmui-table-picker="detail-key"' in rendered
    assert 'data-dmui-table="detail-key"' in rendered
    assert "Rows per page" not in rendered


def test_fixed_owner_sort_keeps_facet_in_shared_page_links() -> None:
    env = Environment(
        loader=FileSystemLoader(
            [str(ROOT / "templates"), str(dotmac_ui.template_dir())]
        ),
        autoescape=select_autoescape(["html"]),
    )
    definition = ListDefinition(
        key="fiber-facet-check",
        fields=(
            ListFieldDefinition("search", "Search", searchable=True),
            ListFieldDefinition("type", "Asset type", filterable=True),
        ),
        default_sort="",
        default_sort_dir="asc",
        default_per_page=50,
    )
    query = definition.build_query(
        search="cabinet",
        filters={"type": "fdh"},
        page=2,
        per_page=50,
    )
    page = PageMeta.from_query(query, 125)
    rendered = env.from_string(
        """{% from 'components/ui/list_macros.html' import list_filter_form, list_table %}
        {% call list_filter_form(query, '/admin/network/fiber-plant') %}
          <input type='hidden' name='type' value='fdh'>
        {% endcall %}
        {% call list_table('fiber-key', query, page, '/admin/network/fiber-plant') %}
          <thead><tr><th>Name</th></tr></thead><tbody><tr><td>A</td></tr></tbody>
        {% endcall %}"""
    ).render(query=query, page=page)

    assert 'name="sort"' not in rendered
    assert 'name="dir"' not in rendered
    assert 'data-dmui-table="fiber-key"' in rendered
    assert (
        "/admin/network/fiber-plant?search=cabinet&amp;type=fdh&amp;page=3&amp;per_page=50"
        in rendered
    )
