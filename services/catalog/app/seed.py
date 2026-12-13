import asyncio
import logging
from dataclasses import dataclass
from uuid import UUID, uuid5

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import get_settings
from app.db import dispose_engine, get_session_factory
from app.logging_config import configure_logging
from app.models import Product, User, UserRole
from app.security import hash_password, normalize_email

logger = logging.getLogger(__name__)

SHOPSPHERE_PRODUCT_NAMESPACE = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")


@dataclass(frozen=True)
class SeedProductSpec:
    sku: str
    name: str
    description: str
    price_cents: int
    category: str
    image_url: str


SEED_PRODUCTS: tuple[SeedProductSpec, ...] = (
    SeedProductSpec(
        sku="SHOP-001",
        name="Wireless Mechanical Keyboard",
        description="Compact 75% tactile mechanical keyboard with dual wireless connectivity.",
        price_cents=12900,
        category="Electronics",
        image_url="/assets/keyboard.svg",
    ),
    SeedProductSpec(
        sku="SHOP-002",
        name="Ergonomic Vertical Mouse",
        description="Precision wireless mouse angled for natural wrist posture.",
        price_cents=6900,
        category="Electronics",
        image_url="/assets/mouse.svg",
    ),
    SeedProductSpec(
        sku="SHOP-003",
        name="USB-C 100W GaN Charger",
        description="Three-port fast charging adapter for laptops and mobile devices.",
        price_cents=5400,
        category="Accessories",
        image_url="/assets/charger.svg",
    ),
    SeedProductSpec(
        sku="SHOP-004",
        name="27-Inch 4K IPS Monitor",
        description="Color-calibrated UHD display with USB-C video and power delivery.",
        price_cents=39900,
        category="Electronics",
        image_url="/assets/monitor.svg",
    ),
    SeedProductSpec(
        sku="SHOP-005",
        name="Insulated Steel Desk Mug",
        description="Double-wall vacuum stainless steel mug with spill-resistant lid.",
        price_cents=2800,
        category="Workspace",
        image_url="/assets/mug.svg",
    ),
    SeedProductSpec(
        sku="SHOP-006",
        name="Noise-Canceling Studio Headphones",
        description="Over-ear ANC headphones with 40-hour battery life and spatial audio.",
        price_cents=24900,
        category="Audio",
        image_url="/assets/headphones.svg",
    ),
    SeedProductSpec(
        sku="SHOP-007",
        name="Wool Felt Desk Mat",
        description="900x400mm minimalist merino-blend desk pad for keyboard and mouse.",
        price_cents=3500,
        category="Workspace",
        image_url="/assets/deskmat.svg",
    ),
    SeedProductSpec(
        sku="SHOP-008",
        name="Aluminum Laptop Riser",
        description="Anodized CNC aluminum stand elevating laptops to eye level.",
        price_cents=4900,
        category="Accessories",
        image_url="/assets/riser.svg",
    ),
)


def product_id_for_sku(sku: str) -> UUID:
    """Derive the deterministic product UUIDv5 shared with the inventory service."""
    return uuid5(SHOPSPHERE_PRODUCT_NAMESPACE, sku)


async def seed_catalog(session_factory: async_sessionmaker[AsyncSession]) -> dict[str, int]:
    """Insert missing seed products (and optional admin user) idempotently."""
    settings = get_settings()
    inserted_products = 0
    inserted_users = 0

    async with session_factory() as session:
        async with session.begin():
            existing_ids = set(
                (await session.execute(select(Product.id))).scalars().all()
            )
            for spec in SEED_PRODUCTS:
                pid = product_id_for_sku(spec.sku)
                if pid not in existing_ids:
                    session.add(
                        Product(
                            id=pid,
                            sku=spec.sku,
                            name=spec.name,
                            description=spec.description,
                            price_cents=spec.price_cents,
                            currency="USD",
                            category=spec.category,
                            image_url=spec.image_url,
                            active=True,
                        )
                    )
                    inserted_products += 1

            if settings.seed_admin_email and settings.seed_admin_password:
                admin_email = normalize_email(settings.seed_admin_email)
                existing_admin = (
                    await session.execute(select(User).where(User.email == admin_email))
                ).scalar_one_or_none()
                if existing_admin is None:
                    session.add(
                        User(
                            email=admin_email,
                            password_hash=await hash_password(settings.seed_admin_password),
                            full_name=settings.seed_admin_name,
                            role=UserRole.ADMIN,
                        )
                    )
                    inserted_users += 1

    return {"products_inserted": inserted_products, "users_inserted": inserted_users}


async def _main() -> None:
    settings = get_settings()
    configure_logging(service_name=settings.service_name, log_level=settings.log_level)
    try:
        result = await seed_catalog(get_session_factory())
        logger.info("Catalog seed completed", extra=result)
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())
