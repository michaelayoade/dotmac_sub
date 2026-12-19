"""Rehearse a saved campaign journey revision without enrollment or contact output."""

from __future__ import annotations

import argparse
import json
from uuid import UUID

from app.services.campaign_journey import BlockReason
from app.services.campaign_journey_bindings import preview_journey
from app.services.campaign_journey_drafts import get_draft
from app.services.db_session_adapter import db_session_adapter


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--code", required=True)
    parser.add_argument("--revision", required=True, type=int)
    parser.add_argument("--subject-id", required=True, type=UUID)
    args = parser.parse_args()
    with db_session_adapter.read_session() as db:
        draft = get_draft(db, code=args.code, revision=args.revision)
        if draft is None:
            print(json.dumps({"preflight": "blocked", "reason": "unknown_revision"}))
            return 1
        result = preview_journey(
            db,
            definition=draft.definition,
            campaign_id=draft.id,
            revision=draft.revision,
            subject_id=args.subject_id,
        )
    if isinstance(result, BlockReason):
        print(json.dumps({"preflight": "blocked", "reason": result.value}))
        return 1
    print(
        json.dumps(
            {
                "preflight": "candidate",
                "code": draft.definition.code,
                "revision": draft.revision,
                "steps": [step.as_dict() for step in result.steps],
                "exits": [rule.reason.value for rule in result.exits],
                "delivery_authorized": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
