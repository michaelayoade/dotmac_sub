"""Authenticated browser coverage for the admin Quote-list state contract."""

from __future__ import annotations

import pytest
from playwright.sync_api import Page, expect

pytestmark = pytest.mark.e2e


def test_quote_column_picker_keeps_view_and_created_sort_across_filters(
    admin_page: Page, settings
) -> None:
    admin_page.add_init_script(
        "window.localStorage.setItem('dotmac_admin_tour_seen_v1', '1')"
    )
    admin_page.goto(f"{settings.base_url}/admin/sales/quotes")
    picker = admin_page.locator('[data-table-picker="admin-sales-quotes"]')
    picker.locator("summary").click()
    expect(picker.locator("[data-column-option]")).to_have_count(27)
    picker.locator("[data-table-reset]").click()
    table = admin_page.locator('table[data-table-view="admin-sales-quotes"]')
    expect(table.locator("th:visible")).to_have_count(7)

    picker.locator('[data-column-option="discount_amount"] input').check()
    picker.get_by_role("button", name="Move Total up").click()
    expect(table.locator('th[data-column-key="discount_amount"]')).to_be_visible()
    expect(
        table.get_by_role("link", name="Sort quotes by created ascending")
    ).to_be_visible()

    admin_page.locator(
        'form[action="/admin/sales/quotes"] select[name="status"]'
    ).select_option("draft")
    admin_page.get_by_role("button", name="Filter").click()
    admin_page.wait_for_url("**/admin/sales/quotes?*status=draft*")
    expect(table.locator('th[data-column-key="discount_amount"]')).to_be_visible()
    expect(
        table.get_by_role("link", name="Sort quotes by created ascending")
    ).to_be_visible()

    picker.locator("summary").click()
    picker.locator("[data-table-reset]").click()
    expect(table.locator("th:visible")).to_have_count(7)
    expect(table.locator('th[data-column-key="discount_amount"]')).to_be_hidden()


def test_quote_filters_are_visible_url_backed_and_reset_together(
    admin_page: Page,
    settings,
) -> None:
    admin_page.add_init_script(
        "window.localStorage.setItem('dotmac_admin_tour_seen_v1', '1')"
    )
    admin_page.goto(f"{settings.base_url}/admin/sales/quotes")

    search = admin_page.get_by_label("Search quotes")
    expect(search).to_be_visible()
    search.fill("browser quote state")
    admin_page.locator(
        'form[action="/admin/sales/quotes"] select[name="status"]'
    ).select_option("draft")
    admin_page.get_by_role("button", name="Filter").click()

    admin_page.wait_for_url("**/admin/sales/quotes?*search=*&status=draft*")
    expect(admin_page.get_by_label("Search quotes")).to_have_value(
        "browser quote state"
    )
    expect(
        admin_page.locator('form[action="/admin/sales/quotes"] select[name="status"]')
    ).to_have_value("draft")
    assert "page=1" in admin_page.url

    admin_page.get_by_role("link", name="Reset").click()
    admin_page.wait_for_url(f"{settings.base_url}/admin/sales/quotes")
    expect(admin_page.get_by_label("Search quotes")).to_have_value("")
    expect(
        admin_page.locator('form[action="/admin/sales/quotes"] select[name="status"]')
    ).to_have_value("")
