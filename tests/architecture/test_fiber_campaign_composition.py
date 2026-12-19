"""The Sub preflight consumes public Starter values and has no delivery path."""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from app.services.sales import fiber_campaign as journey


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
        "app/services/sales/fiber_campaign.py",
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
                if name.endswith("/fiber_campaign.py"):
                    assert module in {
                        "__future__",
                        "typing",
                        "datetime",
                        "enum",
                        "dataclasses",
                        "uuid",
                        "dotmac_campaigns",
                    }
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
class AlternateSource:
    fact: journey.FiberEnquiry

    def enquiry(self, *, lead_id: UUID) -> journey.FiberEnquiry | None:
        return self.fact if self.fact.lead_id == lead_id else None


@dataclass(frozen=True)
class AlternatePolicy:
    fact: journey.FiberEnquiry
    eligible: bool

    def marketing_allowed(self, *, tenant_id: UUID, email: str) -> bool:
        return (
            self.eligible
            and tenant_id == self.fact.tenant_id
            and email == self.fact.email
        )


def test_rehearsal_composes_without_sub_storage_or_a_live_sender() -> None:
    config = journey.FiberJourney(
        tenant_id=uuid4(),
        initial_template="custom-intro-v3",
        reminder_delay=timedelta(days=5),
    )
    query = journey.FiberReviewQuery(
        lead_id=uuid4(), campaign_id=uuid4(), revision_number=5
    )
    fact = journey.FiberEnquiry(
        tenant_id=config.tenant_id,
        lead_id=query.lead_id,
        observation_id=uuid4(),
        conversation_id=uuid4(),
        fingerprint="a" * 64,
        email="test@example.com",
        opted_in=True,
        already_quoted=False,
    )
    source = AlternateSource(fact)
    policy = AlternatePolicy(fact, True)
    result = journey.review_fiber_follow_up(
        source=source, policy=policy, journey=config, query=query
    )
    assert isinstance(result, journey.FiberFollowUp)
    assert result.steps[0].template_slug == "custom-intro-v3"
    assert result.steps[1].delay == timedelta(days=5)
    assert (
        journey.review_fiber_follow_up(
            source=source,
            policy=policy,
            journey=replace(config, tenant_id=uuid4()),
            query=query,
        )
        is journey.FiberReviewReason.unresolved
    )
    assert (
        journey.review_fiber_follow_up(
            source=source,
            policy=replace(policy, eligible=False),
            journey=config,
            query=query,
        )
        is journey.FiberReviewReason.suppressed
    )
    assert (
        journey.review_fiber_follow_up(
            source=replace(source, fact=replace(fact, already_quoted=True)),
            policy=policy,
            journey=config,
            query=query,
        )
        is journey.FiberReviewReason.already_quoted
    )
