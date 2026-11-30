from __future__ import annotations

import re
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def utc_now() -> datetime:
    return datetime.now(UTC)


def resolve_timezone(tz_name: str | None) -> ZoneInfo:
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except ZoneInfoNotFoundError:
            pass
    return ZoneInfo("UTC")


def get_store_local_date(tz_name: str | None, now: datetime | None = None) -> date:
    current = now or utc_now()
    return current.astimezone(resolve_timezone(tz_name)).date()


def slugify(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned or "business"


def default_opening_hours() -> list[dict[str, object]]:
    return [
        {"day": "Monday", "open": "08:00", "close": "21:00", "is_closed": False},
        {"day": "Tuesday", "open": "08:00", "close": "21:00", "is_closed": False},
        {"day": "Wednesday", "open": "08:00", "close": "21:00", "is_closed": False},
        {"day": "Thursday", "open": "08:00", "close": "22:00", "is_closed": False},
        {"day": "Friday", "open": "08:00", "close": "23:00", "is_closed": False},
        {"day": "Saturday", "open": "09:00", "close": "23:00", "is_closed": False},
        {"day": "Sunday", "open": "09:00", "close": "20:00", "is_closed": False},
    ]
