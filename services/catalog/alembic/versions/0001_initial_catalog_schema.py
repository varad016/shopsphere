"""Initial catalog schema tables.

Revision ID: 0001_initial_catalog
Revises:
Create Date: 2026-12-13

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.config import get_settings

revision: str = "0001_initial_catalog"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    schema = get_settings().db_schema
    op.execute(sa.text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))

    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False, server_default="customer"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
        schema=schema,
    )

    op.create_table(
        "products",
        sa.Column("id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("price_cents", sa.Integer(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False, server_default="USD"),
        sa.Column("category", sa.String(length=100), nullable=False, server_default="General"),
        sa.Column("image_url", sa.String(length=512), nullable=False, server_default=""),
        sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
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
        sa.CheckConstraint("price_cents >= 0", name="ck_catalog_products_price_non_neg"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("sku"),
        schema=schema,
    )

    op.create_index("ix_catalog_products_category", "products", ["category"], schema=schema)
    op.create_index("ix_catalog_products_active", "products", ["active"], schema=schema)


def downgrade() -> None:
    schema = get_settings().db_schema
    op.drop_index("ix_catalog_products_active", table_name="products", schema=schema)
    op.drop_index("ix_catalog_products_category", table_name="products", schema=schema)
    op.drop_table("products", schema=schema)
    op.drop_table("users", schema=schema)
