"""Validated rules that turn account features into risk indicators with reason codes.

Rules return a result whether or not they trigger, so a narrative can also cite the signals
that did not fire (mitigating context). Thresholds are versioned and part of the rule set.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from finguard.domain.canonical import short_hash
from finguard.domain.models import ReasonCode, Severity, SignalKind, SignalResult
from finguard.signals.features import AccountFeatures

RULESET_VERSION = "1.0.0"


@dataclass(frozen=True)
class RuleThresholds:
    pass_through_ratio: float = 0.80
    pass_through_min_inflow: float = 2000.0
    new_account_age_days: float = 60.0
    new_account_income_multiple: float = 3.0
    new_account_min_inflows: int = 3
    shared_device_min_accounts: int = 2
    beneficiary_min_share: float = 0.60
    beneficiary_min_other_payers: int = 3
    beneficiary_min_new_payer_share: float = 0.50
    structuring_min_count: int = 3


@dataclass(frozen=True)
class Outcome:
    triggered: bool
    score: float
    reasons: list[ReasonCode]
    observations: dict[str, float | int | str]
    txn_ids: list[str]


@dataclass(frozen=True)
class RuleSpec:
    code: str
    name: str
    description: str
    evaluate: Callable[[AccountFeatures, RuleThresholds], Outcome]


def severity_for(score: float, triggered: bool) -> Severity:
    if not triggered:
        return Severity.INFO
    if score >= 0.85:
        return Severity.HIGH
    if score >= 0.60:
        return Severity.MEDIUM
    return Severity.LOW


def pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def money(value: float) -> str:
    return f"{value:,.2f}"


def _clip(value: float) -> float:
    return round(min(max(value, 0.0), 1.0), 4)


def _rapid_pass_through(f: AccountFeatures, t: RuleThresholds) -> Outcome:
    enough = f.inflow_total >= t.pass_through_min_inflow
    triggered = enough and f.pass_through_24h >= t.pass_through_ratio
    reasons = [
        ReasonCode(
            code="PASS_THROUGH_24H",
            label="Share of inflow value that left within 24 hours",
            observed=pct(f.pass_through_24h),
        ),
        ReasonCode(
            code="MEDIAN_DWELL_HOURS",
            label="Median time funds stayed in the account",
            observed=f"{f.median_dwell_hours:.1f} hours",
        ),
        ReasonCode(
            code="INFLOW_VALUE",
            label="Total inflow value",
            observed=money(f.inflow_total),
        ),
    ]
    observations = {
        "pass_through_24h": f.pass_through_24h,
        "pass_through_72h": f.pass_through_72h,
        "median_dwell_hours": f.median_dwell_hours,
        "inflow_total": f.inflow_total,
        "threshold_ratio": t.pass_through_ratio,
        "min_inflow": t.pass_through_min_inflow,
    }
    score = f.pass_through_24h if enough else f.pass_through_24h * 0.5
    return Outcome(triggered, score, reasons, observations, f.matched_txn_ids)


def _new_account_velocity(f: AccountFeatures, t: RuleThresholds) -> Outcome:
    is_new = f.account_age_days <= t.new_account_age_days
    triggered = (
        is_new
        and f.income_ratio_30d >= t.new_account_income_multiple
        and f.inflow_count >= t.new_account_min_inflows
    )
    score = min(1.0, f.income_ratio_30d / (2 * t.new_account_income_multiple))
    if not is_new:
        score *= 0.25
    reasons = [
        ReasonCode(
            code="ACCOUNT_AGE_DAYS",
            label="Account age",
            observed=f"{f.account_age_days:.0f} days",
        ),
        ReasonCode(
            code="INFLOW_TO_INCOME_RATIO",
            label="Inflow in the last 30 days relative to declared monthly income",
            observed=f"{f.income_ratio_30d:.1f}x",
        ),
        ReasonCode(
            code="INFLOW_COUNT",
            label="Number of inbound transactions",
            observed=str(f.inflow_count),
        ),
    ]
    observations = {
        "account_age_days": round(f.account_age_days, 1),
        "inflow_total_30d": f.inflow_total_30d,
        "income_ratio_30d": f.income_ratio_30d,
        "inflow_count": f.inflow_count,
        "declared_monthly_income": f.declared_monthly_income,
    }
    return Outcome(triggered, score, reasons, observations, [])


def _shared_device(f: AccountFeatures, t: RuleThresholds) -> Outcome:
    triggered = f.shared_device_accounts >= t.shared_device_min_accounts and (
        f.shared_device_new_accounts >= 1
    )
    reasons = [
        ReasonCode(
            code="OTHER_ACCOUNTS_ON_DEVICES",
            label="Other accounts that use the same devices",
            observed=str(f.shared_device_accounts),
        ),
        ReasonCode(
            code="OTHER_ACCOUNTS_OPENED_NEARBY",
            label="Of those, accounts opened within 30 days of this account",
            observed=str(f.shared_device_new_accounts),
        ),
    ]
    observations = {
        "device_count": f.device_count,
        "shared_device_accounts": f.shared_device_accounts,
        "shared_device_new_accounts": f.shared_device_new_accounts,
    }
    return Outcome(triggered, f.shared_device_accounts / 6.0, reasons, observations, [])


def _shared_beneficiary(f: AccountFeatures, t: RuleThresholds) -> Outcome:
    triggered = (
        f.top_receiver_id is not None
        and f.top_receiver_share >= t.beneficiary_min_share
        and f.receiver_other_payers >= t.beneficiary_min_other_payers
        and f.receiver_new_payer_share >= t.beneficiary_min_new_payer_share
    )
    score = 0.0
    if f.top_receiver_id:
        score = 0.5 * f.top_receiver_share + 0.5 * min(1.0, f.receiver_other_payers / 6.0)
    reasons = [
        ReasonCode(
            code="TOP_PAYEE_SHARE",
            label="Share of outflow value sent to the largest payee",
            observed=pct(f.top_receiver_share),
        ),
        ReasonCode(
            code="OTHER_PAYERS_OF_PAYEE",
            label="Other accounts that also pay that payee",
            observed=str(f.receiver_other_payers),
        ),
        ReasonCode(
            code="NEW_PAYER_SHARE",
            label="Share of those payers whose accounts opened in the last 90 days",
            observed=pct(f.receiver_new_payer_share),
        ),
    ]
    observations = {
        "top_receiver_id": f.top_receiver_id or "",
        "top_receiver_share": f.top_receiver_share,
        "receiver_other_payers": f.receiver_other_payers,
        "receiver_new_payer_share": f.receiver_new_payer_share,
    }
    return Outcome(triggered, score, reasons, observations, [])


def _structuring_like(f: AccountFeatures, t: RuleThresholds) -> Outcome:
    triggered = f.near_threshold_count >= t.structuring_min_count
    reasons = [
        ReasonCode(
            code="NEAR_THRESHOLD_COUNT",
            label="Transfers just below the review threshold",
            observed=str(f.near_threshold_count),
        ),
        ReasonCode(
            code="REVIEW_THRESHOLD",
            label="Review threshold",
            observed=money(f.review_threshold),
        ),
    ]
    observations = {
        "near_threshold_count": f.near_threshold_count,
        "review_threshold": f.review_threshold,
    }
    return Outcome(
        triggered, f.near_threshold_count / 6.0, reasons, observations, f.near_threshold_txn_ids
    )


RULES: tuple[RuleSpec, ...] = (
    RuleSpec(
        "RULE_RAPID_PASS_THROUGH",
        "Rapid pass-through of funds",
        "Most inflow value leaves the account within 24 hours of arriving.",
        _rapid_pass_through,
    ),
    RuleSpec(
        "RULE_NEW_ACCOUNT_INFLOW_VELOCITY",
        "New account inflow velocity",
        "A recently opened account receives many multiples of its declared income.",
        _new_account_velocity,
    ),
    RuleSpec(
        "RULE_SHARED_DEVICE_ACCOUNTS",
        "Devices shared with other new accounts",
        "Several other accounts, some opened close in time, use the same devices.",
        _shared_device,
    ),
    RuleSpec(
        "RULE_SHARED_BENEFICIARY_CONCENTRATION",
        "Concentrated payments to a payee shared with new accounts",
        "Most outflow goes to one payee that many other recent accounts also pay.",
        _shared_beneficiary,
    ),
    RuleSpec(
        "RULE_STRUCTURING_LIKE_AMOUNTS",
        "Amounts just below the review threshold",
        "Repeated transfers sit just beneath the configured review threshold.",
        _structuring_like,
    ),
)
RULES_BY_CODE = {r.code: r for r in RULES}


def evaluate_rules(
    features: AccountFeatures, thresholds: RuleThresholds | None = None
) -> list[SignalResult]:
    """Evaluate every rule and return one SignalResult per rule."""
    t = thresholds or RuleThresholds()
    results = []
    for spec in RULES:
        out = spec.evaluate(features, t)
        score = _clip(out.score)
        identity = {
            "code": spec.code,
            "subject": features.account_id,
            "as_of": features.as_of.isoformat(),
            "observations": out.observations,
        }
        results.append(
            SignalResult(
                signal_id=f"SIG-{short_hash(identity, 10).upper()}",
                kind=SignalKind.RULE,
                code=spec.code,
                name=spec.name,
                subject_id=features.account_id,
                score=score,
                severity=severity_for(score, out.triggered),
                triggered=out.triggered,
                reason_codes=out.reasons,
                observations=out.observations,
                source_txn_ids=out.txn_ids,
                model_version=f"ruleset-{RULESET_VERSION}",
                as_of=features.as_of,
            )
        )
    return results
