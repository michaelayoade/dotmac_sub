"""Exercise the existing Celery adapter without a broker or a live router."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from sqlalchemy.orm import Session

from app.services import speed_schedule_wakeup
from app.services import speed_schedule_worker as worker
from app.services.radius_population import ProjectedActiveRate
from app.tasks import radius


def test_boundary_dispatch_and_failure_isolation() -> None:
    db = Mock(spec=Session)
    adapter = Mock(
        read_session=lambda: nullcontext(db),
        owner_command_session=lambda: nullcontext(db),
    )
    first, second, third = uuid4(), uuid4(), uuid4()
    receipt = ProjectedActiveRate("last", third, "20M/20M")
    now = datetime.now(UTC)
    boundary = now + timedelta(minutes=5)
    retry = now + timedelta(minutes=1)
    with (
        patch.object(
            radius, "postgres_session_advisory_lock", return_value=nullcontext(True)
        ),
        patch.object(radius, "db_session_adapter", adapter),
        patch.object(worker, "PAGE_SIZE", 2),
        patch.object(
            worker, "plan_sweep", return_value=worker.Sweep(now, {uuid4(): "v"}, False)
        ) as plan,
        patch.object(
            worker, "pending_subscriptions", side_effect=[(first, second), (third,)]
        ) as pages,
        patch.object(worker, "prepare_page", side_effect=[(first, second), (third,)]),
        patch.object(worker, "finish_idle_page", return_value=frozenset()),
        patch.object(
            worker, "project_page", side_effect=[RuntimeError(), (receipt,)]
        ) as project,
        patch.object(
            worker,
            "reconcile_speed_schedule",
            side_effect=[
                worker.Outcome.retry,
                worker.Outcome.retry,
                worker.Outcome.applied,
            ],
        ) as apply,
        patch.object(worker, "next_retry", return_value=retry),
        patch.object(speed_schedule_wakeup, "next_speed_wakeup", return_value=boundary),
        patch.object(radius, "_wake_speed_worker") as wake,
    ):
        assert radius.reconcile_speed_schedules.run() == {"candidates": 3, "failed": 2}
        plan.assert_called_once()
        assert pages.call_args_list[1].kwargs["after"] == second
        assert project.call_count == 2
        assert [call.kwargs["projected"] for call in apply.call_args_list] == [
            None,
            None,
            receipt,
        ]
        assert [call.args[0] for call in wake.call_args_list] == [boundary, retry]
        assert wake.call_args_list[1].kwargs["retry_only"]


def test_overlap_defers_instead_of_losing_a_transition() -> None:
    with (
        patch.object(
            radius, "postgres_session_advisory_lock", return_value=nullcontext(False)
        ),
        patch.object(radius, "_wake_speed_worker") as wake,
    ):
        assert radius.reconcile_speed_schedules.run() == {"overlap": 1}
        wake.assert_called_once()


def test_failed_preparation_cannot_reach_either_network_writer() -> None:
    db = Mock(spec=Session)
    adapter = Mock(
        read_session=lambda: nullcontext(db),
        owner_command_session=lambda: nullcontext(db),
    )
    with (
        patch.object(
            radius, "postgres_session_advisory_lock", return_value=nullcontext(True)
        ),
        patch.object(radius, "db_session_adapter", adapter),
        patch.object(
            worker, "plan_sweep", return_value=worker.Sweep(datetime.now(UTC), {}, True)
        ),
        patch.object(worker, "pending_subscriptions", side_effect=[(uuid4(),), ()]),
        patch.object(worker, "prepare_page", side_effect=RuntimeError("commit failed")),
        patch.object(worker, "project_page") as project,
        patch.object(worker, "reconcile_speed_schedule") as apply,
        patch.object(worker, "next_retry", return_value=None),
    ):
        assert radius.reconcile_speed_schedules.run(retry_only=True) == {
            "candidates": 1,
            "failed": 1,
        }
        project.assert_not_called()
        apply.assert_not_called()
