"""Rehearse the fibre campaign without recording an enrollment or exposing contacts."""

from __future__ import annotations

import argparse
import json
from uuid import UUID

from app.services.db_session_adapter import db_session_adapter
from app.services.sales.fiber_campaign import (
    FiberReviewQuery,
    FiberReviewReason,
    review_fiber_follow_up,
)
from app.services.sales.fiber_campaign_source import (
    SUB_FIBER_JOURNEY,
    SubFiberAudience,
    SubMarketingPolicy,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lead-id", required=True, type=UUID)
    parser.add_argument("--campaign-id", required=True, type=UUID)
    parser.add_argument("--revision-number", required=True, type=int)
    args = parser.parse_args()
    with db_session_adapter.read_session() as db:
        result = review_fiber_follow_up(
            source=SubFiberAudience(db),
            policy=SubMarketingPolicy(db),
            journey=SUB_FIBER_JOURNEY,
            query=FiberReviewQuery(
                lead_id=args.lead_id,
                campaign_id=args.campaign_id,
                revision_number=args.revision_number,
            ),
        )
    if isinstance(result, FiberReviewReason):
        print(json.dumps({"preflight": "blocked", "reason": result.value}))
        return 1
    print(
        json.dumps(
            {
                "preflight": "candidate",
                "steps": [step.as_dict() for step in result.steps],
                "delivery_authorized": False,
            }
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
