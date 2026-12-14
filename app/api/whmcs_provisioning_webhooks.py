"""HTTP adapter for signed WHMCS provisioning observations."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.db import get_db
from app.services.owner_commands import CommandContext
from app.services.sales import whmcs_provisioning as provisioning

router = APIRouter(prefix="/webhooks/whmcs", tags=["whmcs-provisioning"])
MAX_BODY_BYTES = 4096
_ERROR_STATUS = {
    "sales.whmcs_provisioning.unavailable": 503,
    "sales.whmcs_provisioning.invalid_signature": 401,
    "sales.whmcs_provisioning.invalid_delivery": 400,
    "sales.whmcs_provisioning.invalid_payload": 422,
    "sales.whmcs_provisioning.delivery_conflict": 409,
}


@router.post(
    "/provisioning/{binding_id}", response_model=provisioning.ProvisioningReceipt
)
async def receive_whmcs_provisioning(
    binding_id: UUID, request: Request, db: Session = Depends(get_db)
) -> provisioning.ProvisioningReceipt:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].lower()
        != "application/json"
    ):
        raise HTTPException(status_code=415, detail="Expected application/json")
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail="WHMCS payload is too large")
        body.extend(chunk)
    delivery_id = request.headers.get("X-Dotmac-Delivery", "").strip()
    try:
        return provisioning.receive_provisioning(
            db,
            command=provisioning.ReceiveProvisioningCommand(
                context=CommandContext.system(
                    actor=f"integration-binding:{binding_id}",
                    scope="sales.whmcs_provisioning",
                    reason="Record signed WHMCS provisioning evidence",
                ),
                binding_id=binding_id,
                delivery_id=delivery_id,
                signature=request.headers.get("X-Dotmac-Signature", ""),
                body=bytes(body),
            ),
        )
    except provisioning.ProvisioningIntakeError as exc:
        raise HTTPException(
            status_code=_ERROR_STATUS[exc.code], detail=exc.message
        ) from exc
