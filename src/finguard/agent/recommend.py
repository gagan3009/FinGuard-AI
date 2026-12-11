"""Deterministic policy-rule engine that computes the advisory recommendation.

The recommendation derives only from validated signals, graph findings and the escalation
criteria bound by the approved playbook. A language model may explain it but never decides it.

A criterion is evaluated only when the tool that produces its evidence ran in this run, and only
signals and findings about the alerted account count. A criterion without evidence is unknown,
not unmet, and the engine never recommends closure when an unknown criterion could change the
outcome.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any

from finguard.agent.playbook import Criterion, Playbook
from finguard.domain.models import (
    CriterionResult,
    EvidenceKind,
    GraphFinding,
    GraphFindingKind,
    Recommendation,
    RecommendedAction,
    SignalResult,
)
from finguard.evidence.store import EvidenceDraft, EvidenceStore

RULE_ENGINE_NAME = "policy-rule-engine"
SIGNAL_TOOL = "run_signal_checks"
GRAPH_TOOLS = {"shared_device": "get_shared_attributes", "community": "get_community_metrics"}

# met is None when the criterion could not be evaluated.
Outcome = tuple[bool | None, str, list[str]]


def _signal_criterion(when: dict[str, Any], signals: Sequence[SignalResult]) -> Outcome:
    signal = next((s for s in signals if s.code == when["signal"]), None)
    if signal is None:
        return None, f"{when['signal']} was not returned for the alerted account", []
    if "min_score" in when:
        met = signal.score >= float(when["min_score"])
        detail = (
            f"{signal.code} score {signal.score:.2f} against a threshold of {when['min_score']:.2f}"
        )
    else:
        met = signal.triggered == bool(when.get("triggered", True))
        state = "triggered" if signal.triggered else "did not trigger"
        detail = f"{signal.code} {state} with score {signal.score:.2f}"
    return met, detail, [signal.signal_id]


def _shared_device_criterion(when: dict[str, Any], findings: Sequence[GraphFinding]) -> Outcome:
    device_findings = [f for f in findings if f.kind == GraphFindingKind.SHARED_DEVICE]
    others = {d["account_id"] for f in device_findings for d in f.details}
    nearby = {
        d["account_id"]
        for f in device_findings
        for d in f.details
        if abs(d["days_from_subject_opening"]) <= 30
    }
    met = len(others) >= int(when.get("min_linked_accounts", 2)) and len(nearby) >= int(
        when.get("min_opened_within_30d", 1)
    )
    detail = (
        f"{len(others)} other account(s) share devices with the subject, "
        f"{len(nearby)} opened within 30 days of it"
    )
    return met, detail, [f.finding_id for f in device_findings]


def _community_criterion(when: dict[str, Any], findings: Sequence[GraphFinding]) -> Outcome:
    community = next((f for f in findings if f.kind == GraphFindingKind.COMMUNITY), None)
    if community is None:
        return None, "no community finding was returned for the alerted account", []
    size = int(community.metrics["size"])
    share = float(community.metrics["burst_share"])
    window = int(community.metrics["burst_window_days"])
    met = size >= int(when.get("min_size", 4)) and share >= float(when.get("min_burst_share", 0.51))
    if size <= 1:
        detail = "no linked accounts were found, so the community has 1 account"
    else:
        detail = (
            f"community of {size} account(s), {share * 100:.0f}% opened within a "
            f"{window}-day window"
        )
    return met, detail, [community.finding_id]


def required_tool(when: dict[str, Any]) -> str | None:
    """The tool whose output a criterion needs, or None for an unsupported criterion."""
    if "signal" in when:
        return SIGNAL_TOOL
    return GRAPH_TOOLS.get(str(when.get("graph")))


def _evaluate(
    criterion: Criterion,
    signals: Sequence[SignalResult],
    findings: Sequence[GraphFinding],
    called_tools: Collection[str],
) -> Outcome:
    when = criterion.when
    tool = required_tool(when)
    if tool is None:
        return None, "criterion type is not supported", []
    if tool not in called_tools:
        return None, f"{tool} did not run, so the criterion could not be evaluated", []
    if "signal" in when:
        return _signal_criterion(when, signals)
    if when.get("graph") == "shared_device":
        return _shared_device_criterion(when, findings)
    return _community_criterion(when, findings)


def _rationale(
    met_ids: list[str], unknown_ids: list[str], total: int, action: RecommendedAction, rule_id: str
) -> str:
    text = (
        f"{len(met_ids)} of {total} escalation criteria are met ({', '.join(met_ids) or 'none'})."
    )
    if unknown_ids:
        text += (
            f" {len(unknown_ids)} could not be evaluated ({', '.join(unknown_ids)}) because their "
            "evidence was not collected, so they count as neither met nor unmet."
        )
    return (
        f"{text} The decision rule in {rule_id} maps this to: {action.value}. "
        "The recommendation is advisory and the analyst decides."
    )


def evaluate_criteria(
    playbook: Playbook,
    signals: Sequence[SignalResult],
    findings: Sequence[GraphFinding],
    store: EvidenceStore,
    *,
    subject_id: str,
    called_tools: Collection[str],
) -> tuple[Recommendation, EvidenceDraft]:
    """Apply the playbook's criteria and decision rule. Returns the result and its evidence.

    Only signals and findings about subject_id are considered, and a criterion is evaluated only
    if its tool is in called_tools.
    """
    own_signals = [s for s in signals if s.subject_id == subject_id]
    own_findings = [f for f in findings if f.subject_id == subject_id]
    results: list[CriterionResult] = []
    for criterion in playbook.criteria:
        met, detail, refs = _evaluate(criterion, own_signals, own_findings, called_tools)
        evidence_ids = [e.evidence_id for r in refs if (e := store.by_ref(r)) is not None]
        results.append(
            CriterionResult(
                criterion_id=criterion.id,
                description=criterion.description,
                met=bool(met),
                passage_id=criterion.passage_id,
                evidence_ids=evidence_ids,
                detail=detail,
                evaluated=met is not None,
            )
        )
    rule = playbook.decision_rule
    met_ids = [r.criterion_id for r in results if r.evaluated and r.met]
    unknown_ids = [r.criterion_id for r in results if not r.evaluated]
    met_count, unknown, total = len(met_ids), len(unknown_ids), len(results)
    if met_count >= rule.escalate_if_met_at_least:
        action = RecommendedAction.ESCALATE
        confidence = "high" if met_count == total else "medium"
    elif met_count + unknown <= rule.close_if_met_at_most:
        action = RecommendedAction.CLOSE
        confidence = "high" if met_count == 0 and unknown == 0 else "medium"
    else:
        action = RecommendedAction.INSUFFICIENT_EVIDENCE
        confidence = "low"
    passage_ids = sorted({r.passage_id for r in results} | {rule.passage_id})
    recommendation = Recommendation(
        action=action,
        confidence=confidence,
        criteria=results,
        criteria_met=met_count,
        criteria_total=total,
        criteria_unevaluated=unknown,
        rationale=_rationale(met_ids, unknown_ids, total, action, rule.passage_id),
        policy_passage_ids=passage_ids,
    )
    draft = EvidenceDraft(
        kind=EvidenceKind.RECOMMENDATION,
        title="Policy rule engine recommendation",
        summary=f"{action.value}: {met_count} of {total} criteria met"
        + (f", {unknown} not evaluated" if unknown else ""),
        source_system=RULE_ENGINE_NAME,
        content={
            **recommendation.model_dump(mode="json"),
            "decision_rule": rule.model_dump(mode="json"),
        },
        refs=[f"recommendation:{playbook.id}:{playbook.version}"],
    )
    return recommendation, draft
