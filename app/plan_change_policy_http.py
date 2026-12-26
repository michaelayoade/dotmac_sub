"""HTTP projection of the shared plan-change policy contract."""

from fastapi import HTTPException

from app.services.plan_change_policy import (
    PlanChangePolicyRejected,
    PlanChangeViolationCode,
)


def plan_change_policy_http_error(error: PlanChangePolicyRejected) -> HTTPException:
    status_code = 409
    if error.code is PlanChangeViolationCode.missing_offer:
        status_code = 404
    elif error.code is PlanChangeViolationCode.insufficient_funding:
        status_code = 402
    violations = [violation.as_dict() for violation in error.violations]
    return HTTPException(
        status_code=status_code,
        detail={
            **error.violations[0].as_dict(),
            "violations": violations,
            "details": {"next_action": error.next_action, "violations": violations},
        },
    )
