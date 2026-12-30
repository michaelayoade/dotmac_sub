"""Typed evidence for live rate changes from the existing RADIUS owner."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import SubscriptionStatus
from app.services import radius_population as radius
from app.services.test_connection_policy import TestConnectionAccess as Grant


def _item(name: str) -> radius.RadiusProjectionWorkItem:
    return radius.RadiusProjectionWorkItem(
        username=name,
        cleartext_password="",
        check_attrs=(),
        reply_attrs=(("Mikrotik-Rate-Limit", ":=", "20M/20M"),),
        blocked=False,
        status=SubscriptionStatus.active,
        mode="active",
        profile_group=None,
        subscription_id=str(uuid4()),
    )


def test_mixed_batch_retains_only_confirmed_ordinary_rates() -> None:
    sub_id = uuid4()
    now = datetime.now(UTC)
    grant = Grant(uuid4(), uuid4(), now, now + timedelta(minutes=15))
    work = (
        _item("unbuildable"),
        _item("ambiguous"),
        replace(_item("normal"), subscription_id=str(sub_id)),
        replace(_item("blocked"), blocked=True),
        replace(_item("pending"), status=SubscriptionStatus.pending),
        replace(_item("captive"), mode="captive"),
        replace(_item("reject"), mode="reject"),
        replace(_item("grant"), test_access=grant),
        replace(_item("missing-rate"), reply_attrs=()),
        replace(_item("invalid"), subscription_id="invalid"),
        replace(_item("missing"), subscription_id=None),
    )
    assert radius._active_rate_evidence(
        work, excluded={"unbuildable", "ambiguous"}
    ) == (radius.ProjectedActiveRate("normal", sub_id, "20M/20M"),)


def test_one_scoped_projection_per_batch() -> None:
    db = Mock(spec=Session)
    command = radius.ProjectLoginRates(usernames=frozenset({"line", "missing"}))
    receipt = radius.ProjectedActiveRate("line", uuid4(), "20M/20M")

    def write(
        *,
        dry_run: bool,
        only_usernames: set[str],
        source_db: Session,
        _active_rates: list[radius.ProjectedActiveRate],
    ) -> None:
        assert not dry_run
        assert only_usernames == {"line", "missing"}
        assert source_db is db
        _active_rates.append(receipt)

    with patch.object(radius, "populate", side_effect=write) as populate:
        assert radius.project_login_rates(db=db, command=command) == (receipt,)
        populate.assert_called_once()


def test_target_failure_blocks_entire_batch() -> None:
    failure = radius.RadiusProjectionIncomplete(
        [{"target_name": "primary", "ok": True}, {"target_name": "other", "ok": False}]
    )
    with (
        patch.object(radius, "populate", side_effect=failure),
        pytest.raises(radius.RadiusProjectionIncomplete),
    ):
        radius.project_login_rates(
            db=Mock(spec=Session),
            command=radius.ProjectLoginRates(usernames=frozenset({"line", "other"})),
        )


@pytest.mark.parametrize("names", [frozenset(), frozenset({"line", "  "})])
def test_empty_login_cannot_trigger_unscoped_projection(names: frozenset[str]) -> None:
    with pytest.raises(ValueError, match="login"):
        radius.ProjectLoginRates(usernames=names)
