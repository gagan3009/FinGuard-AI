"""SignalService combining validated rules with an optional ML scorer."""

from __future__ import annotations

from datetime import datetime

from finguard.domain.models import SignalResult
from finguard.ports import SourceConnector
from finguard.signals.features import DEFAULT_REVIEW_THRESHOLD, compute_features
from finguard.signals.model import ModelScorer
from finguard.signals.rules import RuleThresholds, evaluate_rules


class LocalSignalService:
    name = "local-rules-ml"

    def __init__(
        self,
        source: SourceConnector,
        *,
        thresholds: RuleThresholds | None = None,
        scorer: ModelScorer | None = None,
        review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
    ) -> None:
        self.source = source
        self.thresholds = thresholds or RuleThresholds()
        self.scorer = scorer
        self.review_threshold = review_threshold

    def score_account(self, account_id: str, as_of: datetime) -> list[SignalResult]:
        features = compute_features(
            self.source, account_id, as_of, review_threshold=self.review_threshold
        )
        results = evaluate_rules(features, self.thresholds)
        if self.scorer is not None:
            results.append(self.scorer.result_for(features))
        return results
