from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import enforce_public_rate_limit
from app.db.dependencies import RequestContext, get_current_user, get_request_context
from app.db.session import get_db
from app.models.user import User
from app.schemas.common import APIResponse, ok
from app.schemas.qr_code import (
    PublicQRResolutionResponse,
    StoreQRCodeResponse,
    StoreQRCodeStatusUpdate,
)
from app.services import qr_service

router = APIRouter(tags=["QR Codes"])


@router.post(
    "/stores/{store_id}/qr-code",
    response_model=APIResponse[StoreQRCodeResponse],
    status_code=status.HTTP_201_CREATED,
)
async def create_store_qr_code(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    qr = await qr_service.create_or_get_qr_code(db, current_user, store_id, ctx)
    return ok(qr.model_dump(mode="json"), message="Store QR code ready")


@router.get("/stores/{store_id}/qr-code", response_model=APIResponse[StoreQRCodeResponse])
async def get_store_qr_code(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    qr = await qr_service.get_store_qr_code(db, current_user, store_id)
    return ok(qr.model_dump(mode="json"), message="Store QR code retrieved")


@router.post(
    "/stores/{store_id}/qr-code/regenerate", response_model=APIResponse[StoreQRCodeResponse]
)
async def regenerate_store_qr_code(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    qr = await qr_service.regenerate_store_qr_code(db, current_user, store_id, ctx)
    return ok(
        qr.model_dump(mode="json"), message="Store QR code regenerated; previous token revoked"
    )


@router.post("/stores/{store_id}/qr-code/revoke", response_model=APIResponse[StoreQRCodeResponse])
async def revoke_store_qr_code(
    store_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    qr = await qr_service.revoke_store_qr_code(db, current_user, store_id, ctx)
    return ok(qr.model_dump(mode="json"), message="Store QR code revoked")


@router.patch("/stores/{store_id}/qr-code/status", response_model=APIResponse[StoreQRCodeResponse])
async def update_store_qr_status(
    store_id: uuid.UUID,
    payload: StoreQRCodeStatusUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
    ctx: RequestContext = Depends(get_request_context),
):
    qr = await qr_service.update_qr_status(db, current_user, store_id, payload.status, ctx)
    return ok(qr.model_dump(mode="json"), message="Store QR code status updated")


@router.get("/public/qr/{token}", response_model=APIResponse[PublicQRResolutionResponse])
async def resolve_public_qr(
    token: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    await enforce_public_rate_limit(request, bucket="public-qr")
    info = await qr_service.get_public_qr_info(db, token)
    return ok(info.model_dump(mode="json"), message="QR code resolved")
