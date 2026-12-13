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


class ProductCreateRequest(BaseModel):
    """Admin request payload to create a product."""

    sku: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    description: str = Field(default="")
    price_cents: int = Field(ge=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    category: str = Field(default="General", min_length=1, max_length=100)
    image_url: str = Field(default="", max_length=512)


class ProductUpdateRequest(BaseModel):
    """Admin request payload to update a product."""

    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None)
    price_cents: int | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)
    category: str | None = Field(default=None, min_length=1, max_length=100)
    image_url: str | None = Field(default=None, max_length=512)
    active: bool | None = Field(default=None)


class ProductOut(BaseModel):
    """Product representation."""

    id: UUID
    sku: str
    name: str
    description: str
    price_cents: int
    currency: str
    category: str
    image_url: str
    active: bool
    created_at: datetime
    updated_at: datetime


class ProductListResponse(BaseModel):
    """Paginated product listing response."""

    items: list[ProductOut]
    total: int
    limit: int
    offset: int
