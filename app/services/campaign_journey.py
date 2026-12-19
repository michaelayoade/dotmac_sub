"""Compile validated journey definitions into Starter inputs. No I/O or dispatch."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal, Protocol, Self
from uuid import UUID, uuid5

from dotmac_campaigns import (
    AudienceBatch,
    AudienceCandidate,
    DeliveryState,
    RecipientStopReason,
    SequenceStep,
    StopRecipient,
)
from pydantic import BaseModel, ConfigDict, Field, model_validator


class JourneyStep(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    template_slug: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,119}$")
    delay_seconds: int = Field(strict=True, ge=0, le=31536000)
    advance_on: Literal["delivered", "accepted"] = "delivered"


class JourneyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)
    code: str = Field(pattern=r"^[a-z][a-z0-9-]{1,79}$")
    name: str = Field(min_length=1, max_length=160)
    trigger: str = Field(min_length=1, max_length=100)
    channel: str = Field(min_length=1, max_length=40)
    exits: tuple[str, ...] = ()
    steps: tuple[JourneyStep, ...] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def check_sequence(self) -> Self:
        if self.steps[0].delay_seconds or self.steps[0].advance_on != "delivered":
            raise ValueError("Start immediately with no predecessor condition.")
        if len(set(self.exits)) != len(self.exits):
            raise ValueError("Choose each exit once.")
        return self

    def enrollment_key(self, tenant_id: UUID, subject_id: UUID) -> UUID:
        return uuid5(tenant_id, f"{self.trigger}:{self.code}:{subject_id}")

    @property
    def fingerprint(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class BlockReason(StrEnum):
    unresolved = "unresolved_subject"
    no_consent = "no_explicit_consent"
    suppressed = "suppressed"
    source_excluded = "source_excluded"
    invalid_definition = "invalid_definition"


@dataclass(frozen=True, slots=True)
class Subject:
    tenant_id: UUID
    subject_id: UUID
    channel: str
    address: str = field(repr=False)
    evidence_id: UUID
    evidence_fingerprint: str
    consented: bool
    conversation_id: UUID | None = None


class AudienceSource(Protocol):
    def resolve(self, *, subject_id: UUID, channel: str) -> Subject | BlockReason: ...


class EligibilityPolicy(Protocol):
    def allows(self, subject: Subject) -> bool: ...


@dataclass(frozen=True, slots=True)
class ExitRule:
    reason: RecipientStopReason
    owner: str
    require_conversation: bool


@dataclass(frozen=True, slots=True)
class TriggerOption:
    key: str
    label: str
    capability: str
    source_owner: str
    purpose: str
    consent_reason: str
    channels: tuple[str, ...]
    exit_rules: tuple[ExitRule, ...]
    required_exits: tuple[str, ...] = ()
    max_steps: int = 10
    outcomes: tuple[str, ...] = ("delivered", "accepted")

    @property
    def exits(self) -> tuple[str, ...]:
        return tuple(rule.reason.value for rule in self.exit_rules)

    def validate(self, definition: JourneyDefinition) -> None:
        if self.key != definition.trigger or definition.channel not in self.channels:
            raise ValueError("Select a channel supported by the trigger.")
        if len(definition.steps) > self.max_steps:
            raise ValueError(f"This purpose permits at most {self.max_steps} steps.")
        if any(step.advance_on not in self.outcomes for step in definition.steps):
            raise ValueError("Select an allowed delivery outcome for this purpose.")
        if not set(self.required_exits) <= set(definition.exits) <= set(self.exits):
            raise ValueError("Include all required exits and only supported exits.")


@dataclass(frozen=True, slots=True)
class JourneyPreview:
    enrollment_key: UUID
    conversation_id: UUID | None
    audience: AudienceBatch = field(repr=False)
    steps: tuple[SequenceStep, ...]
    exits: tuple[ExitRule, ...]
    definition_fingerprint: str


@dataclass(frozen=True, slots=True)
class PreviewQuery:
    tenant_id: UUID
    subject_id: UUID
    campaign_id: UUID
    revision: int


def compose_preview(
    *,
    definition: JourneyDefinition,
    trigger: TriggerOption,
    query: PreviewQuery,
    source: AudienceSource,
    policy: EligibilityPolicy,
) -> JourneyPreview | BlockReason:
    """Rehearse a hypothetical event against current subject and consent evidence."""
    trigger.validate(definition)
    if query.revision < 1:
        return BlockReason.unresolved
    subject = source.resolve(subject_id=query.subject_id, channel=definition.channel)
    if isinstance(subject, BlockReason):
        return subject
    if (
        subject.tenant_id != query.tenant_id
        or subject.subject_id != query.subject_id
        or subject.channel != definition.channel
        or not subject.address.strip()
        or not subject.evidence_fingerprint
    ):
        return BlockReason.unresolved
    if subject.consented is not True:
        return BlockReason.no_consent
    if not policy.allows(subject):
        return BlockReason.suppressed
    key = definition.enrollment_key(query.tenant_id, query.subject_id)
    context: dict[str, object] = {
        "campaign_id": str(query.campaign_id),
        "revision_number": query.revision,
        "enrollment_key": str(key),
        "evidence_id": str(subject.evidence_id),
        "definition_fingerprint": definition.fingerprint,
        "trigger": definition.trigger,
    }
    if subject.conversation_id:
        context["conversation_id"] = str(subject.conversation_id)
    candidate = AudienceCandidate(
        source_subject_id=str(query.subject_id),
        channel=subject.channel,
        address=subject.address,
        context=context,
        eligibility_reason=trigger.consent_reason,
    )
    evidence = json.dumps(
        [candidate.as_dict(), subject.evidence_fingerprint, trigger.capability],
        sort_keys=True,
        separators=(",", ":"),
    )
    return JourneyPreview(
        enrollment_key=key,
        conversation_id=subject.conversation_id,
        audience=AudienceBatch(
            source_owner=trigger.source_owner,
            source_version=f"{definition.code}:v{query.revision}",
            source_fingerprint=hashlib.sha256(evidence.encode()).hexdigest(),
            eligibility_reason=trigger.consent_reason,
            candidates=(candidate,),
        ),
        steps=tuple(
            SequenceStep(
                position=index,
                delay=timedelta(seconds=step.delay_seconds),
                template_slug=step.template_slug,
                template_channel=definition.channel,
                advance_on=frozenset({DeliveryState(step.advance_on)}),
            )
            for index, step in enumerate(definition.steps)
        ),
        exits=tuple(
            rule for rule in trigger.exit_rules if rule.reason.value in definition.exits
        ),
        definition_fingerprint=definition.fingerprint,
    )


@dataclass(frozen=True, slots=True)
class Enrollment:
    tenant_id: UUID
    subject_id: UUID
    enrollment_key: UUID
    conversation_id: UUID | None
    recipient_id: UUID
    definition_fingerprint: str


@dataclass(frozen=True, slots=True)
class StopEvent:
    tenant_id: UUID
    subject_id: UUID
    event_id: UUID
    occurred_at: datetime
    reason: RecipientStopReason
    source_owner: str
    conversation_id: UUID | None = None


def review_stop(
    *,
    definition: JourneyDefinition,
    trigger: TriggerOption,
    event: StopEvent,
    matches: tuple[Enrollment, ...],
) -> StopRecipient | BlockReason:
    """Map only a registered exit to one recipient on the reviewed definition."""
    trigger.validate(definition)
    rules = tuple(
        rule
        for rule in trigger.exit_rules
        if rule.reason == event.reason
        and rule.owner == event.source_owner
        and rule.reason.value in definition.exits
    )
    if len(matches) != 1 or len(rules) != 1:
        return BlockReason.unresolved
    enrollment = matches[0]
    if (
        enrollment.tenant_id != event.tenant_id
        or enrollment.subject_id != event.subject_id
        or enrollment.definition_fingerprint != definition.fingerprint
        or enrollment.enrollment_key
        != definition.enrollment_key(event.tenant_id, event.subject_id)
        or event.occurred_at.utcoffset() is None
        or (rules[0].require_conversation and event.conversation_id is None)
        or (
            event.conversation_id is not None
            and event.conversation_id != enrollment.conversation_id
        )
    ):
        return BlockReason.unresolved
    return StopRecipient(
        recipient_id=enrollment.recipient_id,
        reason=event.reason,
        source_owner=rules[0].owner,
        source_event_id=str(event.event_id),
        recorded_at=event.occurred_at,
    )
