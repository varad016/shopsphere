"""Initial orders schema tables.

Revision ID: 0001_initial_orders
Revises:
Create Date: 2026-12-13

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.config import get_settings

revision: str = "0001_initial_orders"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    schema = get_settings().db_schema
    op.execute(sa.text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))

    op.create_table(
        "orders",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("payment_status", sa.String(length=32), nullable=False, server_default="PENDING"),
        sa.Column("stock_status", sa.String(length=32), nullable=False, server_default="NONE"),
        sa.Column("event_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("event_status", sa.String(length=32), nullable=False, server_default="NONE"),
        sa.Column("total_amount_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("failure_reason", sa.Text(), nullable=True),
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
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("total_amount_cents >= 0", name="ck_orders_total_non_neg"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_orders_user_idempotency"),
        schema=schema,
    )

    op.create_index(
        "ix_orders_status_updated_at",
        "orders",
        ["status", "updated_at"],
        schema=schema,
    )
    op.create_index("ix_orders_stock_status", "orders", ["stock_status"], schema=schema)
    op.create_index("ix_orders_event_status", "orders", ["event_status"], schema=schema)

    op.create_table(
        "order_items",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("order_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("product_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("product_name", sa.String(length=255), nullable=False),
        sa.Column("unit_price_cents", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("line_total_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint("unit_price_cents >= 0", name="ck_order_items_price_non_neg"),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_pos"),
        sa.CheckConstraint("line_total_cents >= 0", name="ck_order_items_line_total_non_neg"),
        sa.ForeignKeyConstraint(
            ["order_id"],
            [f"{schema}.orders.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        schema=schema,
    )


def downgrade() -> None:
    schema = get_settings().db_schema
    op.drop_table("order_items", schema=schema)
    op.drop_index("ix_orders_event_status", table_name="orders", schema=schema)
    op.drop_index("ix_orders_stock_status", table_name="orders", schema=schema)
    op.drop_index("ix_orders_status_updated_at", table_name="orders", schema=schema)
    op.drop_table("orders", schema=schema)
