"""Canonical JSON serialisation and stable hashing.

Evidence IDs, playbook integrity hashes and the audit hash chain all rely on the same
byte-for-byte canonical form, so it lives in one place.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from pathlib import PurePath
from typing import Any

from pydantic import BaseModel


def to_jsonable(value: Any) -> Any:
    """Convert a value into plain JSON-compatible Python objects."""
    if isinstance(value, BaseModel):
        return to_jsonable(value.model_dump(mode="json"))
    if isinstance(value, Enum):
        return to_jsonable(value.value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, PurePath):
        return value.as_posix()
    if isinstance(value, dict):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((to_jsonable(v) for v in value), key=canonical_json)
    if hasattr(value, "item") and callable(value.item):
        return to_jsonable(value.item())
    return value


def canonical_json(value: Any) -> str:
    """Serialise to a deterministic JSON string (sorted keys, no whitespace)."""
    return json.dumps(
        to_jsonable(value),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def stable_numbers(value: Any) -> Any:
    """Integral floats become ints in a JSON-compatible value.

    A store that keeps 1.0 and 1 apart and one that does not would otherwise hash and compare the
    same payload differently after a round trip.
    """
    if isinstance(value, float) and value.is_integer() and abs(value) < 2**53:
        return int(value)
    if isinstance(value, dict):
        return {key: stable_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [stable_numbers(item) for item in value]
    return value


def sha256_hex(value: Any) -> str:
    """Return the SHA-256 hex digest of a string, bytes or canonical-JSON value."""
    if isinstance(value, bytes):
        data = value
    elif isinstance(value, str):
        data = value.encode("utf-8")
    else:
        data = canonical_json(value).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def short_hash(value: Any, length: int = 12) -> str:
    """Return a truncated SHA-256 digest for human-friendly stable identifiers."""
    return sha256_hex(value)[:length]
