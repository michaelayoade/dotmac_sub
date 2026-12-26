"""Fast unit behavior evidence, not deployed-schema or concurrency acceptance."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models.billing import AccountAdjustment, CreditNote, Invoice, LedgerEntry
from app.models.catalog import (
    BillingMode,
    CatalogOffer,
    OfferStatus,
    RegionZone,
    ServiceType,
    Subscription,
)
from app.models.network import NetworkZone
from app.models.network_monitoring import PopSite
from app.models.subscriber import Subscriber
from app.models.subscription_change import (
    SubscriptionChangeRequest,
    SubscriptionChangeStatus,
)
from app.services import customer_portal_flow_changes as flow
from app.services.plan_change_policy import (
    PlanChangePolicyQuery,
    PlanChangePolicyRejected,
    PlanChangeViolationCode,
    resolve_plan_change_policy,
)
from app.services.subscription_lifecycle import (
    SubscriptionCommandKind,
    SubscriptionCommandOutcomeStatus,
    SubscriptionLifecycleCommand,
    preview_subscription_command,
)
from app.services.subscription_lifecycle_commands import (
    confirm_subscription_service_change,
)
from tests.test_customer_plan_change_prepaid import (
    _add_overdue_invoice,
    _freeze_subscription_now,
    _make_offer,
    _make_subscription,
)


@dataclass(frozen=True)
class PolicyCase:
    subscription: Subscription
    current: CatalogOffer
    target: CatalogOffer
    now: datetime

    @property
    def command(self) -> SubscriptionLifecycleCommand:
        return SubscriptionLifecycleCommand(
            subscription_id=str(self.subscription.id),
            kind=SubscriptionCommandKind.change_plan,
            source="test:policy_rejection",
            target_offer_id=str(self.target.id),
            effective_at=self.now,
            idempotency_key=f"policy-{uuid4()}",
        )


@pytest.fixture
def policy_case(db_session: Session, subscriber: Subscriber, monkeypatch) -> PolicyCase:
    now = datetime(2026, 5, 16, 12, tzinfo=UTC)
    _freeze_subscription_now(monkeypatch, now)
    current = _make_offer(
        db_session,
        name="Policy Current",
        amount=Decimal("100"),
        plan_family="unlimited",
        billing_mode=BillingMode.postpaid,
    )
    target = _make_offer(
        db_session,
        name="Policy Target",
        amount=Decimal("200"),
        plan_family="unlimited",
        billing_mode=BillingMode.postpaid,
    )
    subscription = _make_subscription(
        db_session,
        subscriber,
        current,
        start_at=datetime(2026, 5, 1, tzinfo=UTC),
        next_billing_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    return PolicyCase(subscription, current, target, now)


def _block(db: Session, case: PolicyCase, rule: str, monkeypatch) -> UUID:
    target_id = case.target.id
    if rule == "treatment":
        monkeypatch.setattr(
            "app.services.subscription_billing_treatments.subscription_has_open_billing_treatment",
            lambda *_args: True,
        )
    elif rule == "missing":
        target_id = uuid4()
    elif rule == "inactive":
        case.target.is_active = False
    elif rule == "archived":
        case.target.status = OfferStatus.archived
    elif rule == "service_class":
        case.target.service_type = ServiceType.business
    elif rule == "billing_mode":
        case.target.billing_mode = BillingMode.prepaid
    elif rule == "region":
        offer_zone = RegionZone(name="Other offer region")
        network_zone = NetworkZone(name="Current service region")
        db.add_all([offer_zone, network_zone])
        db.flush()
        pop = PopSite(name="Current service site", zone_id=network_zone.id)
        db.add(pop)
        db.flush()
        case.target.region_zone_id = offer_zone.id
        case.subscription.subscriber.pop_site_id = pop.id
    elif rule == "outstanding":
        db.add(
            SubscriptionChangeRequest(
                subscription_id=case.subscription.id,
                current_offer_id=case.current.id,
                requested_offer_id=case.target.id,
                effective_date=case.now.date() + timedelta(days=1),
                status=SubscriptionChangeStatus.pending,
            )
        )
    else:
        raise AssertionError(rule)
    db.flush()
    return target_id


def _money_counts(db: Session) -> tuple[int, ...]:
    return tuple(
        db.query(model).count()
        for model in (
            Invoice,
            LedgerEntry,
            AccountAdjustment,
            CreditNote,
            SubscriptionChangeRequest,
        )
    )


@pytest.mark.parametrize(
    ("rule", "code"),
    [
        ("treatment", PlanChangeViolationCode.billing_treatment),
        ("missing", PlanChangeViolationCode.missing_offer),
        ("inactive", PlanChangeViolationCode.inactive_offer),
        ("archived", PlanChangeViolationCode.inactive_offer),
        ("service_class", PlanChangeViolationCode.service_class),
        ("billing_mode", PlanChangeViolationCode.billing_mode),
        ("region", PlanChangeViolationCode.region),
        ("outstanding", PlanChangeViolationCode.outstanding_request),
    ],
)
def test_specific_policy_survives_preview_and_submit_without_mutation(
    db_session: Session,
    policy_case: PolicyCase,
    monkeypatch,
    rule: str,
    code: PlanChangeViolationCode,
) -> None:
    case = policy_case
    target_id = _block(db_session, case, rule, monkeypatch)
    command = replace(case.command, target_offer_id=str(target_id))
    before = _money_counts(db_session)
    preview = preview_subscription_command(db_session, command, now=case.now)
    assert not preview.eligible
    assert code in tuple(v.code for v in preview.policy_violations)
    command = replace(command, expected_head=preview.current.head)
    outcome = confirm_subscription_service_change(db_session, command, now=case.now)
    assert outcome.status is SubscriptionCommandOutcomeStatus.rejected
    assert outcome.policy_violations == preview.policy_violations
    assert outcome.error_code == preview.policy_violations[0].code.value
    assert outcome.message == preview.policy_violations[0].message
    with pytest.raises(PlanChangePolicyRejected) as caught:
        flow.confirm_service_change(
            db=db_session,
            customer={"account_id": str(case.subscription.subscriber_id)},
            subscription_id=str(case.subscription.id),
            offer_id=str(target_id),
            preview_fingerprint="reviewed-before-policy-change",
            preview_effective_at=case.now,
            idempotency_key=f"reject-{uuid4()}",
            confirmation_origin="test",
        )
    assert code in tuple(v.code for v in caught.value.violations)
    db_session.refresh(case.subscription)
    assert case.subscription.offer_id == case.current.id
    assert case.subscription.next_billing_at.replace(tzinfo=UTC) == datetime(
        2026, 6, 1, tzinfo=UTC
    )
    assert _money_counts(db_session) == before


def test_all_applicable_reasons_have_deterministic_order(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    for rule in (
        "outstanding",
        "region",
        "billing_mode",
        "service_class",
        "inactive",
        "treatment",
    ):
        _block(db_session, policy_case, rule, monkeypatch)
    query = PlanChangePolicyQuery(
        policy_case.subscription.id,
        policy_case.target.id,
        policy_case.now,
        self_service=True,
        include_outstanding_request=True,
    )
    first = resolve_plan_change_policy(db_session, query)
    assert first == resolve_plan_change_policy(db_session, query)
    assert tuple(v.code for v in first.violations) == (
        PlanChangeViolationCode.billing_treatment,
        PlanChangeViolationCode.inactive_offer,
        PlanChangeViolationCode.service_class,
        PlanChangeViolationCode.billing_mode,
        PlanChangeViolationCode.region,
        PlanChangeViolationCode.outstanding_request,
    )
    assert all(v.message and v.next_action for v in first.violations)


def test_treatment_added_after_review_is_explained_and_selection_survives(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    case = policy_case
    customer = {"account_id": str(case.subscription.subscriber_id)}
    quote = flow.get_plan_change_quote(
        db_session, customer, str(case.subscription.id), str(case.target.id)
    )
    assert quote and not quote["policy_violations"]
    before = _money_counts(db_session)
    _block(db_session, case, "treatment", monkeypatch)
    with pytest.raises(PlanChangePolicyRejected) as caught:
        flow.confirm_service_change(
            db=db_session,
            customer=customer,
            subscription_id=str(case.subscription.id),
            offer_id=str(case.target.id),
            preview_fingerprint=str(quote["preview_fingerprint"]),
            preview_effective_at=datetime.fromisoformat(
                str(quote["preview_effective_at"])
            ),
            idempotency_key=f"changed-{uuid4()}",
            confirmation_origin="test",
        )
    assert caught.value.code is PlanChangeViolationCode.billing_treatment
    assert (
        caught.value.message
        == "This service has a sponsored billing arrangement. Contact support to review it before changing plans."
    )
    # The condition changes again before the failure page is projected.
    monkeypatch.setattr(
        "app.services.subscription_billing_treatments.subscription_has_open_billing_treatment",
        lambda *_args: False,
    )
    case.target.status = OfferStatus.archived
    db_session.flush()
    page = flow.get_change_plan_error_context(
        db_session,
        str(case.subscription.id),
        account_id=case.subscription.subscriber_id,
        selected_offer_id=str(case.target.id),
    )
    assert page["selected_offer_id"] == str(case.target.id)
    assert page["selected_offer_name"] == case.target.name
    assert page["selected_offer_unavailable"]
    assert (
        page["policy_violations"][0]["code"]
        == PlanChangeViolationCode.inactive_offer.value
    )
    assert not page["refreshed_quote"]["can_apply_immediately"]
    assert _money_counts(db_session) == before
    assert case.subscription.offer_id == case.current.id


@pytest.mark.parametrize(
    "reason",
    [
        "insufficient_prepaid_funding",
        "catalog_currency_mismatch",
        "collection_blocking_balance",
        "financial_position_unavailable",
    ],
)
def test_financial_preview_and_submit_share_actionable_reason(
    db_session: Session,
    policy_case: PolicyCase,
    subscriber: Subscriber,
    monkeypatch,
    reason: str,
) -> None:
    case = policy_case
    case.current.billing_mode = case.target.billing_mode = (
        case.subscription.billing_mode
    ) = BillingMode.prepaid
    if reason == "catalog_currency_mismatch":
        case.target.prices[0].currency = "USD"
    elif reason == "collection_blocking_balance":
        _add_overdue_invoice(db_session, subscriber, Decimal("5000"))
    elif reason == "financial_position_unavailable":
        from app.services.prepaid_funding_reconstruction import (
            PrepaidFundingBaselineMissingError,
        )

        def unavailable(*_args, **_kwargs):
            raise PrepaidFundingBaselineMissingError(
                "private evidence must not be displayed"
            )

        monkeypatch.setattr(
            "app.services.prepaid_plan_changes.get_customer_financial_position",
            unavailable,
        )
        monkeypatch.setattr(flow, "_customer_financial_position", unavailable)
    db_session.flush()
    before = _money_counts(db_session)
    customer = {"account_id": str(subscriber.id)}
    quote = flow.get_plan_change_quote(
        db_session, customer, str(case.subscription.id), str(case.target.id)
    )
    assert quote and reason in [v["code"] for v in quote["policy_violations"]]
    if reason == "collection_blocking_balance":
        assert "insufficient_prepaid_funding" in [
            v["code"] for v in quote["policy_violations"]
        ]
    if reason == "financial_position_unavailable":
        assert quote["required_amount"] is None
        assert quote["prepaid_funding_before"] is None
    assert not quote["can_apply_immediately"]
    with pytest.raises(PlanChangePolicyRejected) as caught:
        flow.confirm_service_change(
            db=db_session,
            customer=customer,
            subscription_id=str(case.subscription.id),
            offer_id=str(case.target.id),
            preview_fingerprint=str(quote["preview_fingerprint"]),
            preview_effective_at=case.now,
            idempotency_key=f"financial-{uuid4()}",
            confirmation_origin="test",
        )
    assert reason in [v.code.value for v in caught.value.violations]
    assert all(v.message and v.next_action for v in caught.value.violations)
    assert "private evidence" not in str(caught.value)
    assert case.subscription.offer_id == case.current.id
    assert _money_counts(db_session) == before


@pytest.mark.parametrize("surface", ["me", "reseller"])
def test_api_submit_maps_owner_violation_without_stringifying(
    surface: str, monkeypatch
) -> None:
    from app.api import me, reseller
    from app.schemas.catalog import PlanChangeSubmitRequest
    from app.services.plan_change_policy import plan_change_violation

    account_id, subscription_id = uuid4(), uuid4()
    error = PlanChangePolicyRejected(
        (plan_change_violation(PlanChangeViolationCode.billing_treatment),)
    )
    adapter = me if surface == "me" else reseller
    monkeypatch.setattr(
        adapter.customer_changes, "confirm_service_change", Mock(side_effect=error)
    )
    payload = PlanChangeSubmitRequest(
        offer_id=uuid4(),
        preview_fingerprint="x" * 64,
        preview_effective_at=datetime.now(UTC),
        idempotency_key="policy-api",
    )
    db = Mock(spec=Session)
    if surface == "me":
        monkeypatch.setattr(
            me, "_customer", lambda *_args: {"account_id": str(account_id)}
        )
        monkeypatch.setattr(
            me, "require_customer_account_id", lambda *_args: account_id
        )
        monkeypatch.setattr(
            me.catalog_service.subscriptions,
            "get",
            lambda **_kwargs: Mock(subscriber_id=account_id),
        )
        call = lambda: me.my_plan_change_submit(
            str(subscription_id), payload, db=db, principal={}
        )
    else:
        monkeypatch.setattr(
            reseller,
            "_managed_customer",
            lambda *_args: (None, {"account_id": str(account_id)}),
        )
        call = lambda: reseller.reseller_service_change_submit(
            str(account_id), str(subscription_id), payload, db=db, principal={}
        )
    with pytest.raises(HTTPException) as caught:
        call()
    assert caught.value.status_code == 409
    assert caught.value.detail == {
        **error.violations[0].as_dict(),
        "violations": [error.violations[0].as_dict()],
        "details": {
            "next_action": error.next_action,
            "violations": [error.violations[0].as_dict()],
        },
    }


@pytest.mark.parametrize(
    ("rule", "code"),
    [
        ("visibility", PlanChangeViolationCode.portal_visibility),
        ("price", PlanChangeViolationCode.recurring_price),
        ("family", PlanChangeViolationCode.plan_family),
        ("allow_list", PlanChangeViolationCode.allowed_target),
    ],
)
def test_self_service_catalog_rejections_are_specific(
    db_session: Session,
    policy_case: PolicyCase,
    rule: str,
    code: PlanChangeViolationCode,
) -> None:
    case = policy_case
    if rule == "visibility":
        case.target.show_on_customer_portal = False
    elif rule == "price":
        case.target.prices[0].amount = Decimal("0")
    elif rule == "family":
        case.target.plan_family = "different-family"
    else:
        case.current.allowed_change_plan_ids = str(uuid4())
    db_session.flush()
    customer = {"account_id": str(case.subscription.subscriber_id)}
    quote = flow.get_plan_change_quote(
        db_session, customer, str(case.subscription.id), str(case.target.id)
    )
    assert quote and code.value in [v["code"] for v in quote["policy_violations"]]
    assert quote["required_amount"] is None
    assert case.target.id not in {
        offer.id
        for offer in flow._available_change_plan_offers(db_session, case.subscription)
    }
    with pytest.raises(PlanChangePolicyRejected) as caught:
        flow.confirm_service_change(
            db=db_session,
            customer=customer,
            subscription_id=str(case.subscription.id),
            offer_id=str(case.target.id),
            preview_fingerprint="previous-preview",
            preview_effective_at=case.now,
            idempotency_key=f"catalog-{uuid4()}",
            confirmation_origin="test",
        )
    assert code in [v.code for v in caught.value.violations]
    assert case.subscription.offer_id == case.current.id


def test_common_api_envelope_retains_next_action_and_all_reasons() -> None:
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.errors import register_error_handlers
    from app.plan_change_policy_http import plan_change_policy_http_error
    from app.services.plan_change_policy import plan_change_violation

    error = PlanChangePolicyRejected(
        (
            plan_change_violation(PlanChangeViolationCode.billing_treatment),
            plan_change_violation(PlanChangeViolationCode.inactive_offer),
        )
    )
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/api/policy/http")
    def http_error():
        raise plan_change_policy_http_error(error)

    @app.get("/api/policy/domain")
    def domain_error():
        raise error

    for path in ("/api/policy/http", "/api/policy/domain"):
        response = TestClient(app).get(path)
        assert response.status_code == 409
        payload = response.json()
        assert payload["code"] == error.code.value
        assert payload["message"] == error.message
        assert payload["details"]["next_action"] == error.next_action
        assert payload["details"]["violations"] == [
            v.as_dict() for v in error.violations
        ]


@pytest.mark.parametrize("scope", [None, UUID("00000000-0000-0000-0000-000000000099")])
def test_failure_page_never_uses_subscription_owner_as_requester_scope(
    db_session: Session, policy_case: PolicyCase, scope: UUID | None
) -> None:
    case = policy_case
    assert (
        flow.get_change_plan_error_context(
            db_session,
            str(case.subscription.id),
            account_id=scope,
            selected_offer_id=str(case.target.id),
        )
        is None
    )


def test_invalid_address_rejection_refreshes_selection_without_repeating_failure(
    db_session: Session, policy_case: PolicyCase
) -> None:
    case = policy_case
    target_address_id = str(uuid4())
    customer = {"account_id": str(case.subscription.subscriber_id)}
    before = _money_counts(db_session)
    quote = flow.get_plan_change_quote(
        db_session,
        customer,
        str(case.subscription.id),
        str(case.target.id),
        target_service_address_id=target_address_id,
    )
    assert (
        quote["policy_violations"][0]["code"] == PlanChangeViolationCode.address.value
    )
    with pytest.raises(PlanChangePolicyRejected):
        flow.confirm_service_change(
            db=db_session,
            customer=customer,
            subscription_id=str(case.subscription.id),
            offer_id=str(case.target.id),
            target_service_address_id=target_address_id,
            preview_fingerprint="x" * 64,
            preview_effective_at=case.now,
            idempotency_key=f"address-{uuid4()}",
            confirmation_origin="test",
        )
    page = flow.get_change_plan_error_context(
        db_session,
        str(case.subscription.id),
        account_id=case.subscription.subscriber_id,
        selected_offer_id=str(case.target.id),
        target_service_address_id=target_address_id,
    )
    assert page["selected_offer_id"] == str(case.target.id)
    assert page["current_service_address_id"] == (
        str(case.subscription.service_address_id)
        if case.subscription.service_address_id
        else None
    )
    assert page["selected_service_address_id"] == target_address_id
    assert page["policy_violations"][0]["code"] == PlanChangeViolationCode.address.value
    assert _money_counts(db_session) == before
    assert case.subscription.offer_id == case.current.id


def test_treatment_policy_does_not_add_a_block_to_admin_address_only_changes(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    case = policy_case
    _block(db_session, case, "treatment", monkeypatch)
    query = PlanChangePolicyQuery(case.subscription.id, case.current.id, case.now)
    assert resolve_plan_change_policy(db_session, query).allowed
    # Portal catalog exposure retains its existing open-treatment restriction.
    assert not resolve_plan_change_policy(
        db_session, replace(query, self_service=True)
    ).allowed


def test_unpriced_self_service_offer_is_not_sent_to_the_pricing_owner(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    case = policy_case
    case.target.prices[0].amount = Decimal("0")
    db_session.flush()
    pricing = Mock(side_effect=AssertionError("An ineligible price must not be quoted"))
    monkeypatch.setattr(
        "app.services.prepaid_plan_changes.resolve_prepaid_plan_change", pricing
    )
    quote = flow.get_plan_change_quote(
        db_session,
        {"account_id": str(case.subscription.subscriber_id)},
        str(case.subscription.id),
        str(case.target.id),
    )
    assert (
        quote["policy_violations"][0]["code"]
        == PlanChangeViolationCode.recurring_price.value
    )
    assert quote["required_amount"] is None
    pricing.assert_not_called()


def _freeze_admin_clock(monkeypatch, now: datetime) -> None:
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)

    monkeypatch.setattr("app.services.subscription_lifecycle.datetime", FrozenDateTime)
    monkeypatch.setattr(
        "app.services.subscription_lifecycle_commands.datetime", FrozenDateTime
    )


def _admin_preview(db: Session, case: PolicyCase, surface: str, target_id: UUID):
    from app.services import web_catalog_subscription_workflows as admin
    from app.services.subscription_lifecycle import SubscriptionEffectiveTiming

    kwargs = {
        "kind": SubscriptionCommandKind.change_plan,
        "target_offer_id": str(target_id),
        "actor_id": "test-operator",
        "effective_timing": SubscriptionEffectiveTiming.next_cycle,
    }
    if surface == "single":
        payload, status = admin.preview_lifecycle_command_response(
            db, subscription_id=str(case.subscription.id), **kwargs
        )
    else:
        payload, status = admin.preview_bulk_lifecycle_response(
            db, subscription_ids=str(case.subscription.id), **kwargs
        )
    assert status == 200
    return payload


def _admin_submit(
    db: Session, case: PolicyCase, surface: str, target_id: UUID, preview
):
    from app.services import web_catalog_subscription_workflows as admin
    from app.services.subscription_lifecycle import SubscriptionEffectiveTiming

    kwargs = {
        "kind": SubscriptionCommandKind.change_plan,
        "target_offer_id": str(target_id),
        "actor_id": "test-operator",
        "effective_timing": SubscriptionEffectiveTiming.next_cycle,
        "idempotency_key": f"admin-policy-{uuid4()}",
    }
    if surface == "single":
        payload, status = admin.execute_lifecycle_command_response(
            db,
            subscription_id=str(case.subscription.id),
            expected_head=preview["expected_head"],
            **kwargs,
        )
        assert status == 409
        return payload
    payload, status = admin.execute_bulk_lifecycle_response(
        db,
        subscription_ids=str(case.subscription.id),
        reviewed_heads=preview["reviewed_heads"],
        **kwargs,
    )
    assert status == 200
    assert payload["status"] == "rejected"
    return payload["items"][0]


@pytest.mark.parametrize("surface", ["single", "bulk"])
@pytest.mark.parametrize(
    "rules",
    [
        ("treatment",),
        ("missing",),
        ("inactive",),
        ("service_class",),
        ("billing_mode",),
        ("region",),
        ("outstanding",),
        ("treatment", "inactive", "service_class", "billing_mode"),
    ],
)
def test_admin_single_and_bulk_preserve_all_policy_reasons_without_mutation(
    db_session: Session, policy_case: PolicyCase, monkeypatch, surface, rules
) -> None:
    case = policy_case
    _freeze_admin_clock(monkeypatch, case.now)
    for rule in rules:
        target_id = _block(db_session, case, rule, monkeypatch)
    before = _money_counts(db_session)
    preview = _admin_preview(db_session, case, surface, target_id)
    item = preview if surface == "single" else preview["items"][0]
    expected = [
        v.as_dict()
        for v in resolve_plan_change_policy(
            db_session,
            PlanChangePolicyQuery(
                subscription_id=case.subscription.id,
                target_offer_id=target_id,
                effective_at=datetime(2026, 6, 1, tzinfo=UTC),
                include_outstanding_request=True,
            ),
        ).violations
    ]
    assert expected and item["policy_violations"] == expected
    assert not item["eligible"]
    result = _admin_submit(db_session, case, surface, target_id, preview)
    assert result["policy_violations"] == expected
    assert result["error_code"] == expected[0]["code"]
    assert result["message"] == expected[0]["message"]
    assert all(v["message"] and v["next_action"] for v in result["policy_violations"])
    db_session.refresh(case.subscription)
    assert case.subscription.offer_id == case.current.id
    assert case.subscription.next_billing_at.replace(tzinfo=UTC) == datetime(
        2026, 6, 1, tzinfo=UTC
    )
    assert _money_counts(db_session) == before


@pytest.mark.parametrize("surface", ["single", "bulk"])
def test_admin_rechecks_policy_changed_after_preview_and_refreshes_current_reason(
    db_session: Session, policy_case: PolicyCase, monkeypatch, surface
) -> None:
    case = policy_case
    _freeze_admin_clock(monkeypatch, case.now)
    before = _money_counts(db_session)
    reviewed = _admin_preview(db_session, case, surface, case.target.id)
    item = reviewed if surface == "single" else reviewed["items"][0]
    assert item["eligible"] and not item["policy_violations"]
    _block(db_session, case, "treatment", monkeypatch)
    rejected = _admin_submit(db_session, case, surface, case.target.id, reviewed)
    assert (
        rejected["policy_violations"][0]["code"] == "sponsored_billing_review_required"
    )
    monkeypatch.setattr(
        "app.services.subscription_billing_treatments.subscription_has_open_billing_treatment",
        lambda *_args: False,
    )
    _block(db_session, case, "inactive", monkeypatch)
    refreshed = _admin_preview(db_session, case, surface, case.target.id)
    item = refreshed if surface == "single" else refreshed["items"][0]
    assert [v["code"] for v in item["policy_violations"]] == ["target_offer_inactive"]
    assert not item["eligible"]
    assert _money_counts(db_session) == before
    db_session.refresh(case.subscription)
    assert case.subscription.offer_id == case.current.id


def test_admin_bulk_keeps_blocked_service_unchanged_while_scheduling_eligible_service(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    from app.services import web_catalog_subscription_workflows as admin
    from app.services.subscription_lifecycle import SubscriptionEffectiveTiming

    case = policy_case
    _freeze_admin_clock(monkeypatch, case.now)
    eligible = _make_subscription(
        db_session,
        case.subscription.subscriber,
        case.current,
        start_at=datetime(2026, 5, 1, tzinfo=UTC),
        next_billing_at=datetime(2026, 6, 1, tzinfo=UTC),
    )
    blocked_id = case.subscription.id
    monkeypatch.setattr(
        "app.services.subscription_billing_treatments.subscription_has_open_billing_treatment",
        lambda _db, subscription_id: subscription_id == blocked_id,
    )
    before = _money_counts(db_session)
    common = {
        "subscription_ids": f"{blocked_id},{eligible.id}",
        "kind": SubscriptionCommandKind.change_plan,
        "target_offer_id": str(case.target.id),
        "effective_timing": SubscriptionEffectiveTiming.next_cycle,
        "actor_id": "test-operator",
    }
    preview, _ = admin.preview_bulk_lifecycle_response(db_session, **common)
    assert preview["eligible_count"] == 1
    outcome, status = admin.execute_bulk_lifecycle_response(
        db_session,
        reviewed_heads=preview["reviewed_heads"],
        idempotency_key=f"partial-policy-{uuid4()}",
        **common,
    )
    assert status == 200 and outcome["status"] == "partial"
    rejected, scheduled = outcome["items"]
    assert rejected["policy_violations"] == preview["items"][0]["policy_violations"]
    assert scheduled["status"] == "scheduled" and not scheduled["policy_violations"]
    assert (
        not db_session.query(SubscriptionChangeRequest)
        .filter_by(subscription_id=blocked_id)
        .count()
    )
    assert (
        db_session.query(SubscriptionChangeRequest)
        .filter_by(subscription_id=eligible.id)
        .count()
        == 1
    )
    assert _money_counts(db_session)[:4] == before[:4]
    db_session.refresh(case.subscription)
    assert case.subscription.offer_id == case.current.id


@pytest.mark.parametrize("execution_error", [False, True])
def test_tariff_failure_refreshes_policy_and_keeps_both_selected_offers(
    db_session: Session, policy_case: PolicyCase, monkeypatch, execution_error: bool
) -> None:
    from starlette.datastructures import FormData

    from app.services import web_bulk_tariff_change as web
    from app.services.plan_change_policy import plan_change_violation
    from app.services.subscription_lifecycle_batch import SubscriptionBatchOutcomeItem

    case = policy_case
    _freeze_admin_clock(monkeypatch, case.now)
    violation = plan_change_violation(PlanChangeViolationCode.billing_treatment)

    def rejected(*_args, **_kwargs):
        _block(db_session, case, "inactive", monkeypatch)
        if execution_error:
            raise HTTPException(status_code=409, detail="Preview facts changed")
        return {
            "changed": 0,
            "skipped": 1,
            "errors": 0,
            "failed_ids": [],
            "outcomes": [
                SubscriptionBatchOutcomeItem(
                    subscription_id=str(case.subscription.id),
                    status=SubscriptionCommandOutcomeStatus.rejected,
                    message=violation.message,
                    error_code=violation.code.value,
                    policy_violations=(violation,),
                )
            ],
        }

    monkeypatch.setattr(web.bulk_tariff_change, "execute", rejected)
    monkeypatch.setattr(web, "get_actor_id", lambda _request: "test-operator")
    before = _money_counts(db_session)
    page = web.execute_context(
        Mock(),
        db_session,
        FormData(
            {
                "source_offer_id": str(case.current.id),
                "target_offer_id": str(case.target.id),
                "preview_fingerprint": "reviewed",
                "idempotency_key": "reviewed-tariff",
            }
        ),
    )
    assert page["step"] == "result"
    assert page["form_source_offer_id"] == str(case.current.id)
    assert page["form_target_offer_id"] == str(case.target.id)
    fresh = page["preview"]["lifecycle_by_id"][str(case.subscription.id)]
    assert [v.code for v in fresh.policy_violations] == [
        PlanChangeViolationCode.inactive_offer
    ]
    assert not fresh.eligible
    assert _money_counts(db_session) == before
    assert case.subscription.offer_id == case.current.id


def test_tariff_preview_renders_every_owner_explanation_and_next_action(
    db_session: Session, policy_case: PolicyCase, monkeypatch
) -> None:
    from pathlib import Path

    from jinja2 import Environment

    from app.services.bulk_tariff_change import bulk_tariff_change

    case = policy_case
    _freeze_admin_clock(monkeypatch, case.now)
    for rule in ("treatment", "inactive", "service_class"):
        _block(db_session, case, rule, monkeypatch)
    preview = bulk_tariff_change.preview(
        db_session,
        source_offer_id=str(case.current.id),
        target_offer_id=str(case.target.id),
    )
    item = preview["lifecycle_by_id"][str(case.subscription.id)]
    assert len(item.policy_violations) == 3
    source = Path("templates/admin/catalog/bulk_tariff_change.html").read_text()
    block = source.split("{% elif lifecycle %}", 1)[1].split("{% else %}", 1)[0]
    rendered = Environment(autoescape=True).from_string(block).render(lifecycle=item)
    for violation in item.policy_violations:
        assert violation.message in rendered
        assert violation.next_action in rendered
        assert violation.code.value not in rendered
