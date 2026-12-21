"""The only place that reads the time, so tests can move it."""
from datetime import datetime, timezone

_override: datetime | None = None


def now() -> datetime:
    """Always UTC, so values stored in SQLite (which drops tzinfo) read back correctly."""
    return (_override or datetime.now(timezone.utc)).astimezone(timezone.utc)


def set_now(value: datetime | None) -> None:
    """Tests only: freeze the clock at `value`, or pass None to unfreeze."""
    global _override
    _override = value


def aware(dt: datetime) -> datetime:
    """SQLite drops tzinfo; stored times are always UTC."""
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
