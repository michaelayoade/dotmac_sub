"""Browser behavior using the real NCC table template and application CSS."""

from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader, StrictUndefined
from playwright.sync_api import Browser, Page, Route, expect

from app.services.list_query import PageMeta
from app.services.ncc_complaints_report import (
    NCC_COMPLAINTS_LIST_DEFINITION,
    NccComplaintRecord,
    NccComplaintsTablePage,
    project_complaints_table_page,
)

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def complaints_page(anon_page: Page) -> Page:
    return _load_complaints_page(anon_page)


def _load_complaints_page(page: Page) -> Page:
    query = NCC_COMPLAINTS_LIST_DEFINITION.build_query(search=None, filters={})
    table_page = NccComplaintsTablePage(
        list_query=query,
        page_meta=PageMeta.from_query(query, 1),
        records=(
            NccComplaintRecord.from_mapping(
                {
                    "Ticket ID": "NCC-1",
                    "Subject": "Slow service",
                    "First Name": "Example",
                    "Last Name": "Customer",
                }
            ),
        ),
    )
    environment = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=True,
        undefined=StrictUndefined,
    )
    table = environment.get_template("admin/reports/_ncc_complaints_table.html")
    content = table.render(
        table_view=project_complaints_table_page(table_page=table_page),
        list_query=query,
        page_meta=table_page.page_meta,
        current_user=None,
        list_pagination=environment.get_template(
            "components/ui/list_macros.html"
        ).module.list_pagination,
    )
    html = (
        '<!doctype html><html><head><link rel="stylesheet" href="/main.css">'
        '</head><body><button id="outside" type="button" '
        "onclick=\"this.dataset.clicked = 'true'\">Outside control</button>"
        f'{content}<script src="/ncc-complaints-table.js"></script></body></html>'
    )

    def serve(route: Route) -> None:
        if route.request.url.endswith(".js"):
            route.fulfill(
                content_type="application/javascript",
                body=(ROOT / "static/js/ncc-complaints-table.js").read_text(),
            )
        elif route.request.url.endswith(".css"):
            route.fulfill(
                content_type="text/css",
                body=(ROOT / "static/css/main.css").read_text(),
            )
        else:
            route.fulfill(content_type="text/html", body=html)

    page.route("https://ncc-complaints.test/**", serve)
    page.goto("https://ncc-complaints.test/")
    return page


def test_ncc_column_choice_persists_and_details_open(complaints_page: Page) -> None:
    page = complaints_page
    chooser = page.locator("summary", has_text="Choose columns")
    email = page.locator('th[data-ncc-column="Email"]')
    expect(email).to_be_hidden()

    chooser.click()
    page.get_by_role("button", name="Show all").click()
    expect(email).to_be_visible()
    expect(page.locator("[data-ncc-column-menu]")).to_have_attribute("open", "")
    page.reload()
    expect(email).to_be_visible()

    chooser.click()
    page.get_by_role("button", name="Reset to default").click()
    expect(email).to_be_hidden()
    page.get_by_role("checkbox", name="Email", exact=True).check()
    expect(email).to_be_visible()
    page.reload()
    expect(email).to_be_visible()
    chooser.click()
    page.get_by_role("checkbox", name="Email", exact=True).uncheck()
    expect(email).to_be_hidden()
    page.get_by_role("button", name="View all details").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.get_by_role("button", name="Close", exact=True).click()
    expect(page.get_by_role("dialog")).to_be_hidden()
    expect(page.get_by_role("button", name="View all details")).to_be_focused()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_ncc_columns_dismiss_outside_and_on_escape(
    complaints_page: Page, width: int, height: int
) -> None:
    page = complaints_page
    page.set_viewport_size({"width": width, "height": height})
    menu = page.locator("[data-ncc-column-menu]")
    chooser = menu.locator("summary")

    for _ in range(3):
        page.evaluate(
            "document.dispatchEvent(new CustomEvent('htmx:load', "
            "{detail: {elt: document}}))"
        )
    chooser.click()
    page.get_by_role("checkbox", name="Email", exact=True).check()
    expect(menu).to_have_attribute("open", "")
    outside = page.get_by_role("button", name="Outside control")
    outside.click()
    expect(menu).not_to_have_attribute("open", "")
    expect(outside).to_have_attribute("data-clicked", "true")
    expect(outside).to_be_focused()

    chooser.click()
    page.get_by_role("checkbox", name="Email", exact=True).focus()
    page.keyboard.press("Escape")
    expect(menu).not_to_have_attribute("open", "")
    expect(chooser).to_be_focused()
    chooser.click()
    chooser.click()
    expect(menu).not_to_have_attribute("open", "")


def test_ncc_columns_dismiss_after_view_replacement(complaints_page: Page) -> None:
    page = complaints_page
    page.evaluate(
        """() => {
            const view = document.querySelector('[data-ncc-complaints-view]');
            const replacement = view.cloneNode(true);
            delete replacement.dataset.nccReady;
            view.replaceWith(replacement);
            document.dispatchEvent(new CustomEvent('htmx:load', {
                detail: {elt: replacement}
            }));
        }"""
    )
    page.locator("summary", has_text="Choose columns").click()
    page.get_by_role("button", name="Outside control").click()
    expect(page.locator("[data-ncc-column-menu]")).not_to_have_attribute("open", "")
    page.locator("summary", has_text="Choose columns").click()
    page.keyboard.press("Escape")
    expect(page.locator("[data-ncc-column-menu]")).not_to_have_attribute("open", "")


def test_ncc_columns_dismiss_on_touch(browser: Browser) -> None:
    context = browser.new_context(
        viewport={"width": 390, "height": 844}, has_touch=True
    )
    try:
        page = _load_complaints_page(context.new_page())
        page.locator("summary", has_text="Choose columns").tap()
        page.get_by_role("checkbox", name="Email", exact=True).tap()
        expect(page.locator("[data-ncc-column-menu]")).to_have_attribute("open", "")
        outside = page.get_by_role("button", name="Outside control")
        outside.tap()
        expect(page.locator("[data-ncc-column-menu]")).not_to_have_attribute("open", "")
        expect(outside).to_have_attribute("data-clicked", "true")
    finally:
        context.close()


@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)])
def test_ncc_details_centered_with_application_css(
    complaints_page: Page, width: int, height: int
) -> None:
    page = complaints_page
    page.set_viewport_size({"width": width, "height": height})
    page.get_by_role("button", name="View all details").click()
    dialog = page.get_by_role("dialog")
    expect(dialog).to_be_visible()
    box = dialog.bounding_box()
    assert box is not None
    assert abs(box["x"] + box["width"] / 2 - width / 2) <= 1
    assert abs(box["y"] + box["height"] / 2 - height / 2) <= 1
    assert box["x"] >= 15
    assert box["y"] >= 15
    assert box["width"] <= width - 30
    assert box["height"] <= height - 30
    page.get_by_role("button", name="Close", exact=True).click()
    expect(dialog).to_be_hidden()
