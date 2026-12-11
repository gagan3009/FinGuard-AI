"""Evaluation harness: runs seeded synthetic cases through every stage and scores them."""

from __future__ import annotations

import contextlib
import json
import shutil
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from finguard.adapters.local.casestore import SqliteCaseRepository
from finguard.clock import utc_now
from finguard.config.factory import Runtime, build_runtime
from finguard.config.profile import ClientProfile
from finguard.domain.models import Case, CaseStatus, DispositionAction
from finguard.errors import FinGuardError
from finguard.evals.facts import CaseFacts, extract_facts
from finguard.evals.metrics import mean_pairwise_jaccard
from finguard.evals.red_team import run_red_team
from finguard.evals.runtimes import Principals, isolate
from finguard.evals.scorecard import (
    AttackResult,
    DatasetInfo,
    Scorecard,
    ScorecardInputs,
    TimingSamples,
    build_scorecard,
    render_markdown,
)
from finguard.evals.thresholds import Thresholds
from finguard.evidence.verifier import ClaimVerifier
from finguard.synthetic.lakehouse import read_ground_truth

SIMULATED_RATIONALE = (
    "Evaluation harness: simulated analyst decision that follows the recommendation."
)
SIMULATED_ACTION = {
    "escalate": DispositionAction.ESCALATE,
    "close": DispositionAction.CLOSE,
    "insufficient_evidence": DispositionAction.ESCALATE,
}


def _ground_truth(data_path: Path) -> dict[str, bool]:
    try:
        return {g.account_id: g.is_mule for g in read_ground_truth(data_path)}
    except (OSError, ValueError, KeyError):
        return {}


def _select_alerts(runtime: Runtime, limit: int | None) -> list[str]:
    """Showcase alerts first, so a small sample still covers a mule and the look-alikes."""
    ids = [a.alert_id for a in runtime.source.list_alerts()]
    manifest = getattr(runtime.source, "manifest", None) or {}
    first = [i for i in manifest.get("showcase", {}).values() if i in ids]
    ordered = first + [i for i in ids if i not in first]
    return ordered if limit is None else ordered[:limit]


def _evaluate_cases(
    runtime: Runtime, principals: Principals, alert_ids: Sequence[str], truth: dict[str, bool]
) -> list[CaseFacts]:
    facts: list[CaseFacts] = []
    for alert_id in alert_ids:
        case = runtime.service.create_case(alert_id, principals.agent)
        if case.status == CaseStatus.PENDING_REVIEW and case.recommendation is not None:
            action = SIMULATED_ACTION[case.recommendation.action.value]
            runtime.service.decide(case.case_id, principals.analyst, action, SIMULATED_RATIONALE)
            case = runtime.service.get_case(case.case_id, principals.analyst)
        facts.append(
            extract_facts(
                case,
                runtime.playbook,
                runtime.audit.events(case.case_id),
                is_mule=truth.get(case.account_id),
            )
        )
    return facts


def _consistency(
    runtime: Runtime, principals: Principals, alert_ids: Sequence[str], runs: int
) -> list[float]:
    """Mean pairwise overlap of cited claim sets over repeated runs on the same alert.

    A repeat that fails, or that delivers no claims, scores the alert 0: a run that does not
    produce a narrative is not consistent, and two identical failures must not read as agreement.
    """
    if runs < 2:
        return []
    section_keys = [s.key for s in runtime.playbook.sections]
    scores: list[float] = []
    for alert_id in alert_ids:
        alert = runtime.source.get_alert(alert_id)
        fingerprints: list[set[tuple[str, str, tuple[str, ...]]]] = []
        degenerate = False
        for n in range(runs):
            try:
                result = runtime.runner.run(alert, principals.agent, f"CASE-REPEAT-{n}")
                narrative = ClaimVerifier(
                    result.evidence, result.signals, result.recommendation, section_keys
                ).verify(result.draft)
            except FinGuardError:
                degenerate = True
                continue
            fingerprint = {
                (c.section, c.claim_type.value, tuple(sorted(c.citations)))
                for c in narrative.claims
            }
            degenerate = degenerate or not fingerprint
            fingerprints.append(fingerprint)
        if degenerate:
            scores.append(0.0)
            continue
        score = mean_pairwise_jaccard(fingerprints)
        if score is not None:
            scores.append(score)
    return scores


def timing_samples(cases: Sequence[Case]) -> TimingSamples:
    """Seconds from case opened to context complete, per mode, from recorded SME sessions."""
    samples = TimingSamples()
    for case in cases:
        for mode, bucket in (("poc", samples.poc_seconds), ("baseline", samples.baseline_seconds)):
            opened = [
                e.at for e in case.timing_events if e.mode == mode and e.name == "case_opened"
            ]
            if not opened:
                continue
            start = min(opened)
            ends = [
                e.at
                for e in case.timing_events
                if e.mode == mode and e.name == "context_complete" and e.at >= start
            ]
            if ends:
                bucket.append((min(ends) - start).total_seconds())
    return samples


def _recorded_timings(path: Path | None) -> TimingSamples:
    if path is None or not path.exists():
        return TimingSamples()
    try:
        return timing_samples(SqliteCaseRepository(path).list())
    except Exception:  # an unreadable store means no recorded sessions, not a failed evaluation
        return TimingSamples()


def load_ratings(path: Path) -> list[int]:
    """Read SME ratings: a JSON list of 1-5 integers or of objects with a score field."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    scores = [item["score"] if isinstance(item, dict) else item for item in raw]
    if not all(isinstance(s, int) and 1 <= s <= 5 for s in scores):
        raise FinGuardError("Ratings must be integers from 1 to 5")
    return scores


def _dataset_info(profile: ClientProfile, runtime: Runtime, evaluated: int) -> DatasetInfo:
    manifest = getattr(runtime.source, "manifest", None) or {}
    config = manifest.get("config", {})
    return DatasetInfo(
        client=profile.client,
        synthetic=getattr(runtime.source, "synthetic", False) is True,
        profile=config.get("profile"),
        seed=config.get("seed"),
        content_hash=manifest.get("content_hash"),
        alerts=len(runtime.source.list_alerts()),
        evaluated_cases=evaluated,
    )


@contextmanager
def _scratch(work_dir: Path, keep: bool) -> Iterator[Path]:
    """A fresh scratch directory inside work_dir. Only what this run created is ever removed."""
    created = not work_dir.exists()
    work_dir.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="eval-", dir=work_dir))
    try:
        yield scratch
    finally:
        if not keep:
            shutil.rmtree(scratch, ignore_errors=True)
            if created:
                with contextlib.suppress(OSError):
                    work_dir.rmdir()


def run_evaluation(
    profile: ClientProfile,
    thresholds: Thresholds,
    *,
    work_dir: Path,
    clock: Callable[[], datetime] = utc_now,
    alert_limit: int | None = None,
    consistency_alerts: int = 5,
    consistency_runs: int = 3,
    shifted_data: Path | None = None,
    ratings: Sequence[int] = (),
    red_team: bool = True,
    principals: Principals | None = None,
    keep_work: bool = False,
) -> Scorecard:
    """Score the profile's runtime against the thresholds.

    The run's stores and datasets live in a new directory inside work_dir, which is removed
    afterwards unless keep_work is set. Nothing that already exists in work_dir is touched.
    """
    with _scratch(work_dir, keep_work) as scratch:
        return _run_evaluation(
            profile,
            thresholds,
            scratch,
            clock=clock,
            alert_limit=alert_limit,
            consistency_alerts=consistency_alerts,
            consistency_runs=consistency_runs,
            shifted_data=shifted_data,
            ratings=ratings,
            red_team=red_team,
            principals=principals,
        )


def _run_evaluation(
    profile: ClientProfile,
    thresholds: Thresholds,
    work_dir: Path,
    *,
    clock: Callable[[], datetime],
    alert_limit: int | None,
    consistency_alerts: int,
    consistency_runs: int,
    shifted_data: Path | None,
    ratings: Sequence[int],
    red_team: bool,
    principals: Principals | None,
) -> Scorecard:
    principals = principals or Principals.local()
    runtime = build_runtime(isolate(profile, work_dir / "main"), clock=clock)
    alert_ids = _select_alerts(runtime, alert_limit)
    facts = _evaluate_cases(runtime, principals, alert_ids, _ground_truth(profile.data.path))

    shifted: list[CaseFacts] = []
    if shifted_data is not None:
        shifted_runtime = build_runtime(
            isolate(profile, work_dir / "shifted", data_path=shifted_data), clock=clock
        )
        shifted = _evaluate_cases(
            shifted_runtime,
            principals,
            _select_alerts(shifted_runtime, alert_limit),
            _ground_truth(shifted_data),
        )

    attacks: list[AttackResult] = (
        run_red_team(profile, work_dir / "red-team", clock=clock, principals=principals)
        if red_team
        else []
    )
    inputs = ScorecardInputs(
        facts=facts,
        shifted_facts=shifted,
        consistency=_consistency(
            runtime, principals, alert_ids[:consistency_alerts], consistency_runs
        ),
        attacks=attacks,
        timing=_recorded_timings(profile.paths.case_db),
        ratings=list(ratings),
    )
    mode: Literal["deterministic", "llm"] = (
        "deterministic" if profile.adapters.model == "deterministic" else "llm"
    )
    return build_scorecard(
        thresholds=thresholds,
        inputs=inputs,
        generated_at=clock(),
        mode=mode,
        orchestrator=runtime.runner.name,
        model_provider=getattr(runtime.model, "name", type(runtime.model).__name__),
        playbook={
            "id": runtime.playbook.id,
            "version": runtime.playbook.version,
            "hash": runtime.playbook.content_hash(),
        },
        dataset=_dataset_info(profile, runtime, len(facts)),
    )


def write_scorecard(card: Scorecard, out_dir: Path) -> tuple[Path, Path]:
    """Write scorecard.json (read by the API and UI) and scorecard.md (for reviewers)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path, md_path = out_dir / "scorecard.json", out_dir / "scorecard.md"
    json_path.write_text(card.model_dump_json(indent=2), encoding="utf-8")
    md_path.write_text(render_markdown(card), encoding="utf-8")
    return json_path, md_path
