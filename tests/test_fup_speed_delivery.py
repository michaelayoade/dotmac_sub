"""Exercise retries through the actual dispatcher and session delivery path."""

from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import uuid4

import pytest

from app.models.catalog import Subscription, SubscriptionStatus
from app.services import enforcement, event_store, test_connection
from app.services.events.dispatcher import EventDispatcher
from app.services.events.handlers.enforcement import EnforcementHandler, radius_service
from app.services.events.types import Event, EventType


@pytest.mark.parametrize(
    "failure", ["router", "partial", "missing_nas", "no_rate", "offline", "fallback"]
)
def test_speed_transition_delivery(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    db = MagicMock()
    sub = Subscription(id=uuid4(), status=SubscriptionStatus.active)
    db.get.side_effect = lambda model, key: (
        sub if model is Subscription else SimpleNamespace(username="test")
    )
    sessions = [
        SimpleNamespace(id=uuid4(), session_id=str(i), access_credential_id=uuid4())
        for i in range(2 if failure == "partial" else 1)
    ]
    if failure == "offline":
        sessions.clear()
    db.query.return_value.filter.return_value.filter.return_value.filter.return_value.all.return_value = sessions
    monkeypatch.setattr(test_connection, "access_for_subscription", lambda *_: None)
    projection = Mock(return_value=SimpleNamespace(ok=True))
    monkeypatch.setattr(
        radius_service, "reconcile_subscription_connectivity", projection
    )
    rate = SimpleNamespace(
        profile=None, rate_limit=None if failure == "no_rate" else "40M/40M"
    )
    monkeypatch.setattr(
        enforcement.access_rate_profile,
        "resolve_effective_rate",
        Mock(return_value=rate),
    )
    nas = Mock(return_value=None if failure == "missing_nas" else Mock())
    monkeypatch.setattr(enforcement, "_resolve_nas_device", nas)
    update = Mock(side_effect=[True, False] if failure == "partial" else [False])
    monkeypatch.setattr(enforcement, "_send_coa_update", update)
    monkeypatch.setattr(
        enforcement,
        "_send_coa_disconnect",
        Mock(return_value=SimpleNamespace(terminal=failure == "fallback")),
    )
    monkeypatch.setattr(
        enforcement, "_api_kick_outcome", Mock(return_value=(False, Mock()))
    )
    monkeypatch.setattr(
        enforcement, "_disconnect_mikrotik_session", Mock(return_value=False)
    )
    monkeypatch.setattr(enforcement, "_ssh_kick_possible", Mock(return_value=False))
    monkeypatch.setattr(enforcement, "_ssh_kick_outcome", Mock())
    monkeypatch.setattr(enforcement, "_record_enforcement_application", Mock())
    for name in ("record_handler_attempt", "mark_retry_started"):
        monkeypatch.setattr(event_store, name, Mock())
    completed = Mock()
    monkeypatch.setattr(event_store, "mark_event_completed", completed)
    event = Event(
        event_type=EventType.fup_runtime_state_changed,
        subscription_id=sub.id,
        payload={"transition": "boost_changed"},
    )
    record = SimpleNamespace(
        id=uuid4(),
        event_id=event.event_id,
        event_type=event.event_type.value,
        payload=event.payload,
        subscription_id=sub.id,
        retry_count=0,
        actor=None,
        subscriber_id=None,
        account_id=None,
        invoice_id=None,
        service_order_id=None,
    )
    dispatcher = EventDispatcher()
    dispatcher.register_handler(EnforcementHandler())
    dispatcher.dispatch(db, event, event_record=record)
    record.failed_handlers = completed.call_args.args[2]
    if failure in {"offline", "fallback"}:
        assert record.failed_handlers == []
        assert update.call_count == len(sessions)
        return
    (failure_row,) = record.failed_handlers
    assert failure_row["retryable"] == "True"
    assert (
        "Updated 1 of 2" if failure == "partial" else "Updated 0 of 1"
    ) in failure_row["error"]

    # An increase expired while the router was unavailable. Replay must send
    # today's normal rate even if the original event requested an increase.
    rate.rate_limit = "20M/20M"
    nas.return_value = Mock()
    update.reset_mock(side_effect=True)
    update.return_value = True
    assert dispatcher.retry_event(db, record)
    assert completed.call_args.args[2] == []
    assert projection.call_count == 2
    assert update.call_count == len(sessions)
    assert all(call.args[-1] == "20M/20M" for call in update.call_args_list)
