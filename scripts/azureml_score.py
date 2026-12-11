"""Scoring script for the money-mule risk model on an Azure ML managed online endpoint.

Written and tested locally only; not validated on a live Azure ML endpoint.

Azure ML calls init() once and run() per request. The endpoint environment needs the finguard
package and its scoring dependencies (scikit-learn, shap, joblib, numpy). The model artifact is
read from the directory in AZUREML_MODEL_DIR and its SHA-256 hash is verified against the model
card before it is loaded.

Request:  {"features": {<every model feature name>: <number>}}
Response: {"probability": float, "reason_codes": [...], "model_version": str}

The response is produced by ModelScorer.result_for, so reason codes are identical to the ones
the local scorer derives. Errors never echo request values.
"""

from __future__ import annotations

import json
import math
import os
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from finguard.signals.model import FEATURE_NAMES, ModelScorer, load_model

_scorer: ModelScorer | None = None


def _model_directory() -> Path:
    root = os.environ.get("AZUREML_MODEL_DIR")
    if not root:
        raise RuntimeError("AZUREML_MODEL_DIR is not set")
    cards = sorted(Path(root).rglob("model_card.json"), key=lambda p: (len(p.parts), str(p)))
    if not cards:
        raise FileNotFoundError("No model_card.json was found under AZUREML_MODEL_DIR")
    return cards[0].parent


def init() -> None:
    """Load the hash-verified model artifact. Raises ModelIntegrityError on a hash mismatch."""
    global _scorer
    _scorer = ModelScorer(load_model(_model_directory()))


def _features(raw_data: Any) -> SimpleNamespace:
    try:
        payload = (
            json.loads(raw_data) if isinstance(raw_data, str | bytes | bytearray) else raw_data
        )
    except ValueError:
        raise ValueError("The request body is not valid JSON") from None
    values = payload.get("features") if isinstance(payload, dict) else None
    if not isinstance(values, dict) or set(values) != set(FEATURE_NAMES):
        raise ValueError("The request must be an object with exactly the model features")
    numbers: dict[str, float] = {}
    for name in FEATURE_NAMES:
        value = values[name]
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not math.isfinite(value)
        ):
            raise ValueError(f"The feature {name} must be a finite number")
        numbers[name] = float(value)
    # result_for also reads the subject and as_of; they do not influence score or reasons.
    return SimpleNamespace(
        account_id="scoring-request", as_of=datetime(1970, 1, 1, tzinfo=UTC), **numbers
    )


def run(raw_data: Any) -> dict[str, Any]:
    """Score one feature vector."""
    if _scorer is None:
        raise RuntimeError("init() must be called before run()")
    result = _scorer.result_for(_features(raw_data))  # type: ignore[arg-type]
    return {
        "probability": result.score,
        "reason_codes": [reason.model_dump(mode="json") for reason in result.reason_codes],
        "model_version": result.model_version,
    }
