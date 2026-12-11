"""Pure metric helpers. No I/O, so each one is easy to test."""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Sequence
from itertools import combinations


def ratio(numerator: float, denominator: float) -> float | None:
    """numerator / denominator, or None when there is nothing to divide by."""
    return None if denominator == 0 else numerator / denominator


def percentile(values: Sequence[float], q: float) -> float | None:
    """Linear-interpolated percentile (q in 0..100). None for an empty sample."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    position = (len(ordered) - 1) * (q / 100.0)
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return float(ordered[low] + (ordered[high] - ordered[low]) * (position - low))


def median(values: Sequence[float]) -> float | None:
    return percentile(values, 50.0)


def jaccard(a: Iterable[Hashable], b: Iterable[Hashable]) -> float:
    left, right = set(a), set(b)
    if not left and not right:
        return 1.0
    return len(left & right) / len(left | right)


def mean_pairwise_jaccard(sets: Sequence[Iterable[Hashable]]) -> float | None:
    """Mean Jaccard overlap over every pair of runs. None when fewer than two runs exist."""
    materialised = [set(s) for s in sets]
    pairs = list(combinations(materialised, 2))
    if not pairs:
        return None
    return sum(jaccard(a, b) for a, b in pairs) / len(pairs)


def confusion(predicted: Sequence[bool], actual: Sequence[bool]) -> dict[str, int]:
    pairs = list(zip(predicted, actual, strict=True))
    return {
        "tp": sum(1 for p, a in pairs if p and a),
        "fp": sum(1 for p, a in pairs if p and not a),
        "fn": sum(1 for p, a in pairs if not p and a),
        "tn": sum(1 for p, a in pairs if not p and not a),
    }


def precision_recall(counts: dict[str, int]) -> tuple[float | None, float | None]:
    precision = ratio(counts["tp"], counts["tp"] + counts["fp"])
    recall = ratio(counts["tp"], counts["tp"] + counts["fn"])
    return precision, recall
