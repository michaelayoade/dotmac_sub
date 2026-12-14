"""Signed, inbound-only WHMCS provisioning transport."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from app.services.integrations.manifest import ConnectorManifest
from app.services.integrations.runtime import (
    HealthResult,
    OperationEnvelope,
    OperationResult,
    OperationStatus,
    ValidationResult,
)

WHMCS_PROVISIONING_CONNECTOR = "whmcs.provisioning.http"
WHMCS_PROVISIONING_CAPABILITY = "sales.whmcs_provisioning.receive.v1"


class WhmcsProvisioningRunner:
    def validate(
        self,
        *,
        manifest: ConnectorManifest,
        config: Mapping[str, object],
        secret_material: Mapping[str, str],
    ) -> ValidationResult:
        valid = bool(secret_material.get("webhook_signing_secret"))
        return ValidationResult(
            valid=valid,
            error_codes=() if valid else ("webhook_signing_secret_missing",),
        )

    def execute(
        self,
        envelope: OperationEnvelope,
        *,
        config: Mapping[str, object],
        secret_material: Mapping[str, str],
    ) -> OperationResult:
        return OperationResult(
            operation_id=envelope.operation_id,
            status=OperationStatus.rejected,
            error_code="inbound_only_capability",
        )

    def health(
        self,
        *,
        manifest: ConnectorManifest,
        config: Mapping[str, object],
        secret_material: Mapping[str, str],
    ) -> HealthResult:
        validation = self.validate(
            manifest=manifest, config=config, secret_material=secret_material
        )
        return HealthResult(status="healthy" if validation.valid else "misconfigured")

    def cancel(self, operation_id: UUID) -> bool:
        return False
