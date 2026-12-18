"""Support-ticket admin interaction tests."""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect


def test_column_picker_closes_from_trigger_and_outside_click(
    admin_page: Page, settings
) -> None:
    """The shared picker closes and restores its saved view after a result swap."""

    admin_page.goto(f"{settings.base_url}/admin/support/tickets")

    picker = admin_page.locator('[data-table-picker="admin-support-tickets"]')
    details = picker.locator("details")
    trigger = picker.locator("summary")
    panel = picker.get_by_role("group", name="Support ticket columns")

    trigger.click()
    expect(panel).to_be_visible()
    expect(details).to_have_attribute("open", "")

    trigger.click()
    expect(panel).to_be_hidden()

    trigger.click()
    expect(panel).to_be_visible()
    admin_page.get_by_role("heading", name="Support Tickets").click()
    expect(panel).to_be_hidden()

    trigger.click()
    picker.locator('[data-column-option="region"] input').check()
    expect(admin_page.locator('th[data-column-key="region"]')).to_be_visible()
    assert any(
        cookie["name"] == "ticket_columns" for cookie in admin_page.context.cookies()
    )

    admin_page.locator("#ticket-status-filter").select_option("not_closed")
    expect(admin_page).to_have_url(re.compile(r".*status=not_closed.*"))
    expect(picker.locator('[data-column-option="region"] input')).to_be_checked()
    expect(admin_page.locator('th[data-column-key="region"]')).to_be_visible()


def test_filter_feedback_reports_loading_and_keeps_results_on_failure(
    admin_page: Page, settings
) -> None:
    admin_page.goto(f"{settings.base_url}/admin/support/tickets")
    held_routes = []
    admin_page.route(
        "**/admin/support/tickets?**", lambda route: held_routes.append(route)
    )

    admin_page.locator("#ticket-status-filter").select_option("not_closed")
    expect(admin_page.get_by_text("Updating tickets…", exact=True)).to_be_visible()
    assert held_routes

    held_routes.pop().abort("failed")

    error = admin_page.get_by_role("alert")
    expect(error).to_contain_text(
        "Couldn’t update tickets. Your current results are still shown."
    )
    expect(error.get_by_role("button", name="Retry")).to_be_visible()
    expect(admin_page.locator("#tickets-table")).to_be_visible()


def test_applied_filter_is_restored_after_returning_from_ticket_detail(
    admin_page: Page, settings
) -> None:
    admin_page.goto(f"{settings.base_url}/admin/support/tickets")
    admin_page.get_by_role("button", name="Clear ticket filters").click()
    admin_page.wait_for_url("**/admin/support/tickets")

    admin_page.locator("#ticket-status-filter").select_option("not_closed")
    expect(admin_page).to_have_url(re.compile(r".*status=not_closed.*"))
    filtered_url = admin_page.url

    ticket_link = admin_page.locator(
        "#tickets-table tbody a[href^='/admin/support/tickets/']"
    ).first
    expect(ticket_link).to_be_visible()
    ticket_link.click()
    admin_page.wait_for_url("**/admin/support/tickets/**")

    admin_page.locator("a[href='/admin/support/tickets']").first.click()
    expect(admin_page).to_have_url(
        re.compile(r".*/admin/support/tickets\?.*status=not_closed.*")
    )
    expect(admin_page.locator("#ticket-status-filter")).to_have_value("not_closed")


def test_comment_submit_lock_blocks_repeats_and_resets_after_returned_page(
    admin_page: Page, settings
) -> None:
    admin_page.goto(f"{settings.base_url}/admin/support/tickets")
    admin_page.locator(
        "#tickets-table tbody a[href^='/admin/support/tickets/']"
    ).first.click()
    admin_page.wait_for_url("**/admin/support/tickets/**")

    comment_form = admin_page.locator("form[action$='/comment']")
    submit = comment_form.locator("button[type='submit']")
    comment_form.locator("textarea[name='body']").fill("")
    comment_form.evaluate("form => form.requestSubmit()")
    expect(submit).to_be_enabled()

    comment_form.locator("textarea[name='body']").fill("Submit lock proof")
    submission_results = comment_form.evaluate(
        """form => {
            const submitEvent = () => new SubmitEvent('submit', {
                bubbles: true,
                cancelable: true,
            });
            return [
                form.dispatchEvent(submitEvent()),
                form.dispatchEvent(submitEvent()),
            ];
        }"""
    )

    assert submission_results == [True, False]
    expect(submit).to_be_disabled()
    expect(submit).to_have_attribute("aria-busy", "true")
    admin_page.evaluate("window.dispatchEvent(new PageTransitionEvent('pageshow'))")
    expect(submit).to_be_enabled()
