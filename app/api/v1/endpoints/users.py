from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.dependencies import get_current_user
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import UpdateProfileRequest, UserProfileResponse
from app.schemas.common import APIResponse, ok
from app.services import auth_service

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("/me", response_model=APIResponse[UserProfileResponse])
async def get_profile(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await auth_service.build_user_profile(db, current_user)
    return ok(profile.model_dump(mode="json"), message="User profile retrieved")


@router.patch("/me", response_model=APIResponse[UserProfileResponse])
async def update_my_profile(
    payload: UpdateProfileRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    profile = await auth_service.update_profile(db, current_user, payload)
    return ok(profile.model_dump(mode="json"), message="User profile updated")
