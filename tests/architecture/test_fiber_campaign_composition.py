"""The Sub preflight consumes public Starter values and has no delivery path."""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from app.services import campaign_journey as journey


def test_campaigns_is_a_non_core_starter_module() -> None:
    from dotmac_campaigns import module

    assert module.code == "campaigns"
    assert module.core is False
    assert module.migration_branch == "campaigns"
    assert module.version == "0.1.0a2"


def test_preflight_cannot_start_a_parallel_campaign_writer() -> None:
    root = Path(__file__).resolve().parents[2]
    allowed = {
        "AudienceBatch",
        "AudienceCandidate",
        "DeliveryState",
        "RecipientStopReason",
        "SequenceStep",
        "StopRecipient",
    }
    for name in (
        "app/services/campaign_journey.py",
        "app/services/campaign_journey_bindings.py",
        "app/services/campaign_journey_drafts.py",
        "app/services/sales/fiber_campaign_source.py",
        "scripts/campaign_preflight.py",
    ):
        tree = ast.parse((root / name).read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if module.startswith("dotmac_campaigns"):
                    assert module == "dotmac_campaigns"
                    assert {item.name for item in node.names} <= allowed
                if name.endswith("/campaign_journey.py"):
                    assert module in {
                        "__future__",
                        "typing",
                        "pydantic",
                        "datetime",
                        "enum",
                        "dataclasses",
                        "uuid",
                        "dotmac_campaigns",
                    }
                if module == "app.services.comms_campaigns":
                    assert {item.name for item in node.names} == {
                        "read_campaign_contact"
                    }
                    continue
                assert not module.startswith(
                    (
                        "app.tasks",
                        "app.services.comms_campaigns",
                        "app.services.communication_intents",
                    )
                )
            if isinstance(node, ast.Import):
                assert {a.name for a in node.names} <= {"hashlib", "argparse", "json"}
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if name.endswith("campaign_journey_drafts.py") and node.func.attr in {
                    "add",
                    "flush",
                }:
                    continue
                assert node.func.attr not in {
                    "add",
                    "flush",
                    "commit",
                    "delay",
                    "apply_async",
                    "submit",
                    "send",
                }


@dataclass(frozen=True)
class ExternalSource:
    fact: journey.Subject

    def resolve(self, *, subject_id: UUID, channel: str) -> journey.Subject:
        return self.fact


@dataclass(frozen=True)
class ExternalPolicy:
    permitted: bool

    def allows(self, subject: journey.Subject) -> bool:
        return self.permitted


def test_an_unrelated_capability_needs_no_engine_change() -> None:
    config = journey.JourneyDefinition(
        code="workshop-series",
        name="Training",
        trigger="training.registered",
        channel="sms",
        steps=tuple(
            journey.JourneyStep(template_slug=f"training-{i}", delay_seconds=i * 3600)
            for i in range(4)
        ),
    )
    trigger = journey.TriggerOption(
        key=config.trigger,
        label="Training",
        capability="training.registered",
        source_owner="training",
        purpose="Attendance",
        consent_reason="training_consent",
        channels=("sms",),
        exit_rules=(),
    )
    query = journey.PreviewQuery(uuid4(), uuid4(), uuid4(), 1)
    subject = journey.Subject(
        query.tenant_id, query.subject_id, "sms", "private", uuid4(), "proof", True
    )

    def rehearse(
        fact: journey.Subject, permitted: bool = True
    ) -> journey.JourneyPreview | journey.BlockReason:
        return journey.compose_preview(
            definition=config,
            trigger=trigger,
            query=query,
            source=ExternalSource(fact),
            policy=ExternalPolicy(permitted),
        )

    result = rehearse(subject)
    assert isinstance(result, journey.JourneyPreview)
    assert len(result.steps) == 4
    assert result.steps[-1].delay == timedelta(hours=3)
    assert all(step.template_channel == "sms" for step in result.steps)
    assert "private" not in repr(result)
    assert (
        rehearse(replace(subject, tenant_id=uuid4())) is journey.BlockReason.unresolved
    )
    assert (
        rehearse(replace(subject, subject_id=uuid4())) is journey.BlockReason.unresolved
    )
    assert rehearse(replace(subject, channel="other")) is journey.BlockReason.unresolved
    assert rehearse(replace(subject, consented=False)) is journey.BlockReason.no_consent
    assert rehearse(subject, False) is journey.BlockReason.suppressed


def test_core_and_cli_have_no_specific_journey_or_channel() -> None:
    root = Path(__file__).resolve().parents[2]
    for path in ("app/services/campaign_journey.py", "scripts/campaign_preflight.py"):
        source = (root / path).read_text().casefold()
        for token in (
            "fiber",
            "fibre",
            "subscriber",
            "email",
            "whatsapp",
            "quote_request",
        ):
            assert token not in source
