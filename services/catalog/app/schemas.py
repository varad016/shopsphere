from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


class RegisterRequest(BaseModel):
    """User registration request payload."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=1, max_length=200)


class LoginRequest(BaseModel):
    """User login request payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    """Public user representation."""

    id: UUID
    email: str
    full_name: str
    role: str
    created_at: datetime


class AuthResponse(BaseModel):
    """Authentication response with JWT and user details."""

    user: UserOut
    access_token: str
    token_type: str = "bearer"
