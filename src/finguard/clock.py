"""Clock helper shared by every layer. Components accept a clock so tests can fix time."""

from __future__ import annotations

from datetime import UTC, datetime


def utc_now() -> datetime:
    return datetime.now(UTC)
