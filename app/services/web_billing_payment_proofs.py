"""Service helpers for the bank-transfer payment-proof admin web pages."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.orm import selectinload

from app.models.payment_proof import PaymentProof, PaymentProofStatus
from app.models.subscriber import Subscriber
from app.models.system_user import SystemUser
from app.services import payment_proofs as payment_proofs_service
from app.services.action_forms import (
    ActionConfirmation,
    ActionField,
    ActionFieldKind,
    ActionForm,
    ActionFormSubmission,
    ActionOption,
    ActionTone,
)
from app.services.action_readiness import (
    ActionableBlocker,
    ActionReadiness,
    BlockerEvidence,
    ReadinessState,
)
from app.services.domain_errors import DomainError
from app.services.owner_commands import CommandContext
from app.services.payment_proofs import PaymentProofReviewEligibility
from app.services.web_action_readiness import ReadinessPanel, readiness_panel
from app.timezone import APP_TIMEZONE

#: The registered SOT owner of every payment-proof review decision. The
#: readiness verdict below only changes the TRANSPORT SHAPE of that owner's
#: existing `review_eligibility` decision — it never re-decides eligibility.
_PAYMENT_PROOF_OWNER = "financial.payment_proofs"

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
VERIFY_ACTION_KEY = "payment_proof.verify"
REJECT_ACTION_KEY = "payment_proof.reject"
CORRECT_DUPLICATE_ACTION_KEY = "payment_proof.correct_duplicate"


def parse_list_status(value: str | None) -> PaymentProofStatus | None:
    try:
        return PaymentProofStatus(value) if value else None
    except ValueError:
        return None


@dataclass(frozen=True)
class PaymentProofListQuery:
    status: PaymentProofStatus | None = None
    subscriber_search: str | None = None
    submitted_from: date | None = None
    submitted_to: date | None = None
    page: int = 1
    per_page: int = 25

    def __post_init__(self) -> None:
        if self.page < 1 or not 10 <= self.per_page <= 100:
            raise ValueError("Invalid payment proof page size or number")
        if (
            self.submitted_from is not None
            and self.submitted_to is not None
            and self.submitted_from > self.submitted_to
        ):
            raise ValueError("Submitted from must be on or before submitted to")


@dataclass(frozen=True)
class PaymentProofListData:
    proofs: tuple[PaymentProof, ...]
    filters: PaymentProofListQuery
    submitted_count: int
    total: int
    total_pages: int

    def template_context(self) -> dict[str, object]:
        return {
            "proofs": self.proofs,
            "statuses": tuple(status.value for status in PaymentProofStatus),
            "status_filter": self.filters.status.value if self.filters.status else None,
            "subscriber_search": self.filters.subscriber_search or "",
            "submitted_from": self.filters.submitted_from,
            "submitted_to": self.filters.submitted_to,
            "submitted_count": self.submitted_count,
            "page": self.filters.page,
            "per_page": self.filters.per_page,
            "total": self.total,
            "total_pages": self.total_pages,
        }


@dataclass(frozen=True)
class ReviewerIdentityProjection:
    actor_id: str | None
    display_name: str | None
    resolved_system_user_id: UUID | None
    identity_resolved: bool


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


def _system_user_display_name(user: SystemUser, *, actor_id: str | None) -> str:
    display_name = _clean_text(user.display_name)
    if display_name:
        return display_name
    first_name = _clean_text(user.first_name)
    last_name = _clean_text(user.last_name)
    combined_name = " ".join(part for part in (first_name, last_name) if part)
    if combined_name:
        return combined_name
    email = _clean_text(user.email)
    if email:
        return email
    return actor_id or "User"


def _reviewer_identity(
    db: Session,
    *,
    actor_id: str | None,
) -> ReviewerIdentityProjection:
    cleaned_actor_id = _clean_text(actor_id)
    if cleaned_actor_id is None:
        return ReviewerIdentityProjection(
            actor_id=None,
            display_name=None,
            resolved_system_user_id=None,
            identity_resolved=False,
        )

    try:
        actor_uuid = UUID(cleaned_actor_id)
    except ValueError:
        return ReviewerIdentityProjection(
            actor_id=cleaned_actor_id,
            display_name=cleaned_actor_id,
            resolved_system_user_id=None,
            identity_resolved=False,
        )

    system_user = db.get(SystemUser, actor_uuid)
    if system_user is None:
        return ReviewerIdentityProjection(
            actor_id=cleaned_actor_id,
            display_name=cleaned_actor_id,
            resolved_system_user_id=None,
            identity_resolved=False,
        )

    return ReviewerIdentityProjection(
        actor_id=cleaned_actor_id,
        display_name=_system_user_display_name(
            system_user,
            actor_id=cleaned_actor_id,
        ),
        resolved_system_user_id=system_user.id,
        identity_resolved=True,
    )


def _review_readiness(
    proof: PaymentProof,
    eligibility: PaymentProofReviewEligibility,
    *,
    action_key: str,
) -> ActionReadiness:
    """Translate the EXISTING `PaymentProofReviewEligibility` verdict.

    Same underlying decision, new transport shape: `review_eligibility` still
    owns whether verify/reject is allowed and why not. This only re-expresses
    that verdict as an `ActionReadiness` so it can flow through
    `ActionForm.gated_by` and render through the shared readiness panel.
    """

    if action_key == VERIFY_ACTION_KEY:
        allowed = eligibility.verify_allowed
        reason = eligibility.verify_unavailable_reason
    else:
        allowed = eligibility.reject_allowed
        reason = eligibility.reject_unavailable_reason

    evaluated_at = datetime.now(UTC)
    if allowed:
        return ActionReadiness(
            action_key=action_key,
            subject_type="payment_proof",
            subject_id=str(proof.id),
            owner=_PAYMENT_PROOF_OWNER,
            state=ReadinessState.ready,
            evaluated_at=evaluated_at,
        )

    message = reason or "This review action is not available for this proof."
    return ActionReadiness(
        action_key=action_key,
        subject_type="payment_proof",
        subject_id=str(proof.id),
        owner=_PAYMENT_PROOF_OWNER,
        state=ReadinessState.blocked,
        evaluated_at=evaluated_at,
        blockers=(
            ActionableBlocker(
                code=f"{action_key}.unavailable",
                owner=_PAYMENT_PROOF_OWNER,
                customer_message=message,
                staff_detail=message,
                evidence=BlockerEvidence(summary=message),
            ),
        ),
    )


def review_readiness_panel(
    proof: PaymentProof,
    duplicates: list[PaymentProof] | tuple[PaymentProof, ...],
    *,
    can_review: bool,
) -> ReadinessPanel | None:
    """Project the verify-action readiness panel for the detail page.

    Returns `None` when review is not applicable, mirroring `_review_actions`'
    own "no reviewer, or already terminal" short-circuit.
    """

    if not can_review or proof.status != PaymentProofStatus.submitted:
        return None
    eligibility = payment_proofs_service.review_eligibility(proof, duplicates)
    readiness = _review_readiness(proof, eligibility, action_key=VERIFY_ACTION_KEY)
    return readiness_panel(readiness, audience="staff")


def _review_actions(
    proof: PaymentProof,
    duplicates: list[PaymentProof],
    *,
    can_review: bool,
    submission: ActionFormSubmission | None,
) -> tuple[ActionForm, ...]:
    if not can_review or proof.status != PaymentProofStatus.submitted:
        return ()

    eligibility = payment_proofs_service.review_eligibility(proof, duplicates)
    consolidated = proof.billing_account_id is not None
    amount_label = (
        f"Confirmed net cash ({proof.currency})"
        if consolidated
        else f"Confirmed amount ({proof.currency})"
    )
    amount_help = (
        "Confirm the net cash on the bank statement. The submitted gross less "
        "this amount becomes the WHT receivable."
        if consolidated
        else "Confirm the cash received on the bank statement. The payment is "
        "created for this amount."
    )
    verify_fields = [
        ActionField(
            key="amount",
            label=amount_label,
            kind=ActionFieldKind.decimal,
            value=f"{proof.amount:.2f}",
            required=True,
            min_value="0.01",
            step="0.01",
            help_text=amount_help,
        )
    ]
    verify_fields.append(
        ActionField(
            key="review_notes",
            label="Review notes",
            kind=ActionFieldKind.textarea,
            max_length=2000,
            rows=2,
            help_text="Optional internal evidence about the bank-statement review.",
        )
    )

    verify_impact = (
        "The billing account will be credited with the gross settlement. Any "
        "difference between gross and confirmed net cash will become a tracked "
        "WHT receivable."
        if consolidated
        else "A succeeded payment will be created for the confirmed amount. "
        "Invoice allocation follows the selection below."
    )
    verify_confirmation = (
        "Record the confirmed net cash, credit the gross settlement, and create "
        "the resulting WHT receivable?"
        if consolidated
        else "Record a succeeded payment for the confirmed amount and apply the "
        "selected allocation policy?"
    )
    # `allowed`/`disabled_reason` are derived from the readiness transport
    # shape rather than set as literals, but the underlying decision is still
    # `payment_proofs_service.review_eligibility` above — `.gated_by(...)`
    # changes no eligibility logic. This is an admin-only surface, so the
    # staff-facing reason is used (`customer_facing=False`).
    actions = (
        ActionForm(
            key=VERIFY_ACTION_KEY,
            title="Verify transfer",
            description="Confirm the receipt against the bank statement.",
            action_url=f"/admin/billing/payment-proofs/{proof.id}/verify",
            submit_label="Verify and record payment",
            fields=tuple(verify_fields),
            tone=ActionTone.positive,
            impact=verify_impact,
            confirmation=ActionConfirmation(
                title="Confirm financial posting",
                message=verify_confirmation,
            ),
        ).gated_by(
            _review_readiness(proof, eligibility, action_key=VERIFY_ACTION_KEY),
            customer_facing=False,
        ),
        ActionForm(
            key=REJECT_ACTION_KEY,
            title="Reject proof",
            description="Record why the transfer evidence could not be accepted.",
            action_url=f"/admin/billing/payment-proofs/{proof.id}/reject",
            submit_label="Reject proof",
            fields=(
                ActionField(
                    key="review_notes",
                    label="Reason",
                    kind=ActionFieldKind.textarea,
                    required=True,
                    max_length=2000,
                    rows=3,
                    placeholder="For example: amount does not match the bank statement",
                    help_text="This reason is sent to the customer or reseller.",
                ),
            ),
            tone=ActionTone.negative,
            impact="No payment will be created. The submitter will receive the reason.",
            confirmation=ActionConfirmation(
                title="Confirm rejection",
                message="Reject this transfer proof and notify the submitter?",
            ),
        ).gated_by(
            _review_readiness(proof, eligibility, action_key=REJECT_ACTION_KEY),
            customer_facing=False,
        ),
    )
    if submission is None:
        return actions
    action_keys = {action.key for action in actions}
    if submission.action_key not in action_keys:
        raise ValueError(
            f"Unsupported payment-proof action submission: {submission.action_key}"
        )
    bound_actions: list[ActionForm] = []
    for action in actions:
        if action.key != submission.action_key:
            bound_actions.append(action)
            continue
        field_keys = {field.key for field in action.fields}
        bound_actions.append(action.bind(submission.restrict(field_keys)))
    return tuple(bound_actions)


def _duplicate_correction_actions(
    db: Session,
    proof: PaymentProof,
    *,
    can_correct: bool,
) -> tuple[ActionForm, ...]:
    if not can_correct or proof.status is not PaymentProofStatus.verified:
        return ()
    candidates = payment_proofs_service.duplicate_correction_candidates(db, proof.id)
    if not candidates:
        return ()
    options = tuple(
        ActionOption(
            value=str(candidate.proof_id),
            label=(
                f"{candidate.currency} {candidate.amount:,.2f} · "
                f"{candidate.reference or 'no reference'} · "
                f"{candidate.created_at:%Y-%m-%d %H:%M}"
            ),
        )
        for candidate in candidates
    )
    return (
        ActionForm(
            key=CORRECT_DUPLICATE_ACTION_KEY,
            title="Correct duplicate verification",
            description=(
                "Use only when this verified proof represents payment already "
                "recorded by an earlier verified proof."
            ),
            action_url=(
                f"/admin/billing/payment-proofs/{proof.id}/duplicate-correction/preview"
            ),
            submit_label="Review duplicate correction",
            fields=(
                ActionField(
                    key="original_proof_id",
                    label="Original verified proof to retain",
                    kind=ActionFieldKind.select,
                    required=True,
                    options=options,
                    help_text=(
                        "Compare both receipts and bank evidence before selecting "
                        "the original settlement."
                    ),
                ),
                ActionField(
                    key="reason",
                    label="Correction reason",
                    kind=ActionFieldKind.textarea,
                    required=True,
                    max_length=500,
                    rows=3,
                    placeholder=(
                        "Explain how the second verification duplicated the "
                        "earlier payment."
                    ),
                ),
            ),
            tone=ActionTone.negative,
            impact=(
                "The next screen previews the exact balance, invoice, payment, "
                "and audit effects. Nothing changes until confirmation."
            ),
        ),
    )


def review_error_submission(
    *,
    action_key: str,
    values: dict[str, object | None],
    error: DomainError,
) -> ActionFormSubmission:
    """Preserve one failed command submission using the owner's typed error."""

    detail = error.message
    field = getattr(error, "field", None)
    return ActionFormSubmission.from_mapping(
        action_key,
        values,
        field_errors={str(field): detail} if field else None,
        general_error=None if field else detail,
    )


def list_data(
    db: Session,
    *,
    query: PaymentProofListQuery,
) -> PaymentProofListData:
    """Build template context for the payment proofs list page (newest first)."""
    proofs_query = db.query(PaymentProof)
    if query.status is not None:
        proofs_query = proofs_query.filter(PaymentProof.status == query.status)
    if query.subscriber_search:
        term = query.subscriber_search.strip()
        if term:
            # Escape LIKE wildcards so a customer search remains literal.
            escaped = term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{escaped}%"
            proofs_query = proofs_query.filter(
                PaymentProof.account.has(
                    or_(
                        Subscriber.first_name.ilike(pattern, escape="\\"),
                        Subscriber.last_name.ilike(pattern, escape="\\"),
                        (Subscriber.first_name + " " + Subscriber.last_name).ilike(
                            pattern, escape="\\"
                        ),
                        Subscriber.email.ilike(pattern, escape="\\"),
                        Subscriber.account_number.ilike(pattern, escape="\\"),
                        Subscriber.subscriber_number.ilike(pattern, escape="\\"),
                    )
                )
            )
    if query.submitted_from is not None:
        lower = datetime.combine(
            query.submitted_from, time.min, tzinfo=APP_TIMEZONE
        ).astimezone(UTC)
        proofs_query = proofs_query.filter(PaymentProof.created_at >= lower)
    if query.submitted_to is not None:
        upper = datetime.combine(
            query.submitted_to, time.max, tzinfo=APP_TIMEZONE
        ).astimezone(UTC)
        proofs_query = proofs_query.filter(PaymentProof.created_at <= upper)
    total = proofs_query.count()
    proofs = (
        proofs_query.options(selectinload(PaymentProof.account))
        .order_by(PaymentProof.created_at.desc(), PaymentProof.id.desc())
        .offset((query.page - 1) * query.per_page)
        .limit(query.per_page)
        .all()
    )
    submitted_count = (
        db.query(PaymentProof)
        .filter(PaymentProof.status == PaymentProofStatus.submitted)
        .count()
    )
    total_pages = (total + query.per_page - 1) // query.per_page if total else 1

    return PaymentProofListData(
        proofs=tuple(proofs),
        filters=query,
        submitted_count=submitted_count,
        total=total,
        total_pages=total_pages,
    )


def detail_data(
    db: Session,
    *,
    proof_id: str,
    can_review: bool = False,
    can_correct: bool = False,
    submission: ActionFormSubmission | None = None,
) -> dict[str, object] | None:
    """Build template context for the payment proof detail page."""
    proof = payment_proofs_service.get_proof(db, proof_id)
    if not proof:
        return None

    duplicates = payment_proofs_service.find_duplicate_proofs(db, proof)
    suffix = Path(proof.file_path or "").suffix.lower()
    try:
        payment_proofs_service.resolve_proof_file(proof)
        file_available = True
    except payment_proofs_service.PaymentProofError:
        file_available = False

    review_actions = _review_actions(
        proof,
        duplicates,
        can_review=can_review,
        submission=submission,
    )
    reviewer = _reviewer_identity(db, actor_id=proof.verified_by)
    correction = payment_proofs_service.get_duplicate_correction(db, proof.id)

    return {
        "proof": proof,
        "account": proof.account,
        "payment": proof.payment,
        "reviewer": reviewer,
        "duplicates": duplicates,
        "file_available": file_available,
        "file_is_image": suffix in _IMAGE_SUFFIXES,
        "file_is_pdf": suffix == ".pdf",
        "review_actions": review_actions,
        "correction_actions": _duplicate_correction_actions(
            db,
            proof,
            can_correct=can_correct,
        ),
        "correction": correction,
        "review_outcome": proof.status != PaymentProofStatus.submitted,
        "review_readiness_panel": review_readiness_panel(
            proof, duplicates, can_review=can_review
        ),
    }


def file_response_args(db: Session, *, proof_id: str) -> tuple[Path, str] | None:
    """Resolve (path, media_type) for streaming a proof's receipt, or None."""
    proof = payment_proofs_service.get_proof(db, proof_id)
    if not proof:
        return None
    return payment_proofs_service.resolve_proof_file(proof)


def verify_proof(
    db: Session,
    *,
    context: CommandContext,
    proof_id: str,
    verified_by: str,
    amount: str | None,
    review_notes: str | None,
) -> dict[str, object | None]:
    return payment_proofs_service.verify_proof(
        db,
        proof_id,
        context=context,
        verified_by=verified_by,
        amount=(amount or "").strip() or None,
        review_notes=review_notes,
    ).to_dict()


def reject_proof(
    db: Session,
    *,
    context: CommandContext,
    proof_id: str,
    verified_by: str,
    review_notes: str,
) -> dict[str, object | None]:
    return payment_proofs_service.reject_proof(
        db,
        proof_id,
        context=context,
        verified_by=verified_by,
        review_notes=review_notes,
    ).to_dict()


def preview_duplicate_correction(
    db: Session,
    *,
    proof_id: UUID,
    original_proof_id: UUID,
    reason: str,
) -> payment_proofs_service.DuplicateProofCorrectionPreview:
    return payment_proofs_service.preview_duplicate_correction(
        db,
        duplicate_proof_id=proof_id,
        original_proof_id=original_proof_id,
        reason=reason,
    )


def correct_duplicate_payment_proof(
    db: Session,
    *,
    context: CommandContext,
    proof_id: UUID,
    original_proof_id: UUID,
    actor_id: str,
    reason: str,
    preview_fingerprint: str,
) -> payment_proofs_service.DuplicateProofCorrectionResult:
    return payment_proofs_service.correct_duplicate_payment_proof(
        db,
        context=context,
        command=payment_proofs_service.CorrectDuplicatePaymentProofCommand(
            duplicate_proof_id=proof_id,
            original_proof_id=original_proof_id,
            actor_id=actor_id,
            reason=reason,
            preview_fingerprint=preview_fingerprint,
        ),
    )
