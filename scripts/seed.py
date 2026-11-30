"""Idempotent database seeding script for QueueMate.

Usage:
    uv run python scripts/seed.py
    uv run python scripts/seed.py --with-demo   # Development / staging only
    uv run python scripts/seed.py --with-demo --force   # Explicit override (e.g. demo env in production DB)
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

# Ensure backend root is importable when invoked as a script
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.permissions import BusinessRole, StoreRole
from app.core.security import encrypt_token, generate_opaque_token, hash_password, hash_token
from app.db.session import dispose_engine, get_session_factory
from app.models.audit import PlatformSettings
from app.models.business import Business, BusinessMember
from app.models.enums import (
    BillingInterval,
    BusinessStatus,
    MembershipStatus,
    QRCodeStatus,
    StoreStatus,
    SubscriptionStatus,
    SubscriptionTier,
    TableStatus,
)
from app.models.store import Store, StoreMember, StoreQRCode, StoreSettings
from app.models.subscription import BusinessSubscription, SubscriptionPlan
from app.models.table import RestaurantTable
from app.models.user import User
from app.utils.time import default_opening_hours, utc_now

logger = logging.getLogger("queuemate.seed")

DEFAULT_PLANS = [
    {
        "tier": SubscriptionTier.FREE,
        "name": "Free",
        "description": "Ideal for single-location cafés getting started with QR waitlists.",
        "price": Decimal("0.00"),
        "yearly_price": Decimal("0.00"),
        "maximum_stores": 1,
        "maximum_employees": 3,
        "maximum_monthly_tickets": 500,
        "is_popular": False,
        "features": [
            "1 store location",
            "Permanent store QR code",
            "Up to 500 queue tickets / month",
            "Live queue dashboard & customer mobile tracker",
        ],
    },
    {
        "tier": SubscriptionTier.PRO,
        "name": "Pro",
        "description": "Built for growing restaurant groups managing multiple branches and teams.",
        "price": Decimal("79.00"),
        "yearly_price": Decimal("790.00"),
        "maximum_stores": 5,
        "maximum_employees": 25,
        "maximum_monthly_tickets": 10000,
        "is_popular": True,
        "features": [
            "Up to 5 store locations",
            "Role-based employee management",
            "Visual table floor assignment",
            "Up to 10,000 queue tickets / month",
            "Branch analytics & peak hours",
        ],
    },
    {
        "tier": SubscriptionTier.ENTERPRISE,
        "name": "Enterprise",
        "description": "Full multi-store control, high capacity, and priority support.",
        "price": Decimal("249.00"),
        "yearly_price": Decimal("2490.00"),
        "maximum_stores": 50,
        "maximum_employees": 200,
        "maximum_monthly_tickets": 100000,
        "is_popular": False,
        "features": [
            "Up to 50 store locations",
            "Multi-store managers & unlimited queues",
            "100,000+ monthly queue tickets",
            "Audit exports & SLA priority support",
        ],
    },
]


async def seed_database(*, with_demo: bool = False, force: bool = False) -> None:
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    session_factory = get_session_factory()

    if with_demo and settings.is_production and not force:
        raise RuntimeError(
            "Refusing to seed demo accounts with known passwords in production. "
            "Pass --force to override explicitly."
        )

    async with session_factory() as db:
        # 1. Platform Settings singleton
        platform = await db.scalar(select(PlatformSettings).limit(1))
        if platform is None:
            db.add(PlatformSettings())
            logger.info("Created default platform settings")

        # 2. Subscription Plans (idempotent upsert by tier)
        plans_by_tier: dict[SubscriptionTier, SubscriptionPlan] = {}
        for spec in DEFAULT_PLANS:
            existing = await db.scalar(
                select(SubscriptionPlan).where(SubscriptionPlan.tier == spec["tier"])
            )
            if existing is None:
                plan = SubscriptionPlan(
                    tier=spec["tier"],
                    name=spec["name"],
                    description=spec["description"],
                    price=spec["price"],
                    yearly_price=spec["yearly_price"],
                    billing_interval=BillingInterval.MONTHLY,
                    maximum_stores=spec["maximum_stores"],
                    maximum_employees=spec["maximum_employees"],
                    maximum_monthly_tickets=spec["maximum_monthly_tickets"],
                    features=spec["features"],
                    is_active=True,
                    is_popular=spec["is_popular"],
                )
                db.add(plan)
                await db.flush()
                plans_by_tier[spec["tier"]] = plan
                logger.info("Seeded subscription plan: %s", plan.name)
            else:
                plans_by_tier[spec["tier"]] = existing

        # 3. Optional Initial Super Admin (requires explicit environment credentials)
        if settings.INITIAL_SUPER_ADMIN_EMAIL and settings.INITIAL_SUPER_ADMIN_PASSWORD:
            admin_email = settings.INITIAL_SUPER_ADMIN_EMAIL.strip().lower()
            admin = await db.scalar(select(User).where(User.email == admin_email))
            if admin is None:
                db.add(
                    User(
                        full_name="QueueMate Super Admin",
                        email=admin_email,
                        hashed_password=hash_password(settings.INITIAL_SUPER_ADMIN_PASSWORD),
                        is_active=True,
                        is_verified=True,
                        is_superuser=True,
                    )
                )
                logger.info("Seeded initial Super Admin: %s", admin_email)
            elif force:
                admin.hashed_password = hash_password(settings.INITIAL_SUPER_ADMIN_PASSWORD)
                logger.info("Reset initial Super Admin password: %s", admin_email)
            else:
                logger.info("Initial Super Admin already exists: %s", admin_email)
        else:
            logger.info(
                "Skipping Super Admin creation (set INITIAL_SUPER_ADMIN_EMAIL and INITIAL_SUPER_ADMIN_PASSWORD to create)"
            )

        # 4. Optional Development Demo Tenant ("Brew & Bean Group")
        if with_demo:
            await _seed_demo_tenant(db, plans_by_tier[SubscriptionTier.PRO], force=force)

        await db.commit()
    await dispose_engine()
    logger.info("Database seeding completed successfully")


async def _seed_demo_tenant(db, pro_plan: SubscriptionPlan, *, force: bool = False) -> None:
    settings = get_settings()
    demo_pw = "DemoPass123!"

    owner = await db.scalar(select(User).where(User.email == "owner@brewandbean.com"))
    if owner is None:
        owner = User(
            full_name="Elena Vasquez",
            email="owner@brewandbean.com",
            phone_number="+1 415-555-0101",
            hashed_password=hash_password(demo_pw),
            is_active=True,
            is_verified=True,
        )
        db.add(owner)
        await db.flush()
    elif force:
        owner.hashed_password = hash_password(demo_pw)
        owner.is_active = True
        owner.is_verified = True

    manager = await db.scalar(select(User).where(User.email == "marcus@brewandbean.com"))
    if manager is None:
        manager = User(
            full_name="Marcus Chen",
            email="marcus@brewandbean.com",
            phone_number="+1 415-555-0115",
            hashed_password=hash_password(demo_pw),
            is_active=True,
            is_verified=True,
        )
        db.add(manager)
        await db.flush()
    elif force:
        manager.hashed_password = hash_password(demo_pw)
        manager.is_active = True
        manager.is_verified = True

    cashier = await db.scalar(select(User).where(User.email == "sofia@brewandbean.com"))
    if cashier is None:
        cashier = User(
            full_name="Sofia Morales",
            email="sofia@brewandbean.com",
            phone_number="+1 415-555-0128",
            hashed_password=hash_password(demo_pw),
            is_active=True,
            is_verified=True,
        )
        db.add(cashier)
        await db.flush()
    elif force:
        cashier.hashed_password = hash_password(demo_pw)
        cashier.is_active = True
        cashier.is_verified = True

    business = await db.scalar(select(Business).where(Business.slug == "brew-and-bean"))
    if business is None:
        business = Business(
            name="Brew & Bean Group",
            slug="brew-and-bean",
            logo_text="BB",
            brand_color="#2563eb",
            email="owner@brewandbean.com",
            phone_number="+1 415-555-0101",
            address="420 Embarcadero Way, San Francisco, CA",
            industry="Specialty Café & Bistro",
            status=BusinessStatus.ACTIVE,
        )
        db.add(business)
        await db.flush()

        db.add_all(
            [
                BusinessMember(
                    business_id=business.id,
                    user_id=owner.id,
                    role=BusinessRole.BUSINESS_OWNER,
                    status=MembershipStatus.ACTIVE,
                ),
                BusinessMember(
                    business_id=business.id,
                    user_id=manager.id,
                    role=BusinessRole.STORE_MANAGER,
                    status=MembershipStatus.ACTIVE,
                ),
                BusinessMember(
                    business_id=business.id,
                    user_id=cashier.id,
                    role=BusinessRole.CASHIER,
                    status=MembershipStatus.ACTIVE,
                ),
                BusinessSubscription(
                    business_id=business.id,
                    subscription_plan_id=pro_plan.id,
                    status=SubscriptionStatus.ACTIVE,
                    billing_interval=BillingInterval.MONTHLY,
                    starts_at=utc_now(),
                    expires_at=utc_now() + timedelta(days=30),
                ),
            ]
        )

        demo_stores = [
            (
                "Brew & Bean — Riverside",
                "BBR",
                "A",
                "420 Embarcadero Way, Suite 100",
                "San Francisco, CA",
            ),
            (
                "Brew & Bean — Central",
                "BBC",
                "B",
                "215 Market Street, Ground Floor",
                "San Francisco, CA",
            ),
        ]
        for s_name, s_code, prefix, addr, city in demo_stores:
            store = Store(
                business_id=business.id,
                name=s_name,
                store_code=s_code,
                address=addr,
                city=city,
                timezone="America/Los_Angeles",
                opening_hours=default_opening_hours(),
                status=StoreStatus.OPEN,
            )
            db.add(store)
            await db.flush()

            db.add_all(
                [
                    StoreMember(
                        store_id=store.id,
                        user_id=manager.id,
                        role=StoreRole.STORE_MANAGER,
                        status=MembershipStatus.ACTIVE,
                    ),
                    StoreMember(
                        store_id=store.id,
                        user_id=cashier.id,
                        role=StoreRole.CASHIER,
                        status=MembershipStatus.ACTIVE,
                    ),
                    StoreSettings(
                        store_id=store.id,
                        queue_prefix=prefix,
                        maximum_queue_size=60,
                        default_estimated_wait_minutes=5,
                        welcome_message=f"Welcome to {s_name}! Track your live spot in line right here.",
                    ),
                ]
            )

            raw_qr = generate_opaque_token(24)
            db.add(
                StoreQRCode(
                    store_id=store.id,
                    token_hash=hash_token(raw_qr),
                    encrypted_token=encrypt_token(raw_qr, settings),
                    status=QRCodeStatus.ACTIVE,
                )
            )

            for idx, (cap, zone) in enumerate(
                [(2, "Window"), (2, "Window"), (4, "Main Hall"), (4, "Main Hall"), (6, "Patio")],
                start=1,
            ):
                db.add(
                    RestaurantTable(
                        store_id=store.id,
                        table_number=f"Table {idx:02d}",
                        capacity=cap,
                        zone=zone,
                        status=TableStatus.AVAILABLE,
                    )
                )
        logger.info("Seeded development demo tenant 'Brew & Bean Group'")


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed QueueMate PostgreSQL database")
    parser.add_argument(
        "--with-demo",
        action="store_true",
        help="Include demo business, stores, employees, and tables (non-production only)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow known demo passwords in production and reset seeded account passwords",
    )
    args = parser.parse_args()
    asyncio.run(seed_database(with_demo=args.with_demo, force=args.force))


if __name__ == "__main__":
    main()
