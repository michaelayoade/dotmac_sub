"""Bounded delivery exercise. Run pytest -s on this file for measured timings.

FUP_LOAD_TRANSITIONS sets the number of simultaneous starts and then ends
(default 40, maximum 2,000 each). FUP_LOAD_SLOTS sets one to four local FIFO slots
(default four, use one to model serial post-commit delivery). Each batch
includes twenty ordinary upgrades, evenly interleaved. Fixtures stand in for the
database and remote calls. This is neither a Celery nor a NAS capacity claim.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from math import ceil
from threading import Event as Gate
from time import perf_counter, sleep
from typing import cast
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.models.catalog import (
    AccessCredential,
    CatalogOffer,
    NasDevice,
    RadiusProfile,
    Subscription,
    SubscriptionStatus,
)
from app.models.fup import FupDirection
from app.models.fup_state import FupActionStatus, FupState
from app.models.usage import RadiusAccountingSession
from app.services import enforcement, event_store, radius, test_connection
from app.services.access_rate_profile import RateContext
from app.services.events.dispatcher import EventDispatcher
from app.services.events.handlers.enforcement import EnforcementHandler
from app.services.events.types import Event, EventType

START = datetime(2026, 6, 22, 21, tzinfo=UTC)
END = START + timedelta(hours=7)
ORDINARY = 20
REMOTE_SECONDS = 0.005


@dataclass
class _Delivery:
    event: Event
    context: RateContext
    db: Mock
    expected: str
    rates: list[str | None] = field(default_factory=list)
    projections: int = 0


def _fixture(*, transition: bool, now: datetime) -> _Delivery:
    offer = CatalogOffer(id=uuid4(), speed_upload_mbps=20, speed_download_mbps=20)
    sub = Subscription(
        id=uuid4(), offer=offer, offer_id=offer.id, status=SubscriptionStatus.active
    )
    credential = AccessCredential(id=uuid4(), username=str(sub.id))
    session = RadiusAccountingSession(
        id=uuid4(),
        subscription_id=sub.id,
        access_credential_id=credential.id,
        session_id=str(sub.id),
    )
    db = Mock()
    db.get.side_effect = lambda model, key: {
        Subscription: sub,
        AccessCredential: credential,
    }[model]
    query = db.query.return_value
    query.filter.return_value = query
    query.all.return_value = [session]
    event = Event(
        event_type=EventType.fup_runtime_state_changed
        if transition
        else EventType.subscription_upgraded,
        subscription_id=sub.id,
        payload={"transition": "boost_changed"} if transition else {},
    )
    context = RateContext(as_of=now)
    if transition and now == START:
        context.fup_by_subscription[sub.id] = FupState(
            id=uuid4(),
            subscription_id=sub.id,
            offer_id=offer.id,
            action_status=FupActionStatus.none,
            boost_rule_id=uuid4(),
            boost_percent=100,
            boost_direction=FupDirection.up_down,
            boost_until=END,
        )
    delivery = _Delivery(
        event, context, db, "40M/40M" if transition and now == START else "20M/20M"
    )
    db.delivery = delivery
    return delivery


def _project(db: Mock, subscription_id: str) -> radius.SubscriptionConnectivityOutcome:
    sleep(REMOTE_SECONDS)
    db.delivery.projections += 1
    return radius.SubscriptionConnectivityOutcome(
        subscription_id=subscription_id,
        disposition=radius.ConnectivityProjectionDisposition.projected,
    )


def _ack(
    db: Mock,
    nas_device: NasDevice,
    username: str | None,
    framed_ip: str | None,
    session_id: str | None,
    profile: RadiusProfile | None,
    rate_limit: str | None,
) -> bool:
    sleep(REMOTE_SECONDS)
    db.delivery.rates.append(rate_limit)
    return True


def _run(count: int, now: datetime, dispatcher: EventDispatcher, slots: int) -> None:
    jobs = [_fixture(transition=True, now=now) for _ in range(count)]
    for pos in range(1, ORDINARY + 1):
        jobs.insert(
            count * pos // ORDINARY + pos - 1, _fixture(transition=False, now=now)
        )
    gate = Gate()

    def deliver(job: _Delivery) -> tuple[float, float]:
        gate.wait()
        entered = perf_counter()
        dispatcher.dispatch(cast(Session, job.db), job.event)
        return entered, perf_counter()

    with ThreadPoolExecutor(max_workers=slots) as pool:
        futures = [pool.submit(deliver, job) for job in jobs]
        released = perf_counter()
        gate.set()
        timings = [future.result() for future in futures]

    ordinary = []
    for job, (_, finish) in zip(jobs, timings, strict=True):
        assert job.projections == 1
        assert job.rates == [job.expected]
        if job.event.event_type == EventType.subscription_upgraded:
            ordinary.append(finish - released)
    assert len(ordinary) == ORDINARY
    assert len(timings) == count + ORDINARY
    print(
        f"slots={slots} transitions={count} at={now.isoformat()} ordinary={ORDINARY} "
        f"initial_waiting={max(0, len(jobs) - slots)} "
        f"last_start_ms={(max(t[0] for t in timings) - released) * 1000:.1f} "
        f"drain_ms={(max(t[1] for t in timings) - released) * 1000:.1f} "
        f"ordinary_p95_ms={sorted(ordinary)[ceil(0.95 * len(ordinary)) - 1] * 1000:.1f}"
    )


def test_normal_upgrades_and_simultaneous_fup_delivery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    count = int(os.environ.get("FUP_LOAD_TRANSITIONS", "40"))
    slots = int(os.environ.get("FUP_LOAD_SLOTS", "4"))
    assert 1 <= slots <= 4
    assert 1 <= count <= 2000
    dispatcher = EventDispatcher()
    dispatcher.register_handler(EnforcementHandler())
    nas = NasDevice(id=uuid4())
    monkeypatch.setattr(event_store, "create_event_record", lambda db, event: None)
    monkeypatch.setattr(radius, "reconcile_subscription_connectivity", _project)
    monkeypatch.setattr(
        test_connection, "access_for_subscription", lambda db, key: None
    )
    monkeypatch.setattr(RateContext, "load", lambda db, ids: db.delivery.context)
    monkeypatch.setattr(enforcement, "_resolve_nas_device", lambda db, session: nas)
    monkeypatch.setattr(enforcement, "_send_coa_update", _ack)
    _run(0, START, dispatcher, slots)
    _run(count, START, dispatcher, slots)
    _run(count, END, dispatcher, slots)
