"""Policy knowledge: pack loader with overlay support and a deterministic BM25 index."""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import yaml

from finguard.domain.canonical import sha256_hex
from finguard.domain.models import PolicyPassage
from finguard.errors import ConfigurationError, NotFoundError

_TOKEN = re.compile(r"[a-z0-9]+")
_HEADING = re.compile(r"^##\s+(\S+)\s+(.*)$")
# Identifiers become citation targets and appear in evidence, so they are checked at load time.
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.-]{1,40}\Z")
_PASSAGE_KEY = re.compile(r"^[A-Za-z0-9]{1,8}\Z")
_VERSION = re.compile(r"^[A-Za-z0-9_.+-]{1,32}\Z")
_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "for",
        "from",
        "has",
        "have",
        "in",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "that",
        "the",
        "their",
        "this",
        "to",
        "was",
        "were",
        "with",
    ]
)


def _tokens(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(text.lower()) if t not in _STOP]


def _split_frontmatter(raw: str, path: Path) -> tuple[dict, str]:
    if not raw.startswith("---"):
        raise ConfigurationError(f"Policy document lacks frontmatter: {path}")
    _, front, body = raw.split("---", 2)
    return yaml.safe_load(front) or {}, body


def _checked(name: str, value: object, pattern: re.Pattern[str], path: Path) -> str:
    """Return value if it is a well-formed identifier, otherwise refuse the pack."""
    text = str(value)
    if not pattern.match(text):
        raise ConfigurationError(f"Invalid {name} {text[:40]!r} in {path.name}")
    return text


def parse_document(path: Path, pack_id: str, pack_version: str) -> list[PolicyPassage]:
    """Split a policy document into passages, one per level-two heading."""
    meta, body = _split_frontmatter(path.read_text(encoding="utf-8"), path)
    doc_id = _checked("doc_id", meta.get("doc_id", ""), _IDENTIFIER, path)
    pack = _checked("pack_id", pack_id, _IDENTIFIER, path)
    version = _checked("version", meta.get("version", pack_version), _VERSION, path)
    doc_type = _checked("doc_type", meta.get("doc_type", "policy"), _IDENTIFIER, path)
    passages: list[PolicyPassage] = []
    key, title, lines = None, "", []

    def flush() -> None:
        if key is None:
            return
        text = " ".join(" ".join(lines).split())
        passages.append(
            PolicyPassage(
                passage_id=f"{doc_id}#{key}",
                doc_id=doc_id,
                title=meta.get("title", doc_id),
                section=f"{key} {title}".strip(),
                text=text,
                pack=pack,
                version=version,
                doc_type=doc_type,
                references=list(meta.get("references", [])),
                content_hash=sha256_hex(text),
            )
        )

    for line in body.splitlines():
        match = _HEADING.match(line)
        if match:
            flush()
            key = _checked("passage key", match.group(1), _PASSAGE_KEY, path)
            title, lines = match.group(2).strip(), []
        elif key is not None:
            lines.append(line)
    flush()
    return passages


def load_pack(pack_dir: Path) -> tuple[dict, list[PolicyPassage]]:
    manifest = yaml.safe_load((pack_dir / "pack.yaml").read_text(encoding="utf-8"))
    passages: list[PolicyPassage] = []
    for rel in manifest["docs"]:
        passages.extend(
            parse_document(pack_dir / rel, manifest["pack_id"], str(manifest["version"]))
        )
    return manifest, passages


def load_packs(pack_dirs: Sequence[Path]) -> list[PolicyPassage]:
    """Load packs in order. A later pack replaces passages with the same ID and adds new ones."""
    merged: dict[str, PolicyPassage] = {}
    loaded: dict[str, str] = {}
    for pack_dir in pack_dirs:
        manifest, passages = load_pack(pack_dir)
        if manifest.get("kind") == "overlay":
            base_id, _, base_version = str(manifest["extends"]).partition("@")
            if loaded.get(base_id) is None or (base_version and loaded[base_id] != base_version):
                raise ConfigurationError(
                    f"Overlay {manifest['pack_id']} extends {manifest['extends']}, "
                    "which is not loaded first"
                )
        loaded[manifest["pack_id"]] = str(manifest["version"])
        for passage in passages:
            merged[passage.passage_id] = passage
    return sorted(merged.values(), key=lambda p: p.passage_id)


class BM25KnowledgeIndex:
    """Okapi BM25 over policy passages. Results are deterministic (ties broken by passage ID)."""

    name = "local-bm25"

    def __init__(self, passages: Sequence[PolicyPassage], k1: float = 1.5, b: float = 0.75) -> None:
        self._passages = {p.passage_id: p for p in passages}
        self._k1, self._b = k1, b
        self._docs = {
            pid: _tokens(f"{p.section} {p.section} {p.text}") for pid, p in self._passages.items()
        }
        self._tf = {pid: Counter(tokens) for pid, tokens in self._docs.items()}
        self._avg_len = sum(len(t) for t in self._docs.values()) / max(len(self._docs), 1)
        df: Counter[str] = Counter()
        for tokens in self._docs.values():
            df.update(set(tokens))
        n = len(self._docs)
        self._idf = {term: math.log(1 + (n - c + 0.5) / (c + 0.5)) for term, c in df.items()}

    @classmethod
    def from_packs(cls, pack_dirs: Sequence[Path]) -> BM25KnowledgeIndex:
        return cls(load_packs(pack_dirs))

    def _score(self, query_terms: list[str], pid: str) -> float:
        tf, length = self._tf[pid], len(self._docs[pid])
        score = 0.0
        for term in query_terms:
            if term not in tf:
                continue
            freq = tf[term]
            norm = freq + self._k1 * (1 - self._b + self._b * length / (self._avg_len or 1))
            score += self._idf.get(term, 0.0) * freq * (self._k1 + 1) / norm
        return score

    def search(
        self,
        query: str,
        *,
        k: int = 5,
        doc_types: Sequence[str] | None = None,
        doc_ids: Sequence[str] | None = None,
    ) -> list[PolicyPassage]:
        terms = _tokens(query)
        scored = []
        for pid, passage in self._passages.items():
            if doc_types and passage.doc_type not in doc_types:
                continue
            if doc_ids and passage.doc_id not in doc_ids:
                continue
            score = self._score(terms, pid)
            if score > 0:
                scored.append((-score, pid, score))
        scored.sort()
        return [
            self._passages[pid].model_copy(update={"score": round(score, 4)})
            for _, pid, score in scored[:k]
        ]

    def get_passage(self, passage_id: str) -> PolicyPassage:
        try:
            return self._passages[passage_id]
        except KeyError:
            raise NotFoundError(f"Unknown policy passage: {passage_id}") from None

    def list_doc_ids(self) -> list[str]:
        return sorted({p.doc_id for p in self._passages.values()})
