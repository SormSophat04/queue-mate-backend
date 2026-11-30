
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
from pathlib import Path

# Ensure backend root is importable when invoked as a script
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.seed import DEFAULT_PLANS, seed_database_in_session
from app.db.session import dispose_engine, get_session_factory

__all__ = ["DEFAULT_PLANS", "seed_database", "main"]

logger = logging.getLogger("queuemate.seed")


async def seed_database(*, with_demo: bool = False, force: bool = False) -> None:
    settings = get_settings()
    configure_logging(settings.LOG_LEVEL)
    session_factory = get_session_factory()

    async with session_factory() as db:
        await seed_database_in_session(db, settings=settings, with_demo=with_demo, force=force)

    await dispose_engine()
    logger.info("Database seeding completed successfully")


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
