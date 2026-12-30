"""The durable catalogue event requests reconciliation once per changed batch."""

from unittest.mock import create_autospec, patch

import pytest
from sqlalchemy.orm import Session

from app.services import queue_adapter
from app.services.control_relationships import event_execution_plan
from app.services.events.handlers.enforcement import (
    EnforcementHandler,
    EnforcementProjectionError,
)
from app.services.events.types import Event, EventType


def test_one_wakeup_including_disabled_policy_and_legacy_events() -> None:
    handler = EnforcementHandler()
    db = create_autospec(Session, instance=True)
    kind = EventType.catalog_speed_schedule_updated
    assert any(
        step.handler_name == "EnforcementHandler"
        for step in event_execution_plan(kind.value, [handler])
    )
    first = Event(event_type=kind, payload={"enabled": False, "wake": True})
    with patch.object(
        queue_adapter,
        "enqueue_task",
        return_value=queue_adapter.QueueDispatchResult(queued=True),
    ) as enqueue:
        handler.handle(db, first)
        for payload in ({"wake": False}, {}, {"wake": "true"}):
            handler.handle(db, Event(event_type=kind, payload=payload))
        enqueue.assert_called_once_with(
            task_name="app.tasks.radius.reconcile_speed_schedules",
            correlation_id=str(first.event_id),
            source=kind.value,
        )
    assert not db.mock_calls


def test_dispatch_failure_reaches_durable_retry() -> None:
    handler = EnforcementHandler()
    db = create_autospec(Session, instance=True)
    event = Event(
        event_type=EventType.catalog_speed_schedule_updated, payload={"wake": True}
    )
    with patch.object(
        queue_adapter,
        "enqueue_task",
        side_effect=[
            queue_adapter.QueueDispatchResult(queued=False),
            queue_adapter.QueueDispatchResult(queued=True),
        ],
    ) as enqueue:
        with pytest.raises(EnforcementProjectionError):
            handler.handle(db, event)
        handler.handle(db, event)
        assert enqueue.call_count == 2
