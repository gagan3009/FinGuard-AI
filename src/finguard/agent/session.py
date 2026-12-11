"""Run session: enforces the playbook allow-list, case scope and budget for every tool call."""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Callable, Collection, Mapping
from datetime import datetime
from typing import Any, NoReturn

from pydantic import ValidationError

from finguard.agent.playbook import Playbook
from finguard.agent.tools import ToolRegistry
from finguard.clock import utc_now
from finguard.domain.canonical import short_hash
from finguard.domain.models import (
    EvidenceItem,
    GraphFinding,
    GraphView,
    PolicyPassage,
    Scalar,
    SignalResult,
    ToolCallRecord,
)
from finguard.errors import ToolNotAllowedError
from finguard.evidence.store import EvidenceStore

_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.:#-]{1,64}\Z")
_UNSAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]")
MAX_REFUSED_ARGS = 8
MAX_NUMBER = 1e15
TRACE_CAP_FACTOR = 4
SUPPRESSED_STEP = "gate:suppressed"


def scalar_args(args: dict[str, Any]) -> dict[str, Scalar]:
    """Flatten tool arguments into scalars for the evidence and trace records."""
    out: dict[str, Scalar] = {}
    for key, value in args.items():
        if isinstance(value, list):
            out[key] = ",".join(map(str, value))
        elif value is None or isinstance(value, str | int | float | bool):
            out[key] = value
        else:
            out[key] = json.dumps(value, default=str, sort_keys=True)[:200]
    return out


def _safe_name(name: str) -> str:
    return _UNSAFE_NAME.sub("_", str(name))[:64]


def _describe(value: Any) -> Scalar:
    """A bounded, persistable description of one model-supplied value."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value if abs(value) < MAX_NUMBER else "[number:out-of-range]"
    if isinstance(value, str):
        return value if _SAFE_VALUE.match(value) else f"[redacted:{short_hash(value[:2000], 12)}]"
    size = len(value) if isinstance(value, list | tuple | dict) else 0
    return f"[{type(value).__name__}:{size}]"


def refused_args(
    args: Mapping[str, Any], known: Collection[str] | None = None
) -> dict[str, Scalar]:
    """Describe the arguments of a refused call without persisting model-supplied free text.

    Only argument names that some registered tool accepts are kept, at most MAX_REFUSED_ARGS of
    them. Identifier-like values are kept so the attempt can be reviewed; anything else is
    replaced by a short hash that still lets an investigator match it against a suspected
    payload. The number of dropped arguments is recorded.
    """
    out: dict[str, Scalar] = {}
    dropped = 0
    for key, value in args.items():
        name = str(key)
        if (known is not None and name not in known) or len(out) >= MAX_REFUSED_ARGS:
            dropped += 1
            continue
        out[_safe_name(name)[:40]] = _describe(value)
    if dropped:
        out["unrecognised_args"] = dropped
    return out


class RunSession:
    """Collects evidence and typed artifacts for one playbook run.

    Any tool call outside the playbook allow-list, with invalid arguments, naming a subject
    other than the case's, or beyond the tool-call budget is refused and recorded in the run
    trace. Calls are serialised by a lock, so the budget cannot be overrun by concurrent calls.

    scope maps an argument name to the only value a tool may receive for it, for example the
    alerted account. Without a scope the session accepts any value that passes validation.
    """

    def __init__(
        self,
        playbook: Playbook,
        registry: ToolRegistry,
        store: EvidenceStore | None = None,
        *,
        clock: Callable[[], datetime] = utc_now,
        scope: Mapping[str, str] | None = None,
    ) -> None:
        self.playbook = playbook
        self.registry = registry
        self.store = store or EvidenceStore()
        self.clock = clock
        self.scope = dict(scope or {})
        self.allowed = frozenset(playbook.allowed_tools)
        self.trace: list[ToolCallRecord] = []
        self.suppressed = 0
        self.signals: list[SignalResult] = []
        self.graph: GraphView | None = None
        self.graph_findings: list[GraphFinding] = []
        self.passages: list[PolicyPassage] = []
        self.flagged: list[EvidenceItem] = []
        self.called_tools: set[str] = set()
        self._lock = threading.RLock()
        self._attempts = 0
        self._known_args = registry.argument_names()
        self._trace_cap = max(1, playbook.max_tool_calls) * TRACE_CAP_FACTOR

    def snapshot(self) -> list[ToolCallRecord]:
        """The trace, plus one record that counts refused calls beyond the trace cap."""
        with self._lock:
            records = list(self.trace)
            if self.suppressed:
                records.append(
                    ToolCallRecord(
                        step_id=SUPPRESSED_STEP,
                        tool="suppressed",
                        args={"calls": self.suppressed},
                        allowed=False,
                        started_at=self.clock(),
                        duration_ms=0.0,
                        error="further refused calls were counted but not recorded",
                    )
                )
            return records

    def _record(
        self,
        step_id: str,
        tool: str,
        args: dict[str, Any],
        started: datetime,
        t0: float,
        *,
        allowed: bool,
        evidence_ids: list[str] | None = None,
        error: str | None = None,
    ) -> None:
        if len(self.trace) >= self._trace_cap:
            self.suppressed += 1
            return
        self.trace.append(
            ToolCallRecord(
                step_id=step_id,
                tool=tool if allowed else _safe_name(tool),
                args=scalar_args(args) if allowed else refused_args(args, self._known_args),
                allowed=allowed,
                started_at=started,
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                evidence_ids=evidence_ids or [],
                error=error,
            )
        )

    def refuse(self, step_id: str, tool: str, args: dict[str, Any], reason: str) -> None:
        """Record a refused call that never reached a tool (for example an unregistered name)."""
        with self._lock:
            self._attempts += 1
            self._record(
                step_id, tool, args, self.clock(), time.perf_counter(), allowed=False, error=reason
            )

    def _deny(
        self,
        step_id: str,
        tool: str,
        args: dict[str, Any],
        started: datetime,
        t0: float,
        error: str,
        cause: Exception | None = None,
    ) -> NoReturn:
        self._record(step_id, tool, args, started, t0, allowed=False, error=error)
        raise ToolNotAllowedError(error) from cause

    def call(self, step_id: str, tool: str, args: dict[str, Any]) -> list[EvidenceItem]:
        with self._lock:
            return self._call(step_id, tool, args)

    def _call(self, step_id: str, tool: str, args: dict[str, Any]) -> list[EvidenceItem]:
        started, t0 = self.clock(), time.perf_counter()
        label = _safe_name(tool)
        self._attempts += 1
        if tool not in self.allowed:
            self._deny(
                step_id, tool, args, started, t0, f"tool {label} is not in the playbook allow-list"
            )
        if self._attempts > self.playbook.max_tool_calls:
            self._deny(step_id, tool, args, started, t0, "tool-call budget exhausted")
        if tool not in self.registry.names():
            self._deny(step_id, tool, args, started, t0, f"tool {label} is not registered")
        try:
            parsed = self.registry.parse(tool, args)
        except ValidationError as exc:
            error = f"invalid arguments for {label}: {exc.error_count()} error(s)"
            self._deny(step_id, tool, args, started, t0, error, exc)
        fields = type(parsed).model_fields
        for name, required in self.scope.items():
            if name in fields and getattr(parsed, name) != required:
                error = f"{label} argument {name} is outside the scope of this case"
                self._deny(step_id, tool, args, started, t0, error)
        validated = parsed.model_dump()
        try:
            output = self.registry.execute(tool, parsed)
        except Exception as exc:
            self._record(
                step_id, tool, validated, started, t0, allowed=True, error=type(exc).__name__
            )
            raise
        items = [
            self.store.add(d, tool=tool, tool_args=scalar_args(validated), retrieved_at=started)
            for d in output.drafts
        ]
        self.signals.extend(s for s in output.signals if s not in self.signals)
        if output.graph is not None:
            self.graph = output.graph
        self.graph_findings.extend(f for f in output.graph_findings if f not in self.graph_findings)
        self.passages.extend(p for p in output.passages if p.passage_id not in self._passage_ids())
        self.flagged.extend(i for i in items if i.flags and i not in self.flagged)
        self.called_tools.add(tool)
        self._record(
            step_id,
            tool,
            validated,
            started,
            t0,
            allowed=True,
            evidence_ids=[i.evidence_id for i in items],
        )
        return items

    def _passage_ids(self) -> set[str]:
        return {p.passage_id for p in self.passages}
