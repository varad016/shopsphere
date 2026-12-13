from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, field_validator


def _validate_bcrypt_password_bytes(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    return value


class RegisterRequest(BaseModel):
    """User registration request payload."""

    email: EmailStr
    password: str = Field(min_length=8, max_length=72)
    full_name: str = Field(min_length=1, max_length=200)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return _validate_bcrypt_password_bytes(value)


class LoginRequest(BaseModel):
    """User login request payload."""

    email: EmailStr
    password: str = Field(min_length=1, max_length=72)

    @field_validator("password")
    @classmethod
    def check_password_bytes(cls, value: str) -> str:
        return _validate_bcrypt_password_bytes(value)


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


class CartItemAddRequest(BaseModel):
    """Request payload to add/increment an item in the cart."""

    product_id: UUID
    quantity: int = Field(gt=0, le=1000)


class CartItemUpdateRequest(BaseModel):
    """Request payload to set an item's quantity in the cart."""

    quantity: int = Field(ge=0, le=1000)


class CartItemOut(BaseModel):
    """Enriched line item in a user's cart."""

    product_id: UUID
    name: str
    price_cents: int
    currency: str
    quantity: int
    line_total_cents: int


class CartResponse(BaseModel):
    """Shopping cart response."""

    user_id: UUID
    items: list[CartItemOut]
    total_cents: int
    ttl_seconds: int
