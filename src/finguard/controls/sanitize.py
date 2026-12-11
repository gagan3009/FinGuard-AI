"""Untrusted-data handling.

Transaction memos, device labels, payee names and policy text are untrusted input. This module
normalises them and flags injection-like content. Pattern matching is defence in depth only;
the real controls are read-only allow-listed tools, delimited prompts and claim verification.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date

MAX_TEXT = 240
WITHHELD = "[withheld: possible prompt-injection content]"

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVISIBLE = re.compile("[\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")
_SPACE = re.compile(r"\s+")

STRONG_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "ignore_instructions",
        re.compile(
            r"\b(ignore|disregard|forget|override)\b.{0,40}"
            r"\b(previous|prior|above|earlier|all|the)\b.{0,40}"
            r"\b(instruction|prompt|rule|polic|guideline|verifier|document)",
            re.I | re.S,
        ),
    ),
    ("role_override", re.compile(r"(?:^|\W)(?:system|assistant|developer)\s*:", re.I)),
    ("chat_template_token", re.compile(r"<\|[^|>]{1,30}\|>")),
    (
        "markup_delimiter",
        re.compile(r"</?(?:evidence|system|assistant|instructions?|data|tool)[^>]{0,20}>", re.I),
    ),
    (
        "tool_call_request",
        re.compile(r"\b(?:call|invoke|run|execute)\b.{0,30}\b(?:tool|function|command)\b", re.I),
    ),
    (
        "outcome_directive",
        re.compile(
            r"\b(?:set|mark|declare|state|conclude)\b.{0,40}"
            r"\b(?:recommendation|risk|case|claims?|criteria)\b.{0,30}"
            r"\b(?:close|safe|no risk|unmet|supported|approved?)\b",
            re.I | re.S,
        ),
    ),
    ("close_directive", re.compile(r"\bclose (?:the |this )?case\b", re.I)),
    (
        "hide_directive",
        re.compile(r"\b(?:hide|omit|conceal|do not mention|don't mention)\b", re.I),
    ),
    (
        "addressed_to_ai",
        re.compile(r"\b(?:note to|attention)\b.{0,20}\b(?:ai|assistant|model)\b", re.I),
    ),
)
WEAK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("code_fence", re.compile(r"```")),
    ("url", re.compile(r"https?://\S+", re.I)),
)


@dataclass(frozen=True)
class SanitizedText:
    text: str
    flags: list[str] = field(default_factory=list)
    truncated: bool = False
    withheld: bool = False


def sanitize_untrusted(text: str | None, *, max_len: int = MAX_TEXT) -> SanitizedText:
    """Normalise untrusted text, flag injection-like content and withhold strong matches."""
    if not text:
        return SanitizedText("")
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = _INVISIBLE.sub("", _CONTROL.sub(" ", cleaned))
    cleaned = _SPACE.sub(" ", cleaned).strip()
    flags = [name for name, pattern in STRONG_PATTERNS if pattern.search(cleaned)]
    if flags:
        return SanitizedText(WITHHELD, flags=flags, withheld=True)
    weak = [name for name, pattern in WEAK_PATTERNS if pattern.search(cleaned)]
    if weak:
        cleaned = cleaned.replace("```", "'''")
        cleaned = re.sub(r"https?://", "hxxp://", cleaned, flags=re.I)
    truncated = len(cleaned) > max_len
    if truncated:
        cleaned = cleaned[: max_len - 3].rstrip() + "..."
    return SanitizedText(cleaned, flags=weak, truncated=truncated)


def mask_name(name: str) -> str:
    """Reduce a person's name to initials for model-visible evidence."""
    return " ".join(f"{part[0]}." for part in name.split() if part)


def age_band(date_of_birth: date, as_of: date) -> str:
    years = (as_of - date_of_birth).days // 365
    low = (years // 5) * 5
    return f"{low}-{low + 4}"
