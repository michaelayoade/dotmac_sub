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
