"""Clock boundaries and the single rate owner's scheduled plan projection."""

from datetime import UTC, date, datetime, time
from unittest import TestCase
from uuid import uuid4

from pydantic import ValidationError

from app.services.speed_schedule import SpeedSchedule, adjusted_mbps

MONDAY = SpeedSchedule(
    name="Night Boost",
    method="multiply",
    download=2,
    upload=3,
    start=time(22),
    end=time(5),
    timezone="Africa/Lagos",
    days=(0,),
    valid_until=date(2026, 12, 14),
)
START = datetime(2026, 12, 14, 21, tzinfo=UTC)


class TestSpeedSchedule(TestCase):
    def test_overnight_start_day_expiry_and_boundaries(self) -> None:
        rule = SpeedSchedule.model_validate(MONDAY.model_dump(mode="json"))
        self.assertFalse(rule.active_at(START.replace(hour=20, minute=59)))
        self.assertTrue(rule.active_at(START))
        self.assertTrue(rule.active_at(START.replace(day=15, hour=3, minute=59)))
        self.assertFalse(rule.active_at(START.replace(day=15, hour=4)))
        self.assertFalse(rule.active_at(START.replace(day=21)))
        self.assertFalse(rule.active_at(START.replace(day=8)))
        self.assertFalse(rule.model_copy(update={"enabled": False}).active_at(START))

    def test_same_day(self) -> None:
        rule = MONDAY.model_copy(update={"start": time(8), "end": time(17)})
        self.assertTrue(rule.active_at(START.replace(hour=7)))
        self.assertFalse(rule.active_at(START.replace(hour=16)))
        self.assertFalse(rule.active_at(START.replace(hour=6)))

    def test_adjustments(self) -> None:
        for method, amount, expected in [
            ("multiply", 2, 20),
            ("percent", 50, 15),
            ("add", 1.5, 11.5),
            ("fixed", 40, 40),
        ]:
            self.assertEqual(adjusted_mbps(10, amount, method), expected)

    def test_bad_inputs(self) -> None:
        for change in [
            {"days": []},
            {"days": [7]},
            {"days": [1, 1]},
            {"start": time(5)},
            {"timezone": "Unknown/Zone"},
            {"upload": 0.5},
            {"download": float("inf")},
            {"download": 1e100},
        ]:
            with self.assertRaises(ValidationError):
                SpeedSchedule.model_validate({**MONDAY.model_dump(), **change})


class TestScheduledRate(TestCase):
    def test_ordinary_offer_and_safe_fallbacks(self) -> None:
        from app.models.catalog import CatalogOffer, Subscription, SubscriptionStatus
        from app.services.access_rate_profile import RateContext, derive

        offer = CatalogOffer(
            id=uuid4(),
            speed_schedule=MONDAY.model_dump(mode="json"),
            speed_download_mbps=10,
            speed_upload_mbps=10,
        )
        sub = Subscription(
            id=uuid4(), status=SubscriptionStatus.active, offer=offer, offer_id=offer.id
        )
        ctx = RateContext()
        self.assertEqual(derive(ctx, sub, None, now=START).rate_limit, "30M/20M")
        sub.status = SubscriptionStatus.suspended
        self.assertEqual(derive(ctx, sub, None, now=START).rate_limit, "10M/10M")
        sub.status = SubscriptionStatus.active
        for change in [
            {"method": "fixed"},
            {"download": 1_000_000},
            {"timezone": "Unknown/Zone"},
        ]:
            offer.speed_schedule = {**MONDAY.model_dump(mode="json"), **change}
            self.assertEqual(derive(ctx, sub, None, now=START).rate_limit, "10M/10M")

    def test_plan_only_with_literal_and_fup(self) -> None:
        from app.models.catalog import (
            CatalogOffer,
            RadiusProfile,
            Subscription,
            SubscriptionStatus,
        )
        from app.models.fup_state import FupState
        from app.services.access_rate_profile import RateContext, derive

        tail = " 0/0 0/0 0/0 8 1M/2M"
        plan = RadiusProfile(id=uuid4(), mikrotik_rate_limit="2500k/10M" + tail)
        offer = CatalogOffer(id=uuid4(), speed_schedule=MONDAY.model_dump(mode="json"))
        sub = Subscription(
            id=uuid4(), status=SubscriptionStatus.active, offer=offer, offer_id=offer.id
        )
        ctx = RateContext(
            profiles={plan.id: plan}, links_by_offer={offer.id: [plan.id]}
        )
        self.assertEqual(
            derive(ctx, sub, None, now=START).rate_limit, "7500k/20M" + tail
        )
        self.assertEqual(
            derive(ctx, sub, None, now=START, include_schedule=False).rate_limit,
            plan.mikrotik_rate_limit,
        )
        self.assertEqual(
            derive(ctx, sub, None, now=START.replace(hour=12)).rate_limit,
            plan.mikrotik_rate_limit,
        )
        throttle = RadiusProfile(id=uuid4(), mikrotik_rate_limit="1M/1M")
        ctx.profiles[throttle.id] = throttle
        ctx.fup_by_subscription[sub.id] = FupState(
            id=uuid4(), throttle_profile_id=throttle.id
        )
        self.assertEqual(derive(ctx, sub, None, now=START).rate_limit, "1M/1M")
