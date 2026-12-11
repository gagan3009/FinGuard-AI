"""Helpers for running isolated runtimes during an evaluation."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from finguard.adapters.local.identity import DEFAULT_PRINCIPALS
from finguard.config.factory import Runtime, build_runtime
from finguard.config.profile import ClientProfile
from finguard.domain.models import Principal


@dataclass(frozen=True)
class Principals:
    analyst: Principal
    auditor: Principal
    agent: Principal

    @classmethod
    def local(cls) -> Principals:
        by_id = {p.principal_id: p for p in DEFAULT_PRINCIPALS}
        return cls(by_id["analyst-1"], by_id["auditor-1"], by_id["agent-1"])


def isolate(
    profile: ClientProfile, work_dir: Path, *, data_path: Path | None = None
) -> ClientProfile:
    """A copy of the profile whose audit log and case store live under work_dir."""
    work_dir.mkdir(parents=True, exist_ok=True)
    paths = profile.paths.model_copy(
        update={"audit_log": work_dir / "audit.jsonl", "case_db": work_dir / "cases.sqlite3"}
    )
    update: dict[str, Any] = {"paths": paths}
    if data_path is not None:
        update["data"] = profile.data.model_copy(update={"path": data_path})
    return profile.model_copy(update=update)


def fork(
    base: Runtime,
    work_dir: Path,
    *,
    clock: Callable[[], datetime],
    overrides: Mapping[str, Any] | None = None,
    profile: ClientProfile | None = None,
) -> Runtime:
    """A runtime with fresh stores that reuses the base runtime's loaded data components."""
    shared = {
        "source": base.source,
        "graph": base.graph,
        "knowledge": base.knowledge,
        "signals": base.signals,
    }
    return build_runtime(
        isolate(profile or base.profile, work_dir),
        clock=clock,
        overrides={**shared, **(overrides or {})},
    )
