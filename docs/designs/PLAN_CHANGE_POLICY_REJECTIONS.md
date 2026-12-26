# Plan-change rejection contract

Status: implemented; rejection-response change only.

## Ownership and typed boundary

`service_intent.plan_change_policy` (`app/services/plan_change_policy.py`) owns
plan-change admission and the customer-safe violation vocabulary. Its typed
`PlanChangePolicyQuery` carries subscription and optional target UUIDs, the
proposed effective instant, self-service scope, and whether outstanding requests
must be checked. A target-less query supplies service-wide page blockers.

`PlanChangePolicyDecision.violations` is an immutable tuple of
`PlanChangeViolation(code: PlanChangeViolationCode, message: str,
next_action: str)`. `PlanChangePolicyRejected` carries that same tuple. There
are no HTTP status codes, redirects, templates, approval identifiers, sponsor
references, account balances, or customer identifiers in this error contract.

`catalog.subscriptions._validate_plan_change` delegates to the policy. The
lifecycle owner composes the typed violations with its status, delivery, and
financial decisions. The financial owner's additive
`PrepaidPlanChangeDecision.policy_violations` exposes concurrent debt and funding
blocks without changing its pricing or admission decision. Both `SubscriptionLifecyclePreview.policy_violations` and
`SubscriptionCommandOutcome.policy_violations` preserve them. Existing
`eligibility_reasons` and `error_code` remain machine-code projections. Known
failures never become `plan_change_policy_rejected`. Unexpected failures remain
unexpected rather than being relabelled as policy decisions.

Every applicable rule is evaluated without early return for an inactive or
missing target. Rules that require a real target are evaluated only when that
target exists; invalid offers are not priced. Unpriced or unavailable financial
amounts remain null rather than being presented as zero. Violations are de-duplicated and
ordered by `PlanChangeViolationCode` declaration order. This is stable across
preview and submit and does not depend on database result order.

Purchased coverage and billing treatments remain facts owned by their existing
financial owners. Self-service catalog eligibility retains the existing portal
visibility, positive-price, family, explicit allow-list and regional rules.
Admin quotes do not gain customer merchandising restrictions. Billing and
subscription writers, treatment approvals, and production records are unchanged.

## Web and API projection

`app/plan_change_policy_http.py` alone selects transport status: missing target
404, insufficient funding 402, other policy conflicts 409. The common API error
adapter retains `code` and `message`, with `details.next_action` and an ordered
`details.violations` array of `{code, message, next_action}`. The HTTP exception
also carries these fields directly for adapters using FastAPI's default envelope.
Customer `/me`, reseller API, customer web, reseller web and admin preview/submit all
consume the same owner vocabulary. Page/options responses expose the additive
`policy_violations` array even when no offers are available.

Admin single-subscription responses and `SubscriptionBatchPreviewItem` /
`SubscriptionBatchOutcomeItem` preserve the same typed violation tuple. Batch
serialization includes every violation's code, message and next action for each
subscription. The detail modal, selected-subscription bulk modal and tariff
wizard render the owner's explanations/actions; code humanization is reserved
for other lifecycle reasons and never replaces a typed policy explanation.

After a failed admin plan confirmation, the selected offer remains visible.
The detail and bulk modals clear the old preview/head and idempotency key before
fetching a fresh policy preview. A refresh failure leaves confirmation disabled;
late responses cannot replace a newer selection. A cleared blocker requires
review of the fresh preview. Bulk results retain the submitted outcome and show
the current decision for rejected/superseded/failed items. The tariff wizard
retains source/target selections, refreshes the preview after errors or skipped
items, and preserves each outcome's full reasons/actions. Successful execution,
partial-batch isolation, scheduling and financial computation are unchanged.

Preview eligibility includes policy gates rather than only financial
`can_apply_immediately`. Confirmation recomputes the decision before dispatch
and before checking a financial fingerprint, so a newly introduced policy block
is explained accurately. A policy refusal carries typed violations instead of
the former untyped insufficient-funding result. Successful idempotent replays
retain the existing replay behavior and do not repeat the command.

After a failed form submission, both web adapters retain the selected offer
and address and query a fresh decision. The refresh requires the authenticated
account UUID and returns no page for another account's service. Current and
proposed address identities stay separate. Missing or ineligible addresses
produce the same typed address violation on the initial attempt and refresh. If the offer has left the candidate
list, its selection remains visible; a hidden catalog name is not disclosed.
Catalog-ineligible targets are not priced. HTTP adapters validate UUID inputs
before calling the owners. Quote fetches request JSON and preserve normalized
error explanations. No cached
browser quote authorizes confirmation. The server-owned `ActionReadiness`
projection is rendered using the shared readiness panel; interactive previews
render the same owner-provided messages and next actions. A changed condition
can clear or replace a previous blocker. Confirmation always rechecks policy.

Messages contain only allowlisted customer-safe explanations. Internal approval
and sponsorship evidence is never serialized. The sponsored-treatment wording
is deliberately fixed to the customer-approved support-review message below.

## Stable vocabulary

| Code | Customer explanation | Next action |
| --- | --- | --- |
| `resolve_pending_period_purchase_first` | A service-period purchase is still pending. | Complete or resolve the pending purchase before changing plans. |
| `purchased_periods_require_funded_tail_or_reviewed_refund` | This service has paid coverage that the plan change would interrupt. | Schedule the change after paid coverage ends or contact support for a review. |
| `sponsored_billing_review_required` | This service has a sponsored billing arrangement. Contact support to review it before changing plans. | Contact support to review the billing arrangement before changing plans. |
| `target_offer_not_found` | The selected plan no longer exists. | Refresh the available plans and select another plan. |
| `target_offer_inactive` | The selected plan is no longer active. | Select an active plan from the available plans. |
| `plan_change_service_class_mismatch` | The selected plan belongs to a different service class. | Select a plan in your current service class or contact support. |
| `plan_change_billing_mode_mismatch` | The selected plan uses a different billing mode from this service. | Select a plan with the same billing mode or contact support. |
| `plan_change_region_unavailable` | The selected plan is not available in your service region. | Select a plan available in your region or contact support. |
| `outstanding_plan_change_exists` | This service already has a plan change in progress. | Wait for the existing change to finish or contact support to review it. |
| `target_offer_not_visible_for_self_service` | The selected plan is not offered for self-service changes. | Select a plan listed for this service or contact support to review your options. |
| `target_offer_recurring_price_unavailable` | A current recurring price is unavailable for the selected plan. | Select another plan or contact support to review its pricing before changing plans. |
| `plan_change_plan_family_mismatch` | The selected plan is outside your current plan family. | Select a plan in your current family or contact support to review a migration. |
| `plan_change_target_not_allowed` | The selected plan is not an approved change option for this service. | Select an available change option or contact support to review your options. |
| `already_on_target_offer` | This service is already on the selected plan. | Select a different plan or a new service address. |
| `collection_blocking_balance` | An overdue balance must be settled before changing plans. | Settle the overdue invoices and preview the change again. |
| `insufficient_prepaid_funding` | There is insufficient prepaid funding for this plan change. | Add the funding shown in the quote and preview the change again. |
| `catalog_currency_mismatch` | The selected plan uses a different billing currency. | Select a plan in the current currency or contact support. |
| `financial_position_unavailable` | The funding available for this service needs review before changing plans. | Contact support to review your funding, then preview the change again. |
| `service_status_not_eligible_for_plan_change` | The current service status does not allow a plan change. | Contact support to review the service status before changing plans. |
| `effective_at_is_in_the_past` | The selected change date is in the past. | Preview the change again with a current or future date. |
| `target_address_not_serviceable` | The selected service address is not eligible for this change. | Select an eligible address or contact support to review service availability. |
| `wireless_relocation_fee_not_configured` | A relocation charge is not available for this service change. | Contact support to review the relocation charge before continuing. |
| `field_delivery_not_eligible` | This service change cannot currently be delivered at the selected address. | Contact support to review the service change. |

## Verification and boundaries

`tests/test_plan_change_policy_rejections.py` covers treatment, missing and
inactive/archived offers, service class, billing mode, region, outstanding
requests, financial rejections, deterministic multiple blockers, changes between
review and confirmation, retained selection, equivalent API errors, and the
absence of billing/subscription mutations on rejection. It also covers scoped
failure projection, separate current/proposed addresses, invalid-address refresh,
retained address-only policy behavior, and avoiding pricing of ineligible offers. These are fast unit
behavior tests, not migration or deployed-schema acceptance.

The same behavior module covers admin single/bulk policy responses, changed
conditions, multiple blockers, rejection without mutation, mixed eligible and
blocked batches, and tariff-wizard refresh/rendering. The Node tests invoked by
`tests/test_admin_plan_change_javascript.py` execute the actual admin template
methods with network/DOM doubles for stale, cleared and failed refreshes,
retained selections, double-submit suppression and successful execution. These
are JavaScript behavior checks, not visual browser acceptance.

`tests/test_subscription_billing_treatments.py` also checks an actual approved
treatment through the validator. `tests/architecture/test_plan_change_policy_boundary.py`
and the shared HTTP-boundary guard prevent transport imports/errors in the
policy and preview, verify vocabulary coverage and manifest code parity, and
check that both forms project the shared contract.

This change does not authorize or perform production plan, treatment, billing,
subscription, or schema changes.
