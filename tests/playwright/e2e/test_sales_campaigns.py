"""Campaign workspace form recovery in the real browser and application."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from playwright.sync_api import APIRequestContext, Page, expect

from app.schemas.campaigns import CampaignCreate, CampaignRead, CampaignUpdate
from tests.playwright.helpers.api import bearer_headers
from tests.playwright.helpers.config import E2ESettings

pytestmark = pytest.mark.e2e


@pytest.mark.parametrize("width", [390, 1440], ids=["mobile", "desktop"])
def test_compose_subscriber_journey(
    admin_page: Page, settings: E2ESettings, width: int
) -> None:
    page = admin_page
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script(
        "window.localStorage.setItem('dotmac_admin_tour_seen_v1', '1')"
    )
    page.goto(f"{settings.base_url}/admin/sales/campaigns/journeys")
    code = f"training-{uuid4().hex}"
    page.locator('input[name="code"]').fill(code)
    page.locator('input[name="name"]').fill("Subscriber training")
    page.locator('select[name="trigger"]').select_option("subscriber.created")
    page.locator('select[name="step_count"]').select_option("3")
    for index in range(3):
        if index:
            page.get_by_text(f"Step {index + 1}", exact=True).click()
        page.locator(f'input[name="step_{index}_template_slug"]').fill(
            f"training-{index}"
        )
        if index:
            page.locator(f'input[name="step_{index}_delay_seconds"]').fill("3600")
    page.get_by_role("button", name="Save journey revision").click()
    expect(page.get_by_role("heading", name="Preview saved revision 1")).to_be_visible()
    expect(page.locator('input[name="step_2_template_slug"]')).to_have_value(
        "training-2"
    )
    page.locator('input[name="subject_id"]').fill(str(uuid4()))
    page.get_by_role("button", name="Preview eligibility").click()
    expect(page.get_by_text("Blocked — unresolved subject", exact=True)).to_be_visible()


@pytest.mark.parametrize("width", [390, 1440], ids=["mobile", "desktop"])
def test_draft_validation_and_review_recovery(
    admin_page: Page, settings: E2ESettings, width: int
) -> None:
    page = admin_page
    page.set_viewport_size({"width": width, "height": 900})
    page.add_init_script(
        "window.localStorage.setItem('dotmac_admin_tour_seen_v1', '1')"
    )
    base = f"{settings.base_url}/admin/sales/campaigns"
    page.goto(f"{base}/reach")
    expect(page.get_by_role("heading", name="Audience reach")).to_be_visible()
    page.get_by_role("combobox", name="Channel", exact=True).select_option("whatsapp")
    page.get_by_role("button", name="Check reach").click()
    expect(page.get_by_text("Eligible for this channel", exact=True)).to_be_visible()
    expect(page.get_by_role("combobox", name="Channel", exact=True)).to_have_value(
        "whatsapp"
    )
    page.goto(f"{base}/new")
    campaign_name = page.get_by_label("Campaign name")
    subject = page.get_by_label("Subject", exact=True)
    submit = page.get_by_role("button", name="Create draft")
    campaign_name.evaluate("(input) => input.removeAttribute('maxlength')")
    campaign_name.fill("x" * 201)
    subject.fill("Keep this subject")
    with page.expect_navigation() as invalid:
        submit.click()
    assert invalid.value is not None and invalid.value.status == 422
    expect(campaign_name).to_have_value("x" * 201)
    expect(subject).to_have_value("Keep this subject")
    expect(page.get_by_text("at most 200 characters", exact=False)).to_be_visible()

    name = f"Campaign review {uuid4().hex}"
    campaign_name.fill(name)
    message = page.get_by_label("Message", exact=True)
    message.fill("Synthetic browser test draft")
    subject.fill("")
    with page.expect_navigation() as missing_subject:
        submit.click()
    assert missing_subject.value is not None and missing_subject.value.status == 400
    expect(page.get_by_role("alert")).to_contain_text("Email subject is required")
    expect(message).to_have_value("Synthetic browser test draft")
    subject.fill("Keep this subject")
    submit.click()
    expect(page.get_by_role("heading", name=name)).to_be_visible()
    detail = page.url.split("?")[0]

    # Submit a stale confirmation as a full browser navigation so the recovery
    # action and refreshed readiness are checked in the rendered workspace.
    csrf = page.locator('input[name="_csrf_token"]').first.input_value()
    with page.expect_navigation() as stale:
        page.evaluate(
            """({action, csrf}) => {
                const form = document.createElement('form');
                form.method = 'post';
                form.action = action;
                const fields = {
                    _csrf_token: csrf,
                    batch_size: '1',
                    confirmation_token: 'b'.repeat(64),
                };
                for (const [name, value] of Object.entries(fields)) {
                    const field = document.createElement('input');
                    field.type = 'hidden';
                    field.name = name;
                    field.value = value;
                    form.append(field);
                }
                document.body.append(form);
                form.submit();
            }""",
            {"action": f"{detail}/send", "csrf": csrf},
        )
    assert stale.value is not None and stale.value.status == 409
    expect(page.get_by_role("alert")).to_contain_text("Review a fresh preview")
    page.get_by_role("link", name="Review again").click()
    expect(page.get_by_role("heading", name="Send review")).to_be_visible()
    expect(page.get_by_role("region", name="Recipient impact")).to_be_visible()

    invalid_review = page.goto(f"{detail}?review=send&batch_size=0")
    assert invalid_review is not None and invalid_review.status == 400
    expect(page.get_by_role("heading", name="Invalid request")).to_be_visible()
    expect(page.get_by_text("Some details are missing", exact=False)).to_be_visible()

    missing = page.goto(f"{base}/{uuid4()}")
    assert missing is not None and missing.status == 404
    expect(page.get_by_role("heading", name="Page not found")).to_be_visible()


def test_campaign_workspace_rejects_staff_without_admin_role(
    agent_page: Page, settings: E2ESettings
) -> None:
    denied = agent_page.goto(f"{settings.base_url}/admin/sales/campaigns")
    assert denied is not None and denied.status == 403
    expect(agent_page.get_by_role("heading", name="Access Denied")).to_be_visible()
    expect(
        agent_page.get_by_text("Contact your administrator", exact=False)
    ).to_be_visible()


def test_campaign_api_requires_draft_and_fresh_schedule_review(
    api_context: APIRequestContext, admin_token: str
) -> None:
    path = "/api/v1/campaigns"
    headers = bearer_headers(admin_token)
    scheduled_at = datetime.now(UTC) + timedelta(days=1)
    draft = CampaignCreate(
        name=f"Campaign API review {uuid4().hex}",
        subject="Campaign API review",
        body_text="Synthetic API test draft",
    )
    direct = draft.model_copy(update={"scheduled_at": scheduled_at})
    rejected = api_context.post(
        path, headers=headers, data=direct.model_dump(mode="json", exclude_unset=True)
    )
    assert rejected.status == 422
    assert "Create a draft first" in rejected.text()

    created = api_context.post(
        path, headers=headers, data=draft.model_dump(mode="json", exclude_unset=True)
    )
    assert created.status == 201, created.text()
    campaign = CampaignRead.model_validate(created.json())
    assert campaign.status == "draft"
    assert campaign.scheduled_at is None

    detail = f"{path}/{campaign.id}"
    schedule = CampaignUpdate(status="scheduled", scheduled_at=scheduled_at).model_dump(
        mode="json", exclude_unset=True
    )
    for suffix in ("", f"?confirmation_token={'b' * 64}"):
        rejected = api_context.patch(detail + suffix, headers=headers, data=schedule)
        assert rejected.status == 409
        assert "Review a fresh preview" in rejected.text()
    saved = api_context.get(detail, headers=headers)
    assert saved.status == 200
    remaining_draft = CampaignRead.model_validate(saved.json())
    assert remaining_draft.status == "draft"
    assert remaining_draft.scheduled_at is None


def test_campaign_workspace_sender_suppression_step_and_recipient_routes(
    admin_page: Page, settings: E2ESettings
) -> None:
    page = admin_page
    base = f"{settings.base_url}/admin/sales/campaigns"
    suffix = uuid4().hex[:10]

    page.goto(f"{base}/senders")
    sender = page.locator('form[action$="/senders"][method="post"]')
    sender.get_by_label("Name").fill(f"Campaign test sender {suffix}")
    sender.get_by_label("Sender key").fill(f"test-{suffix}")
    sender.get_by_role("button", name="Save sender").click()
    expect(page.get_by_text("Sender saved.", exact=True)).to_be_visible()
    page.get_by_role("link", name=f"Edit Campaign test sender {suffix}").click()
    page.get_by_role("button", name="Save sender").click()
    expect(page.get_by_text("Sender saved.", exact=True)).to_be_visible()

    page.goto(f"{base}/suppressions")
    suppress = page.locator('form[action$="/suppressions"][method="post"]')
    address = f"suppress-{suffix}@example.com"
    suppress.get_by_role("textbox", name="Address").fill(address)
    suppress.locator('input[name="confirmed"]').check()
    suppress.get_by_role("button", name="Suppress marketing").click()
    expect(
        page.get_by_text("Marketing suppression recorded.", exact=True)
    ).to_be_visible()
    row = page.get_by_role("row").filter(has_text=address)
    row.get_by_text("Remove", exact=True).click()
    row.get_by_role("button", name="Confirm removal").click()
    expect(
        page.get_by_text("Marketing suppression removed.", exact=True)
    ).to_be_visible()

    page.goto(f"{base}/new")
    page.get_by_label("Campaign name").fill(f"Route smoke {suffix}")
    page.get_by_label("Campaign type").select_option("nurture")
    page.get_by_label("Subject", exact=True).fill("Route smoke")
    page.get_by_label("Message", exact=True).fill("Synthetic route smoke test")
    page.get_by_role("button", name="Create draft").click()
    expect(page.get_by_role("heading", name=f"Route smoke {suffix}")).to_be_visible()
    page.get_by_role("link", name="Sequence", exact=True).click()
    page.get_by_label("Name").fill(f"Nurture step {suffix}")
    page.get_by_role("button", name="Save step").click()
    expect(page.get_by_text("Step saved.", exact=True)).to_be_visible()
    step = page.get_by_role("row").filter(has_text=f"Nurture step {suffix}")
    step.get_by_role("link", name="Edit").click()
    page.get_by_role("button", name="Save step").click()
    expect(page.get_by_text("Step saved.", exact=True)).to_be_visible()
    step.get_by_text("Delete", exact=True).click()
    step.get_by_role("button", name="Confirm deletion").click()
    expect(page.get_by_text("Step deleted.", exact=True)).to_be_visible()
    page.get_by_role("link", name="Recipients", exact=True).click()
    expect(page.get_by_text("No recipients found", exact=True)).to_be_visible()
