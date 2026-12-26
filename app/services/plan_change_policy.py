"""Transport-neutral plan-change admission and customer-safe violation contract."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import TYPE_CHECKING, TypedDict
from uuid import UUID

from sqlalchemy import select

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.services.action_readiness import ActionReadiness


class PlanChangeViolationCode(str, Enum):
    pending_purchase = "resolve_pending_period_purchase_first"
    paid_coverage = "purchased_periods_require_funded_tail_or_reviewed_refund"
    billing_treatment = "sponsored_billing_review_required"
    missing_offer = "target_offer_not_found"
    inactive_offer = "target_offer_inactive"
    service_class = "plan_change_service_class_mismatch"
    billing_mode = "plan_change_billing_mode_mismatch"
    region = "plan_change_region_unavailable"
    outstanding_request = "outstanding_plan_change_exists"
    portal_visibility = "target_offer_not_visible_for_self_service"
    recurring_price = "target_offer_recurring_price_unavailable"
    plan_family = "plan_change_plan_family_mismatch"
    allowed_target = "plan_change_target_not_allowed"
    already_selected = "already_on_target_offer"
    collection_balance = "collection_blocking_balance"
    insufficient_funding = "insufficient_prepaid_funding"
    currency = "catalog_currency_mismatch"
    financial_unavailable = "financial_position_unavailable"
    status = "service_status_not_eligible_for_plan_change"
    past_effective_at = "effective_at_is_in_the_past"
    address = "target_address_not_serviceable"
    field_fee = "wireless_relocation_fee_not_configured"
    field_delivery = "field_delivery_not_eligible"


class PlanChangeViolationPayload(TypedDict):
    code: str
    message: str
    next_action: str


@dataclass(frozen=True)
class PlanChangeViolation:
    code: PlanChangeViolationCode
    message: str
    next_action: str

    def as_dict(self) -> PlanChangeViolationPayload:
        return {
            "code": self.code.value,
            "message": self.message,
            "next_action": self.next_action,
        }


# This order is part of the contract. No exception strings, approval identifiers,
# sponsor evidence, offer names, or account details enter the display vocabulary.
_EXPLANATIONS: dict[PlanChangeViolationCode, tuple[str, str]] = {
    PlanChangeViolationCode.pending_purchase: (
        "A service-period purchase is still pending.",
        "Complete or resolve the pending purchase before changing plans.",
    ),
    PlanChangeViolationCode.paid_coverage: (
        "This service has paid coverage that the plan change would interrupt.",
        "Schedule the change after paid coverage ends or contact support for a review.",
    ),
    PlanChangeViolationCode.billing_treatment: (
        "This service has a sponsored billing arrangement. Contact support to review it before changing plans.",
        "Contact support to review the billing arrangement before changing plans.",
    ),
    PlanChangeViolationCode.missing_offer: (
        "The selected plan no longer exists.",
        "Refresh the available plans and select another plan.",
    ),
    PlanChangeViolationCode.inactive_offer: (
        "The selected plan is no longer active.",
        "Select an active plan from the available plans.",
    ),
    PlanChangeViolationCode.service_class: (
        "The selected plan belongs to a different service class.",
        "Select a plan in your current service class or contact support.",
    ),
    PlanChangeViolationCode.billing_mode: (
        "The selected plan uses a different billing mode from this service.",
        "Select a plan with the same billing mode or contact support.",
    ),
    PlanChangeViolationCode.region: (
        "The selected plan is not available in your service region.",
        "Select a plan available in your region or contact support.",
    ),
    PlanChangeViolationCode.outstanding_request: (
        "This service already has a plan change in progress.",
        "Wait for the existing change to finish or contact support to review it.",
    ),
    PlanChangeViolationCode.portal_visibility: (
        "The selected plan is not offered for self-service changes.",
        "Select a plan listed for this service or contact support to review your options.",
    ),
    PlanChangeViolationCode.recurring_price: (
        "A current recurring price is unavailable for the selected plan.",
        "Select another plan or contact support to review its pricing before changing plans.",
    ),
    PlanChangeViolationCode.plan_family: (
        "The selected plan is outside your current plan family.",
        "Select a plan in your current family or contact support to review a migration.",
    ),
    PlanChangeViolationCode.allowed_target: (
        "The selected plan is not an approved change option for this service.",
        "Select an available change option or contact support to review your options.",
    ),
    PlanChangeViolationCode.already_selected: (
        "This service is already on the selected plan.",
        "Select a different plan or a new service address.",
    ),
    PlanChangeViolationCode.collection_balance: (
        "An overdue balance must be settled before changing plans.",
        "Settle the overdue invoices and preview the change again.",
    ),
    PlanChangeViolationCode.insufficient_funding: (
        "There is insufficient prepaid funding for this plan change.",
        "Add the funding shown in the quote and preview the change again.",
    ),
    PlanChangeViolationCode.currency: (
        "The selected plan uses a different billing currency.",
        "Select a plan in the current currency or contact support.",
    ),
    PlanChangeViolationCode.financial_unavailable: (
        "The funding available for this service needs review before changing plans.",
        "Contact support to review your funding, then preview the change again.",
    ),
    PlanChangeViolationCode.status: (
        "The current service status does not allow a plan change.",
        "Contact support to review the service status before changing plans.",
    ),
    PlanChangeViolationCode.past_effective_at: (
        "The selected change date is in the past.",
        "Preview the change again with a current or future date.",
    ),
    PlanChangeViolationCode.address: (
        "The selected service address is not eligible for this change.",
        "Select an eligible address or contact support to review service availability.",
    ),
    PlanChangeViolationCode.field_fee: (
        "A relocation charge is not available for this service change.",
        "Contact support to review the relocation charge before continuing.",
    ),
    PlanChangeViolationCode.field_delivery: (
        "This service change cannot currently be delivered at the selected address.",
        "Contact support to review the service change.",
    ),
}


def plan_change_violation(code: PlanChangeViolationCode | str) -> PlanChangeViolation:
    typed_code = PlanChangeViolationCode(code)
    return PlanChangeViolation(typed_code, *_EXPLANATIONS[typed_code])


def ordered_plan_change_violations(
    violations: tuple[PlanChangeViolation, ...],
) -> tuple[PlanChangeViolation, ...]:
    by_code = {violation.code: violation for violation in violations}
    return tuple(by_code[code] for code in PlanChangeViolationCode if code in by_code)


class PlanChangePolicyRejected(ValueError):
    """Known policy refusal; adapters choose HTTP status and presentation."""

    def __init__(self, violations: tuple[PlanChangeViolation, ...]) -> None:
        self.violations = ordered_plan_change_violations(violations)
        if not self.violations:
            raise ValueError("A policy rejection requires a violation")
        self.code = self.violations[0].code
        self.message = self.violations[0].message
        self.next_action = self.violations[0].next_action
        super().__init__(self.message)


@dataclass(frozen=True)
class PlanChangePolicyQuery:
    subscription_id: UUID
    target_offer_id: UUID | None
    effective_at: datetime
    self_service: bool = False
    include_outstanding_request: bool = False


@dataclass(frozen=True)
class PlanChangePolicyDecision:
    violations: tuple[PlanChangeViolation, ...]

    @property
    def allowed(self) -> bool:
        return not self.violations

    def require_allowed(self) -> None:
        if self.violations:
            raise PlanChangePolicyRejected(self.violations)


def resolve_plan_change_policy(
    db: Session,
    query: PlanChangePolicyQuery,
) -> PlanChangePolicyDecision:
    """Resolve every applicable rule, without writes or transport decisions.

    A missing target means a page-level query of service-wide blockers. Command
    and quote callers supply the selected identifier, even after an offer is removed.
    """
    from app.models.catalog import CatalogOffer, OfferStatus, Subscription
    from app.models.subscription_change import (
        SubscriptionChangeRequest,
        SubscriptionChangeStatus,
    )
    from app.services.purchased_service_coverage import (
        PurchasedCoverageQuery,
        resolve_purchased_coverage,
    )
    from app.services.subscription_billing_treatments import (
        subscription_has_open_billing_treatment,
    )

    subscription = db.get(Subscription, query.subscription_id)
    if subscription is None:
        raise ValueError("Service not found")
    codes: list[PlanChangeViolationCode] = []
    purchased = resolve_purchased_coverage(db, PurchasedCoverageQuery(subscription.id))
    change_at = (
        query.effective_at.replace(tzinfo=UTC)
        if query.effective_at.tzinfo is None
        else query.effective_at.astimezone(UTC)
    )
    if purchased.has_unsettled_purchase:
        codes.append(PlanChangeViolationCode.pending_purchase)
    if purchased.protected_until is not None and change_at < purchased.protected_until:
        codes.append(PlanChangeViolationCode.paid_coverage)
    offer_changing = (
        query.target_offer_id is None or query.target_offer_id != subscription.offer_id
    )
    if (
        offer_changing or query.self_service
    ) and subscription_has_open_billing_treatment(db, subscription.id):
        codes.append(PlanChangeViolationCode.billing_treatment)

    target = (
        db.get(CatalogOffer, query.target_offer_id) if query.target_offer_id else None
    )
    current = db.get(CatalogOffer, subscription.offer_id)
    if query.target_offer_id is not None and target is None:
        codes.append(PlanChangeViolationCode.missing_offer)
    if target is not None:
        if not target.is_active or target.status != OfferStatus.active:
            codes.append(PlanChangeViolationCode.inactive_offer)
        if (
            offer_changing
            and current
            and current.service_type
            and target.service_type
            and current.service_type != target.service_type
        ):
            codes.append(PlanChangeViolationCode.service_class)
        if (
            offer_changing
            and subscription.billing_mode
            and target.billing_mode
            and subscription.billing_mode != target.billing_mode
        ):
            codes.append(PlanChangeViolationCode.billing_mode)
        if offer_changing and target.region_zone_id:
            from app.models.network_monitoring import PopSite
            from app.models.subscriber import Subscriber

            subscriber = db.get(Subscriber, subscription.subscriber_id)
            pop = (
                db.get(PopSite, subscriber.pop_site_id)
                if subscriber and subscriber.pop_site_id
                else None
            )
            if pop and pop.zone_id and str(pop.zone_id) != str(target.region_zone_id):
                codes.append(PlanChangeViolationCode.region)
        if query.self_service:
            from app.services.customer_portal_context import (
                _parse_allowed_change_plan_ids,
                _same_plan_family_compatibility,
                _same_region_compatibility,
                offer_has_positive_recurring_price,
            )

            if current and current.service_type != target.service_type:
                codes.append(PlanChangeViolationCode.service_class)
            if current and current.billing_mode != target.billing_mode:
                codes.append(PlanChangeViolationCode.billing_mode)
            if current and not _same_region_compatibility(current, target):
                codes.append(PlanChangeViolationCode.region)
            allowed_ids = (
                _parse_allowed_change_plan_ids(current.allowed_change_plan_ids)
                if current
                else set()
            )
            if not target.show_on_customer_portal:
                codes.append(PlanChangeViolationCode.portal_visibility)
            if not offer_has_positive_recurring_price(target):
                codes.append(PlanChangeViolationCode.recurring_price)
            if current and not _same_plan_family_compatibility(current, target):
                codes.append(PlanChangeViolationCode.plan_family)
            if allowed_ids and str(target.id) not in allowed_ids:
                codes.append(PlanChangeViolationCode.allowed_target)

    outstanding = (
        db.scalar(
            select(SubscriptionChangeRequest.id)
            .where(
                SubscriptionChangeRequest.subscription_id == subscription.id,
                SubscriptionChangeRequest.status.in_(
                    {
                        SubscriptionChangeStatus.pending,
                        SubscriptionChangeStatus.approved,
                    }
                ),
                SubscriptionChangeRequest.applied_at.is_(None),
                SubscriptionChangeRequest.is_active.is_(True),
            )
            .limit(1)
        )
        if query.include_outstanding_request
        else None
    )
    if outstanding is not None:
        codes.append(PlanChangeViolationCode.outstanding_request)
    if query.self_service:
        from app.services.customer_financial_position import (
            get_customer_financial_position,
        )
        from app.services.prepaid_funding_reconstruction import (
            PrepaidFundingBaselineMissingError,
        )

        try:
            position = get_customer_financial_position(
                db, str(subscription.subscriber_id)
            )
        except PrepaidFundingBaselineMissingError:
            codes.append(PlanChangeViolationCode.financial_unavailable)
        else:
            if position.collection_blocking_balance > Decimal("0.00"):
                codes.append(PlanChangeViolationCode.collection_balance)
    return PlanChangePolicyDecision(
        ordered_plan_change_violations(
            tuple(plan_change_violation(code) for code in codes)
        )
    )


def plan_change_readiness(
    *,
    subscription_id: UUID,
    violations: tuple[PlanChangeViolation, ...],
    evaluated_at: datetime,
) -> ActionReadiness:
    """Project this policy's reasons into the standard action-readiness vocabulary."""
    from app.services.action_readiness import (
        ActionableBlocker,
        ActionReadiness,
        BlockerEvidence,
        NextAction,
        ReadinessState,
    )

    owner = "service_intent.plan_change_policy"
    return ActionReadiness(
        action_key="change_plan",
        subject_type="subscription",
        subject_id=str(subscription_id),
        owner=owner,
        state=ReadinessState.blocked if violations else ReadinessState.ready,
        evaluated_at=evaluated_at,
        blockers=tuple(
            ActionableBlocker(
                code=v.code.value,
                owner=owner,
                customer_message=v.message,
                staff_detail=v.message,
                evidence=BlockerEvidence(summary=v.message, observed_at=evaluated_at),
            )
            for v in violations
        ),
        next_actions=tuple(
            NextAction(
                key=v.code.value,
                label=v.next_action,
                owner=owner,
                clears_blocker_code=v.code.value,
            )
            for v in violations
        ),
    )
