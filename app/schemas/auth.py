from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.core.permissions import UserRole
from app.schemas.common import ORMModel


class RegisterRequest(BaseModel):
    full_name: str = Field(min_length=2, max_length=120)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    phone_number: str | None = Field(default=None, max_length=32)
    business_name: str | None = Field(default=None, min_length=2, max_length=160)
    business_address: str | None = Field(default=None, max_length=500)
    business_industry: str | None = Field(default=None, max_length=120)
    timezone: str = Field(default="UTC", max_length=64)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=16, max_length=512)


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, min_length=16, max_length=512)
    revoke_all: bool = False


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)
    new_password: str = Field(min_length=8, max_length=128)


class VerifyEmailRequest(BaseModel):
    token: str = Field(min_length=16, max_length=512)


class DeactivateAccountRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)


class UpdateProfileRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=120)
    phone_number: str | None = Field(default=None, max_length=32)
    profile_image: str | None = Field(default=None, max_length=1024)


class UserMembershipSummary(BaseModel):
    business_id: uuid.UUID
    business_name: str
    role: str
    status: str


class UserStoreAssignmentSummary(BaseModel):
    store_id: uuid.UUID
    business_id: uuid.UUID
    store_name: str
    role: str
    status: str


class UserProfileResponse(ORMModel):
    id: uuid.UUID
    full_name: str
    email: EmailStr
    phone_number: str | None = None
    profile_image: str | None = None
    is_active: bool
    is_verified: bool
    is_superuser: bool
    primary_role: UserRole = UserRole.CUSTOMER
    memberships: list[UserMembershipSummary] = Field(default_factory=list)
    store_assignments: list[UserStoreAssignmentSummary] = Field(default_factory=list)
    last_login_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TokenPairResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int


class AuthResponse(BaseModel):
    user: UserProfileResponse
    tokens: TokenPairResponse
    onboarding: dict[str, str] | None = None


class SessionInfoResponse(ORMModel):
    id: uuid.UUID
    ip_address: str | None = None
    user_agent: str | None = None
    expires_at: datetime
    created_at: datetime
