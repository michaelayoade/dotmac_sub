from __future__ import annotations

import re
from uuid import uuid4

from playwright.sync_api import expect


def test_project_column_picker_restores_view_after_filter_swap(admin_page, settings):
    admin_page.goto(f"{settings.base_url}/admin/projects")
    picker = admin_page.locator('[data-table-picker="admin-projects"]')
    picker.locator("summary").click()
    picker.locator("[data-table-reset]").click()

    table = admin_page.locator('table[data-table-view="admin-projects"]')
    expect(table.locator("th:visible")).to_have_count(9)
    picker.locator('[data-column-option="name"] input').check()
    expect(table.locator('th[data-column-key="name"]')).to_be_visible()
    assert any(
        cookie["name"] == "project_columns" for cookie in admin_page.context.cookies()
    )

    admin_page.locator('#project-filter-form select[name="status"]').select_option(
        "open"
    )
    admin_page.locator('#project-filter-form button[type="submit"]').click()
    expect(admin_page).to_have_url(re.compile(r".*status=open.*"))
    expect(picker.locator('[data-column-option="name"] input')).to_be_checked()
    expect(table.locator('th[data-column-key="name"]')).to_be_visible()

    picker.locator("summary").click()
    picker.locator("[data-table-reset]").click()
    expect(table.locator("th:visible")).to_have_count(9)
    expect(table.locator('th[data-column-key="name"]')).to_be_hidden()


def test_admin_project_customer_typeahead_selects_and_clears(admin_page, settings):
    customer_id = str(uuid4())
    requests: list[str] = []

    def fulfill_customer_search(route):
        requests.append(route.request.url)
        route.fulfill(
            status=200,
            content_type="application/json",
            body=(
                '{"items":[{"id":"'
                + customer_id
                + '","label":"Acme Fiber · ACC-420 · ops@acme.test",'
                '"email":"ops@acme.test","account_number":"ACC-420",'
                '"subscriber_number":"SUB-420"}],"count":1,"limit":20,'
                '"offset":0}'
            ),
        )

    admin_page.route("**/admin/projects/customers/search?**", fulfill_customer_search)
    admin_page.goto(
        f"{settings.base_url}/admin/projects/new",
        wait_until="domcontentloaded",
    )

    customer_search = admin_page.get_by_label("Customer", exact=True)
    customer_search.fill("Acme Fiber")
    expect(
        admin_page.get_by_role("option", name="Acme Fiber · ACC-420 · ops@acme.test")
    ).to_be_visible()
    assert len(requests) == 1

    admin_page.get_by_role(
        "option", name="Acme Fiber · ACC-420 · ops@acme.test"
    ).click()
    selected_id = admin_page.locator('input[name="subscriber_id"]')
    expect(selected_id).to_have_value(customer_id)

    admin_page.get_by_role("button", name="Clear").click()
    expect(customer_search).to_have_value("")
    expect(selected_id).to_have_value("")

    customer_search.fill("Unselected customer")
    validation = customer_search.evaluate(
        """input => {
            const allowed = input.form.dispatchEvent(
                new Event("submit", {bubbles: true, cancelable: true})
            );
            return {allowed, message: input.validationMessage};
        }"""
    )
    assert validation == {
        "allowed": False,
        "message": (
            "Select a customer from the search results or clear the search field."
        ),
    }


def test_admin_project_template_dependency_journey(admin_page, settings):
    template_name = f"E2E project template {uuid4().hex[:8]}"

    admin_page.goto(
        f"{settings.base_url}/admin/projects/templates",
        wait_until="domcontentloaded",
    )
    admin_page.get_by_role("link", name="New Template").click()
    admin_page.get_by_label("Name").fill(template_name)
    admin_page.get_by_label("Description").fill(
        "Disposable browser regression template"
    )
    admin_page.get_by_role("button", name="Create Template").click()
    expect(admin_page).to_have_url(
        re.compile(r".*/admin/projects/templates/[0-9a-f-]{36}$")
    )

    admin_page.get_by_role("link", name="Edit Tasks").click()
    admin_page.get_by_role("button", name="Add Task").click()
    admin_page.get_by_role("button", name="Add Task").click()

    titles = admin_page.get_by_label("Title")
    titles.nth(0).fill("Survey")
    titles.nth(1).fill("Install")
    admin_page.get_by_label("Depends on earlier work").nth(1).select_option(
        label="Task: Survey"
    )
    admin_page.get_by_role("button", name="Save new revision").click()

    task_rows = admin_page.locator("tbody tr")
    expect(task_rows.nth(0).locator("td").nth(1)).to_contain_text("Survey")
    expect(task_rows.nth(1).locator("td").nth(1)).to_contain_text("Install")
    expect(task_rows.nth(1).locator("td").nth(2)).to_have_text("Survey")

    admin_page.get_by_role("link", name="Edit Tasks").click()
    admin_page.get_by_role("button", name="Move up").nth(1).click()
    expect(
        admin_page.get_by_text(
            "A dependency was removed because it no longer precedes this task."
        )
    ).to_be_visible()
    admin_page.get_by_role("button", name="Save new revision").click()
    task_rows = admin_page.locator("tbody tr")
    expect(task_rows.nth(0).locator("td").nth(1)).to_contain_text("Install")
    expect(task_rows.nth(0).locator("td").nth(2)).to_have_text("-")

    admin_page.on("dialog", lambda dialog: dialog.accept())
    admin_page.get_by_role("button", name="Delete Template").click()
    expect(admin_page).to_have_url(
        re.compile(r"^https?://[^/?#]+/admin/projects/templates$")
    )
