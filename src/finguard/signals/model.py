"""Gradient-boosted money-mule risk model with SHAP reason codes.

The model is a validated risk indicator. It scores accounts; it never writes narrative.
Artifacts carry a model card and a SHA-256 hash that is verified before loading.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.metrics import (
    average_precision_score,
    confusion_matrix,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split
from sklearn.utils.class_weight import compute_sample_weight

from finguard.domain.canonical import sha256_hex, short_hash
from finguard.domain.models import GroundTruth, ReasonCode, SignalKind, SignalResult
from finguard.errors import FinGuardError
from finguard.ports import SourceConnector
from finguard.signals.features import AccountFeatures, compute_features
from finguard.signals.rules import money, pct, severity_for

MODEL_NAME = "mule_risk"
MODEL_CODE = "MODEL_MULE_RISK"
DECISION_THRESHOLD = 0.5

FEATURE_NAMES = (
    "account_age_days",
    "pass_through_24h",
    "pass_through_72h",
    "median_dwell_hours",
    "income_ratio_30d",
    "inflow_count",
    "unique_senders",
    "unique_receivers",
    "top_receiver_share",
    "shared_device_accounts",
    "shared_device_new_accounts",
    "device_count",
    "near_threshold_count",
    "receiver_other_payers",
    "receiver_new_payer_share",
    "first_inflow_delay_days",
)
FEATURE_LABELS = {
    "account_age_days": "Account age (days)",
    "pass_through_24h": "Share of inflow leaving within 24 hours",
    "pass_through_72h": "Share of inflow leaving within 72 hours",
    "median_dwell_hours": "Median dwell time of funds (hours)",
    "income_ratio_30d": "30-day inflow relative to declared income",
    "inflow_count": "Number of inbound transactions",
    "unique_senders": "Distinct senders",
    "unique_receivers": "Distinct payees",
    "top_receiver_share": "Share of outflow to the largest payee",
    "shared_device_accounts": "Other accounts on the same devices",
    "shared_device_new_accounts": "Nearby-opened accounts on the same devices",
    "device_count": "Devices used",
    "near_threshold_count": "Transfers just below the review threshold",
    "receiver_other_payers": "Other accounts paying the largest payee",
    "receiver_new_payer_share": "Share of those payers that are new accounts",
    "first_inflow_delay_days": "Days from opening to first inflow",
}
PERCENT_FEATURES = {
    "pass_through_24h",
    "pass_through_72h",
    "top_receiver_share",
    "receiver_new_payer_share",
}


class ModelIntegrityError(FinGuardError):
    """The model artifact does not match the hash recorded in its model card."""


@dataclass
class TrainedModel:
    estimator: GradientBoostingClassifier
    version: str
    feature_names: tuple[str, ...]
    card: dict[str, Any]


def to_vector(features: AccountFeatures) -> list[float]:
    values = {name: float(getattr(features, name)) for name in FEATURE_NAMES}
    values["first_inflow_delay_days"] = min(values["first_inflow_delay_days"], 365.0)
    return [values[name] for name in FEATURE_NAMES]


def feature_matrix(
    source: SourceConnector, account_ids: Iterable[str]
) -> tuple[list[str], np.ndarray]:
    ids = sorted(account_ids)
    rows = [to_vector(compute_features(source, a, source.as_of)) for a in ids]
    return ids, np.array(rows, dtype=float)


def _metrics(y_true: np.ndarray, proba: np.ndarray) -> dict[str, float | int]:
    pred = (proba >= DECISION_THRESHOLD).astype(int)
    tn, fp, fn, tp = confusion_matrix(y_true, pred, labels=[0, 1]).ravel()
    return {
        "rows": len(y_true),
        "positives": int(y_true.sum()),
        "roc_auc": round(float(roc_auc_score(y_true, proba)), 4) if len(set(y_true)) > 1 else 0.0,
        "average_precision": round(float(average_precision_score(y_true, proba)), 4),
        "precision": round(float(precision_score(y_true, pred, zero_division=0)), 4),
        "recall": round(float(recall_score(y_true, pred, zero_division=0)), 4),
        "true_positives": int(tp),
        "false_positives": int(fp),
        "false_negatives": int(fn),
        "true_negatives": int(tn),
    }


def train_model(
    source: SourceConnector,
    truth: Iterable[GroundTruth],
    *,
    data_hash: str,
    seed: int = 11,
) -> TrainedModel:
    """Train on labelled synthetic accounts and report honest holdout metrics."""
    labels = {g.account_id: int(g.is_mule) for g in truth}
    ids, x = feature_matrix(source, labels)
    y = np.array([labels[i] for i in ids])
    x_tr, x_te, y_tr, y_te = train_test_split(x, y, test_size=0.3, stratify=y, random_state=seed)
    estimator = GradientBoostingClassifier(
        n_estimators=120, learning_rate=0.1, max_depth=3, subsample=0.8, random_state=seed
    )
    estimator.fit(x_tr, y_tr, sample_weight=compute_sample_weight("balanced", y_tr))
    holdout = _metrics(y_te, estimator.predict_proba(x_te)[:, 1])
    version = f"{MODEL_NAME}-{short_hash({'data': data_hash, 'seed': seed, 'f': FEATURE_NAMES}, 8)}"
    card = {
        "name": MODEL_NAME,
        "version": version,
        "algorithm": "GradientBoostingClassifier",
        "hyperparameters": {
            "n_estimators": 120,
            "learning_rate": 0.1,
            "max_depth": 3,
            "subsample": 0.8,
            "random_state": seed,
        },
        "features": list(FEATURE_NAMES),
        "label": "account belongs to a synthetic mule ring (ground truth)",
        "decision_threshold": DECISION_THRESHOLD,
        "training_data_hash": data_hash,
        "training_rows": len(y_tr),
        "holdout_metrics": holdout,
        "intended_use": "Risk indicator that supports analyst review of money-mule alerts.",
        "limitations": [
            "Trained and validated on synthetic data only; results are a sanity check, not a "
            "performance claim.",
            "Scores must be paired with reason codes and human review.",
            "Not validated for production or for any population outside the synthetic scenario.",
        ],
    }
    return TrainedModel(estimator, version, FEATURE_NAMES, card)


def evaluate_model(
    model: TrainedModel, source: SourceConnector, truth: Iterable[GroundTruth]
) -> dict[str, float | int]:
    """Evaluate a trained model on any labelled dataset (for example the shifted profile)."""
    labels = {g.account_id: int(g.is_mule) for g in truth}
    ids, x = feature_matrix(source, labels)
    y = np.array([labels[i] for i in ids])
    return _metrics(y, model.estimator.predict_proba(x)[:, 1])


def save_model(model: TrainedModel, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    artifact = directory / "model.joblib"
    joblib.dump(model.estimator, artifact)
    card = {**model.card, "artifact_sha256": sha256_hex(artifact.read_bytes())}
    (directory / "model_card.json").write_text(
        json.dumps(card, indent=2, sort_keys=True), encoding="utf-8"
    )
    return directory


def load_model(directory: Path) -> TrainedModel:
    """Load a model after verifying the artifact hash recorded in its model card."""
    card = json.loads((directory / "model_card.json").read_text(encoding="utf-8"))
    artifact = directory / "model.joblib"
    if sha256_hex(artifact.read_bytes()) != card.get("artifact_sha256"):
        raise ModelIntegrityError(f"Model artifact hash mismatch in {directory}")
    estimator = joblib.load(artifact)
    return TrainedModel(estimator, card["version"], tuple(card["features"]), card)


class ModelScorer:
    """Scores features and derives SHAP reason codes."""

    def __init__(self, model: TrainedModel) -> None:
        self.model = model
        self._explainer: Any = None

    def probability(self, features: AccountFeatures) -> float:
        x = np.array([to_vector(features)], dtype=float)
        return float(self.model.estimator.predict_proba(x)[0, 1])

    def contributions(self, features: AccountFeatures) -> list[tuple[str, float]]:
        import shap

        if self._explainer is None:
            self._explainer = shap.TreeExplainer(self.model.estimator)
        x = np.array([to_vector(features)], dtype=float)
        values = self._explainer.shap_values(x)
        row = values[1][0] if isinstance(values, list) else np.asarray(values)[0]
        return sorted(
            zip(self.model.feature_names, (float(v) for v in row), strict=True), key=lambda p: -p[1]
        )

    def result_for(self, features: AccountFeatures) -> SignalResult:
        score = round(self.probability(features), 4)
        reasons = []
        for name, value in self.contributions(features)[:3]:
            if value < 0.05:
                continue
            raw = float(getattr(features, name))
            observed = (
                pct(raw)
                if name in PERCENT_FEATURES
                else (money(raw) if raw >= 1000 else f"{raw:.2f}")
            )
            reasons.append(
                ReasonCode(
                    code=f"FEAT_{name.upper()}",
                    label=FEATURE_LABELS[name],
                    observed=observed,
                    contribution=round(value, 3),
                )
            )
        triggered = score >= self.model.card["decision_threshold"]
        observations = {
            "probability": score,
            "decision_threshold": self.model.card["decision_threshold"],
        }
        identity = {
            "code": MODEL_CODE,
            "subject": features.account_id,
            "as_of": features.as_of.isoformat(),
            "p": score,
            "v": self.model.version,
        }
        return SignalResult(
            signal_id=f"SIG-{short_hash(identity, 10).upper()}",
            kind=SignalKind.MODEL,
            code=MODEL_CODE,
            name="Money-mule risk model",
            subject_id=features.account_id,
            score=score,
            severity=severity_for(score, triggered),
            triggered=triggered,
            reason_codes=reasons,
            observations=observations,
            source_txn_ids=[],
            model_version=self.model.version,
            as_of=features.as_of,
        )
