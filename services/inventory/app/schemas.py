from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class StockUpsertRequest(BaseModel):
    """Payload for setting available stock for a product."""

    available: int = Field(ge=0)


class StockResponse(BaseModel):
    """Current stock levels for a product."""

    product_id: UUID
    available: int
    reserved: int
    updated_at: datetime


class ReserveItemIn(BaseModel):
    """Single item requested for reservation."""

    product_id: UUID
    quantity: int = Field(gt=0)


class ReserveRequest(BaseModel):
    """Reservation request payload."""

    order_id: UUID
    items: list[ReserveItemIn] = Field(min_length=1)

    @model_validator(mode="after")
    def normalize_items(self) -> "ReserveRequest":
        merged: dict[UUID, int] = {}
        for item in self.items:
            merged[item.product_id] = merged.get(item.product_id, 0) + item.quantity
        self.items = [
            ReserveItemIn(product_id=pid, quantity=merged[pid])
            for pid in sorted(merged.keys(), key=str)
        ]
        return self


class ReserveItemOut(BaseModel):
    """Reserved item returned in reservation response."""

    product_id: UUID
    quantity: int


class ReserveResponse(BaseModel):
    """Response returned by POST /internal/inventory/reserve."""

    order_id: UUID
    status: str
    items: list[ReserveItemOut]


class OrderActionRequest(BaseModel):
    """Payload for commit and release endpoints."""

    order_id: UUID


class OrderActionResponse(BaseModel):
    """Response for commit and release endpoints."""

    order_id: UUID
    status: str
