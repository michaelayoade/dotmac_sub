"""The projection owner alone translates its existing per-target statistics."""

from unittest.mock import Mock, patch
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.services import radius_population as radius


@pytest.mark.parametrize(
    "mode,test_access,selected,rate,accepted",
    [
        ("active", False, True, "20M/20M", True),
        ("active", True, True, "20M/20M", False),
        ("active", None, True, "20M/20M", False),
        ("active", False, False, "20M/20M", False),
        ("active", False, True, None, False),
        ("reject", False, True, "20M/20M", False),
        ("captive", False, True, "20M/20M", False),
    ],
)
def test_only_normal_active_projection_supplies_rate_evidence(
    mode: str,
    test_access: bool | None,
    selected: bool,
    rate: str | None,
    accepted: bool,
) -> None:
    db = Mock(spec=Session)
    sub_id = uuid4()
    stats = {
        "projection_complete": True,
        "projection_plan": {
            "line": {
                "mode": mode,
                "test_access": test_access,
                "subscription_id": str(sub_id) if selected else "invalid",
                "rate": rate,
            }
        },
    }
    with patch.object(radius, "populate", return_value=stats) as populate:
        result = radius.project_login_rate(
            db=db, command=radius.ProjectLoginRate(username="line")
        )
    populate.assert_called_once_with(
        dry_run=False,
        only_usernames={"line"},
        source_db=db,
        include_projection_plan=True,
    )
    if accepted:
        assert result == radius.ProjectedActiveRate("line", sub_id, "20M/20M")
    else:
        assert result is None


def test_incomplete_projection_cannot_supply_evidence() -> None:
    with (
        patch.object(radius, "populate", return_value={"projection_complete": False}),
        pytest.raises(radius.RadiusProjectionUnbuildable),
    ):
        radius.project_login_rate(
            db=Mock(spec=Session), command=radius.ProjectLoginRate(username="line")
        )


def test_empty_login_cannot_trigger_unscoped_projection() -> None:
    with pytest.raises(ValueError, match="login"):
        radius.ProjectLoginRate(username="  ")
