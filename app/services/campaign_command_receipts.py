"""Transaction-local storage for retryable campaign staff commands."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from pydantic import BaseModel, JsonValue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.comms_campaign import CampaignCommandReceipt
from app.services.domain_errors import DomainError


@dataclass(frozen=True, slots=True)
class CampaignCommandReplay:
    actor_id: str
    request_key: str
    fingerprint: str
    original: dict[str, object] | None = None

    def record(self, db: Session, *, result: BaseModel) -> None:
        db.add(
            CampaignCommandReceipt(
                actor_id=self.actor_id,
                request_key=self.request_key,
                fingerprint=self.fingerprint,
                result=result.model_dump(mode="json"),
            )
        )


def find_campaign_command(
    db: Session,
    *,
    actor_id: str | None,
    request_key: str | None,
    inputs: tuple[JsonValue, ...],
) -> CampaignCommandReplay | None:
    if request_key is None:
        return None
    if not actor_id or not request_key.strip() or len(request_key) > 120:
        raise DomainError(
            code="campaign_idempotency_invalid",
            message="Use a valid request key and authenticated staff account.",
            retryable=False,
        )
    key = (actor_id, request_key)
    key_bytes = json.dumps(key, separators=(",", ":")).encode()
    if db.get_bind().dialect.name == "postgresql":
        key_hash = hashlib.sha256(b"campaign-command:" + key_bytes).digest()
        lock = int.from_bytes(key_hash[:8], "big", signed=True)
        db.execute(select(func.pg_advisory_xact_lock(lock)))
    fingerprint = hashlib.sha256(
        json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    receipt = db.get(CampaignCommandReceipt, key)
    if receipt is not None and receipt.fingerprint != fingerprint:
        raise DomainError(
            code="campaign_idempotency_conflict",
            message="That request key was used with different campaign inputs.",
            retryable=False,
        )
    return CampaignCommandReplay(
        actor_id, request_key, fingerprint, receipt.result if receipt else None
    )
