"""Initial inventory schema tables.

Revision ID: 0001_initial_inventory
Revises:
Create Date: 2026-12-13

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.config import get_settings

revision: str = "0001_initial_inventory"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    schema = get_settings().db_schema
    op.execute(sa.text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))

    op.create_table(
        "stock_items",
        sa.Column("product_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("available", sa.Integer(), nullable=False),
        sa.Column("reserved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("available >= 0", name="ck_stock_items_available_non_neg"),
        sa.CheckConstraint("reserved >= 0", name="ck_stock_items_reserved_non_neg"),
        sa.PrimaryKeyConstraint("product_id"),
        schema=schema,
    )

    op.create_table(
        "reservations",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("order_id"),
        schema=schema,
    )

    op.create_table(
        "reservation_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("reservation_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("product_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.CheckConstraint("quantity > 0", name="ck_reservation_items_quantity_pos"),
        sa.ForeignKeyConstraint(
            ["reservation_id"],
            [f"{schema}.reservations.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "reservation_id",
            "product_id",
            name="uq_reservation_items_res_product",
        ),
        schema=schema,
    )


def downgrade() -> None:
    schema = get_settings().db_schema
    op.drop_table("reservation_items", schema=schema)
    op.drop_table("reservations", schema=schema)
    op.drop_table("stock_items", schema=schema)
