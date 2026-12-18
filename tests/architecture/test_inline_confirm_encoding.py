"""Stored text placed in an inline confirmation must stay one string value."""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from jinja2 import Environment

ADMIN = Path(__file__).resolve().parents[2] / "templates" / "admin"
HANDLER = re.compile(r'onsubmit="(return confirm\(\{\{.*?\}\}\);?)"', re.S)
TEXT = 'O\'Neil "A&B" <b>\\ Ltd'

CASES = [
    (
        "inbox/email_routes.html",
        "route.email_address",
        {"route": NS(email_address=TEXT)},
    ),
    (
        "referrals/detail.html",
        "row.referrer",
        {"row": NS(reward="NGN 5,000.00", referrer=TEXT)},
    ),
    ("resellers/detail.html", "reseller.name", {"reseller": NS(name=TEXT)}),
    (
        "vendors/detail.html",
        "user.display_name",
        {"user": NS(display_name=TEXT, email="a@example.com")},
    ),
    ("system/email.html", "sender.sender_key", {"sender": NS(sender_key=TEXT)}),
    ("system/secrets.html", "secret.path", {"secret": NS(path=TEXT)}),
]


@pytest.mark.parametrize(("template", "value", "context"), CASES)
def test_confirmation_text_is_one_encoded_string(
    template: str, value: str, context: dict[str, object]
) -> None:
    source = (ADMIN / template).read_text()
    handlers = [h for h in HANDLER.findall(source) if value in h]
    assert len(handlers) == 1

    rendered = Environment(autoescape=True).from_string(handlers[0]).render(context)

    assert '"' not in rendered  # cannot end the HTML attribute
    script = html.unescape(rendered).rstrip(";")
    argument = script.removeprefix("return confirm(").removesuffix(")")
    assert TEXT in json.loads(argument)


def test_payment_intent_confirmation_is_read_from_a_data_attribute() -> None:
    source = (ADMIN / "customers/payment_intents.html").read_text()
    attribute = 'data-confirm-message="{{ cancellation.confirmation_message }}"'
    assert source.count(attribute) == 1
    assert 'onsubmit="return confirm(this.dataset.confirmMessage);"' in source

    rendered = (
        Environment(autoescape=True)
        .from_string(attribute)
        .render(cancellation=NS(confirmation_message=TEXT))
    )
    value = rendered.removeprefix('data-confirm-message="').removesuffix('"')
    assert '"' not in value
    assert html.unescape(value) == TEXT


# Values that only the application chooses: counts, enums and fixed wording.
APPLICATION_VALUES = {
    "billing_mode_transition.target_mode.value",
    "detail.impact.extendable_count",
    "preview.eligible_count",
    "run.ok_rows",
    "stage_lead_counts.get(stage.id|string, 0)",
}
CONFIRM_ATTRIBUTE = re.compile(r'\bon(?:submit|click)="([^"]*\bconfirm\([^"]*)"')
EXPRESSION = re.compile(r"\{\{(.*?)\}\}", re.S)
FIXED_CHOICE = re.compile(r"'[^']*' if (?:(?! else ).)+ else '[^']*'")


def test_inline_confirmations_encode_every_stored_value() -> None:
    unencoded = [
        f"{path.relative_to(ADMIN.parent)}: {expression.strip()}"
        for path in sorted(ADMIN.parent.rglob("*.html"))
        for attribute in CONFIRM_ATTRIBUTE.findall(path.read_text())
        for expression in EXPRESSION.findall(attribute)
        if not re.search(r"\|\s*tojson\s*\|\s*forceescape\s*$", expression)
        and expression.strip() not in APPLICATION_VALUES
        and not FIXED_CHOICE.fullmatch(expression.strip())
    ]
    assert unencoded == []
