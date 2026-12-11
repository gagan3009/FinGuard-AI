"""Acceptance thresholds loaded from configs/thresholds.yaml."""

from __future__ import annotations

import operator as ops
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from finguard.errors import ConfigurationError

_OPERATORS = {">=": ops.ge, "<=": ops.le, "==": ops.eq}


class Criterion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    target: float | None = None
    operator: Literal[">=", "<=", "=="] = ">="
    unit: str = "ratio"
    min_samples: int = Field(default=1, ge=1)
    method: str = ""

    def passes(self, measured: float) -> bool | None:
        """True or False against the target, or None when the metric has no target."""
        if self.target is None:
            return None
        return bool(_OPERATORS[self.operator](round(measured, 6), self.target))


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: str
    status: Literal["proposed", "ratified"] = "proposed"
    kpis: dict[str, Criterion]
    supporting: dict[str, Criterion]

    def criterion(self, metric_id: str) -> Criterion:
        for group in (self.kpis, self.supporting):
            if metric_id in group:
                return group[metric_id]
        raise ConfigurationError(f"No threshold is defined for metric {metric_id}")


def load_thresholds(path: Path) -> Thresholds:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
        return Thresholds.model_validate(raw)
    except (OSError, yaml.YAMLError, ValueError) as exc:
        raise ConfigurationError(f"Thresholds file {path} is not usable: {exc}") from exc
