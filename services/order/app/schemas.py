from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

MAX_ORDER_ITEMS = 20


class OrderItemIn(BaseModel):
    """Single item requested in checkout."""

    product_id: UUID
    quantity: int = Field(gt=0, le=1000)


class CreateOrderRequest(BaseModel):
    """Checkout request payload."""

    items: list[OrderItemIn] = Field(min_length=1)

    @model_validator(mode="after")
    def normalize_and_limit_items(self) -> "CreateOrderRequest":
        merged: dict[UUID, int] = {}
        for item in self.items:
            merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity
        if len(merged) > MAX_ORDER_ITEMS:
            raise ValueError(f"Order cannot exceed {MAX_ORDER_ITEMS} distinct items")
        self.items = [
            OrderItemIn(product_id=pid, quantity=merged[pid])
            for pid in sorted(merged.keys(), key=str)
        ]
        return self


class OrderItemOut(BaseModel):
    """Order line item response."""

    product_id: UUID
    product_name: str
    unit_price_cents: int
    quantity: int
    line_total_cents: int


class OrderOut(BaseModel):
    """Order response schema."""

    id: UUID
    user_id: UUID
    idempotency_key: str
    status: str
    payment_status: str
    stock_status: str
    event_status: str
    total_amount_cents: int
    currency: str
    failure_reason: str | None
    items: list[OrderItemOut]
    created_at: datetime
    updated_at: datetime


class OrderListResponse(BaseModel):
    """Paginated order history response."""

    items: list[OrderOut]
    total: int
    limit: int
    offset: int
