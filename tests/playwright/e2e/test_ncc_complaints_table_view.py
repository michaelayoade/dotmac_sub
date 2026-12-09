"""Browser behavior for the NCC complaints column chooser and detail modal."""

from pathlib import Path

from playwright.sync_api import Page, expect

SCRIPT = Path(__file__).resolve().parents[3] / "static/js/ncc-complaints-table.js"
PAGE = """
<section data-ncc-complaints-view data-ncc-storage-key="ncc-columns-test">
  <button type="button" data-ncc-show-all>Show all</button>
  <button type="button" data-ncc-reset-columns>Reset to default</button>
  <label><input type="checkbox" data-ncc-column-choice="filing_status" checked disabled>Filing status</label>
  <label><input type="checkbox" data-ncc-column-choice="Ticket ID" checked disabled>Ticket ID</label>
  <label><input type="checkbox" data-ncc-column-choice="Subject">Subject</label>
  <table><thead><tr>
    <th data-ncc-column="filing_status">Filing status</th>
    <th data-ncc-column="Ticket ID">Ticket ID</th>
    <th data-ncc-column="Subject" hidden>Subject</th>
  </tr></thead><tbody><tr>
    <td data-ncc-column="filing_status">Ready</td>
    <td data-ncc-column="Ticket ID">NCC-1</td>
    <td data-ncc-column="Subject" hidden>Slow service</td>
    <td><button type="button" data-ncc-open="complaint-1">Details</button></td>
  </tr></tbody></table>
  <dialog id="complaint-1"><form method="dialog"><button>Close</button></form>
    <p>All filing fields</p>
  </dialog>
</section>
<script src="/ncc-complaints-table.js"></script>
"""


def test_ncc_column_choice_persists_and_details_open(anon_page: Page) -> None:
    page = anon_page

    def serve(route) -> None:
        if route.request.url.endswith(".js"):
            route.fulfill(
                content_type="application/javascript", body=SCRIPT.read_text()
            )
        else:
            route.fulfill(content_type="text/html", body=PAGE)

    page.route("https://ncc-complaints.test/**", serve)
    page.goto("https://ncc-complaints.test/")
    subject = page.locator('th[data-ncc-column="Subject"]')
    expect(subject).to_be_hidden()

    page.get_by_role("button", name="Show all").click()
    expect(subject).to_be_visible()
    page.reload()
    expect(subject).to_be_visible()

    page.get_by_role("button", name="Reset to default").click()
    expect(subject).to_be_hidden()
    page.get_by_role("checkbox", name="Subject").check()
    expect(subject).to_be_visible()
    page.reload()
    expect(subject).to_be_visible()
    page.get_by_role("checkbox", name="Subject").uncheck()
    expect(subject).to_be_hidden()
    page.get_by_role("button", name="Details").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.get_by_role("button", name="Close").click()
    expect(page.get_by_role("dialog")).to_be_hidden()
