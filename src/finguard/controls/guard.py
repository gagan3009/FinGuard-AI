"""Synthetic-first data guard.

The guard refuses data that does not look synthetic. It runs when the lakehouse source loads,
from the CLI over repository content, and in CI. Pattern checks are defence in depth; the
dataset manifest and the SYN- identifier prefix are the primary markers.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from finguard.errors import DataGuardError

SYNTHETIC_ID_PREFIX = "SYN-"
RESERVED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
RESERVED_EMAIL_SUFFIXES = (".test", ".example", ".invalid", ".localhost")
FICTION_PHONE = re.compile(r"555[-. ]?01\d\d")

PAN_RE = re.compile(r"(?<![\w-])(?:\d[ -]?){13,19}(?![\w-])")
SSN_RE = re.compile(r"(?<![\w-])\d{3}-\d{2}-\d{4}(?![\w-])")
IBAN_RE = re.compile(r"(?<![\w-])[A-Z]{2}\d{2}[A-Z0-9]{11,30}(?![\w-])")
EMAIL_RE = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,})")
PHONE_RE = re.compile(r"(?<![\w-])\+?\d{1,3}[-. ]\(?\d{3}\)?[-. ]\d{3,4}(?:[-. ]\d{4})?(?![\w-])")
IPV4_RE = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
TEST_NETS = tuple(
    ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")
)

TEXT_SUFFIXES = {".md", ".txt", ".yaml", ".yml", ".json", ".csv", ".py", ".ts", ".tsx", ".bicep"}


@dataclass(frozen=True)
class GuardViolation:
    rule: str
    location: str
    detail: str


def _luhn_ok(digits: str) -> bool:
    total, parity = 0, len(digits) % 2
    for i, ch in enumerate(digits):
        d = int(ch)
        if i % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _iban_ok(value: str) -> bool:
    rearranged = value[4:] + value[:4]
    numeric = "".join(str(int(c, 36)) for c in rearranged)
    return int(numeric) % 97 == 1


def _email_ok(domain: str) -> bool:
    domain = domain.lower()
    return domain in RESERVED_EMAIL_DOMAINS or domain.endswith(RESERVED_EMAIL_SUFFIXES)


def _ip_ok(raw: str) -> bool:
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return True
    return ip.is_private or ip.is_loopback or any(ip in net for net in TEST_NETS)


def scan_text(text: str, location: str = "") -> list[GuardViolation]:
    """Return violations for real-looking personal data patterns inside a text value."""
    found: list[GuardViolation] = []
    for m in PAN_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            found.append(GuardViolation("pan", location, "Luhn-valid card number pattern"))
    for _ in SSN_RE.finditer(text):
        found.append(GuardViolation("ssn", location, "national-identifier pattern"))
    for m in IBAN_RE.finditer(text):
        if _iban_ok(m.group()):
            found.append(GuardViolation("iban", location, "valid IBAN pattern"))
    for m in EMAIL_RE.finditer(text):
        if not _email_ok(m.group(1)):
            found.append(GuardViolation("email", location, f"non-reserved domain {m.group(1)}"))
    for m in PHONE_RE.finditer(text):
        if not FICTION_PHONE.search(m.group()):
            found.append(GuardViolation("phone", location, "phone number outside fiction range"))
    for m in IPV4_RE.finditer(text):
        if not _ip_ok(m.group()):
            found.append(GuardViolation("ip", location, "public IPv4 address"))
    return found


def scan_path(root: Path) -> list[GuardViolation]:
    """Scan text files below root (or a single file) for real-looking personal data."""
    files = [root] if root.is_file() else [p for p in root.rglob("*") if p.is_file()]
    found: list[GuardViolation] = []
    for path in files:
        if (
            path.suffix.lower() not in TEXT_SUFFIXES
            or ".venv" in path.parts
            or "node_modules" in path.parts
        ):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        found.extend(scan_text(text, str(path)))
    return found


def check_manifest(manifest: dict[str, Any]) -> list[GuardViolation]:
    if manifest.get("synthetic") is not True:
        return [GuardViolation("manifest", "manifest.json", "dataset is not declared synthetic")]
    return []


def check_ids(table: str, ids: Iterable[str]) -> list[GuardViolation]:
    bad = [i for i in ids if not str(i).startswith(SYNTHETIC_ID_PREFIX)]
    if bad:
        return [GuardViolation("id_prefix", table, f"{len(bad)} identifiers lack the SYN- prefix")]
    return []


def check_rows(table: str, rows: Iterable[dict[str, Any]]) -> list[GuardViolation]:
    found: list[GuardViolation] = []
    for row in rows:
        for key, value in row.items():
            if isinstance(value, str) and value:
                found.extend(scan_text(value, f"{table}.{key}"))
        if len(found) > 20:
            break
    return found


def enforce(violations: list[GuardViolation]) -> None:
    """Raise DataGuardError when any violation exists."""
    if violations:
        sample = "; ".join(f"{v.rule}@{v.location}: {v.detail}" for v in violations[:5])
        raise DataGuardError(
            f"Data guard refused the data ({len(violations)} violations): {sample}"
        )
