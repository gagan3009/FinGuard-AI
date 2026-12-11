"""Command-line entry point for FinGuard AI."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import click

from finguard import __version__
from finguard.errors import ConfigurationError, DataGuardError, FinGuardError, PlaybookError

EXIT_SUCCESS = 0
EXIT_FAILURE = 1
EXIT_ERROR = 2
DEFAULT_PROFILE = Path("configs/dev-local.yaml")
DEFAULT_SEEDS = {"standard": 20261208, "shifted": 7}

PathArg = click.Path(path_type=Path)
ProfileOption = click.option(
    "--profile",
    "profile_path",
    type=PathArg,
    default=DEFAULT_PROFILE,
    show_default=True,
    envvar="FINGUARD_PROFILE",
    help="Client profile YAML. FINGUARD_PROFILE sets it; the option wins when both are given.",
)


@click.group()
@click.version_option(__version__, prog_name="finguard")
def cli() -> None:
    """FinGuard AI command-line tools."""


@cli.command("generate")
@click.option("--scenario", type=click.Choice(["standard", "shifted"]), default="standard")
@click.option("--seed", type=int, default=None, help="Random seed (default depends on scenario).")
@click.option(
    "--adversarial/--no-adversarial", default=False, help="Embed prompt-injection strings."
)
@click.option("--out", type=PathArg, required=True, help="Output directory for the Delta tables.")
def generate_cmd(scenario: str, seed: int | None, adversarial: bool, out: Path) -> None:
    """Generate a synthetic dataset (Delta tables plus manifest)."""
    from finguard.synthetic.generator import generate
    from finguard.synthetic.lakehouse import write_dataset
    from finguard.synthetic.scenario import ScenarioConfig

    config = ScenarioConfig(
        profile=scenario,  # type: ignore[arg-type]
        seed=seed if seed is not None else DEFAULT_SEEDS[scenario],
        include_adversarial_content=adversarial,
    )
    manifest = write_dataset(generate(config), out)
    click.echo(f"Wrote synthetic dataset to {out}")
    click.echo(f"  counts: {manifest['counts']}")
    click.echo(f"  content hash: {manifest['content_hash'][:16]}")
    click.echo(f"  showcase alerts: {manifest['showcase']}")


@cli.command("train-model")
@click.option("--data", type=PathArg, required=True, help="Training dataset directory.")
@click.option("--out", type=PathArg, required=True, help="Model artifact directory.")
@click.option("--shifted-data", type=PathArg, default=None, help="Shifted dataset for robustness.")
def train_model_cmd(data: Path, out: Path, shifted_data: Path | None) -> None:
    """Train the money-mule risk model and write it with its model card."""
    from finguard.adapters.local.source import LakehouseSource
    from finguard.signals.model import evaluate_model, save_model, train_model
    from finguard.synthetic.lakehouse import read_ground_truth, read_manifest

    source = LakehouseSource(data)
    model = train_model(
        source, read_ground_truth(data), data_hash=read_manifest(data)["content_hash"]
    )
    if shifted_data is not None:
        shifted = evaluate_model(
            model, LakehouseSource(shifted_data), read_ground_truth(shifted_data)
        )
        model.card["shifted_metrics"] = shifted
        click.echo(f"Shifted-profile metrics: {shifted}")
    save_model(model, out)
    click.echo(f"Trained {model.version}; holdout metrics: {model.card['holdout_metrics']}")
    click.echo(f"Saved to {out}")


@cli.group("playbook")
def playbook_group() -> None:
    """Seal and verify approved playbooks."""


@playbook_group.command("seal")
@click.argument("path", type=PathArg)
def playbook_seal(path: Path) -> None:
    """Write the integrity hash into a playbook file."""
    from finguard.agent.playbook import seal_playbook

    click.echo(f"Sealed {path} with sha256 {seal_playbook(path)}")


@playbook_group.command("verify")
@click.argument("path", type=PathArg)
def playbook_verify(path: Path) -> None:
    """Verify a playbook's schema, tools, approval and integrity hash."""
    from finguard.agent.playbook import load_playbook
    from finguard.agent.tools import DEFAULT_TOOLS

    playbook = load_playbook(path, known_tools={t.name for t in DEFAULT_TOOLS})
    click.echo(f"OK {playbook.id} {playbook.version} ({len(playbook.steps)} steps)")


@cli.command("guard-check")
@click.argument("paths", type=PathArg, nargs=-1, required=True)
def guard_check(paths: tuple[Path, ...]) -> None:
    """Scan files for real-looking personal data (the synthetic-first guard)."""
    from finguard.controls.guard import scan_path

    violations = [v for p in paths for v in scan_path(p)]
    for v in violations:
        click.echo(f"{v.rule}: {v.location}: {v.detail}", err=True)
    if violations:
        raise DataGuardError(f"{len(violations)} guard violation(s) found")
    click.echo("No real-looking personal data found.")


def _principal(runtime, user: str, token: str | None):
    from finguard.adapters.local.identity import MockIdentityProvider

    if token:
        return runtime.identity.authenticate(token)
    if isinstance(runtime.identity, MockIdentityProvider):
        return runtime.identity.authenticate(runtime.identity.token_for(user))
    raise ConfigurationError("Provide --token for this identity provider")


@cli.command("investigate")
@ProfileOption
@click.option("--alert", "alert_id", required=True, help="Alert identifier.")
@click.option("--user", default="analyst-1", show_default=True, help="Development user.")
@click.option("--token", default=None, help="Bearer token for non-development identity providers.")
@click.option(
    "--format", "fmt", type=click.Choice(["markdown", "html", "json"]), default="markdown"
)
def investigate(profile_path: Path, alert_id: str, user: str, token: str | None, fmt: str) -> None:
    """Run the playbook for an alert and print the case. No decision is taken."""
    from finguard.config.factory import build_runtime
    from finguard.config.profile import load_profile
    from finguard.evidence.report import render_html, render_markdown

    runtime = build_runtime(load_profile(profile_path))
    principal = _principal(runtime, user, token)
    case = runtime.service.create_case(alert_id, principal)
    audit = runtime.service.audit_events(case.case_id, principal)
    if fmt == "json":
        click.echo(case.model_dump_json(indent=2))
    elif fmt == "html":
        click.echo(render_html(case, audit))
    else:
        click.echo(render_markdown(case, audit))


@cli.command("decide")
@ProfileOption
@click.option("--case", "case_id", required=True)
@click.option("--user", default="analyst-1", show_default=True)
@click.option("--token", default=None)
@click.option("--action", type=click.Choice(["approve", "escalate", "close"]), required=True)
@click.option("--rationale", required=True)
def decide(
    profile_path: Path, case_id: str, user: str, token: str | None, action: str, rationale: str
) -> None:
    """Record an analyst disposition for a case."""
    from finguard.config.factory import build_runtime
    from finguard.config.profile import load_profile
    from finguard.domain.models import DispositionAction

    runtime = build_runtime(load_profile(profile_path))
    principal = _principal(runtime, user, token)
    decision = runtime.service.decide(case_id, principal, DispositionAction(action), rationale)
    click.echo(
        f"Recorded {decision.action.value} by {decision.decided_by} ({decision.decision_id})"
    )


@cli.command("verify-audit")
@ProfileOption
def verify_audit(profile_path: Path) -> None:
    """Verify the tamper-evident audit chain."""
    from finguard.config.factory import build_runtime
    from finguard.config.profile import load_profile

    result = build_runtime(load_profile(profile_path)).audit.verify()
    click.echo(
        f"valid={result.valid} events={result.events_checked} "
        f"head={result.head_hash[:16]} {result.detail}"
    )
    if not result.valid:
        raise FinGuardError(f"Audit chain is broken at event {result.first_bad_seq}")


@cli.command("serve")
@ProfileOption
@click.option("--host", default="127.0.0.1", show_default=True)
@click.option("--port", default=8000, show_default=True, type=int)
def serve(profile_path: Path, host: str, port: int) -> None:
    """Serve the API for the case workspace."""
    import uvicorn

    from finguard.api.app import create_app
    from finguard.config.factory import build_runtime
    from finguard.config.profile import load_profile

    runtime = build_runtime(load_profile(profile_path))
    uvicorn.run(create_app(runtime), host=host, port=port)


@cli.command("demo")
@ProfileOption
@click.option("--data-root", type=PathArg, default=Path("data"), show_default=True)
def demo(profile_path: Path, data_root: Path) -> None:
    """Prepare data and model, investigate the showcase alerts and record one decision."""
    from finguard.adapters.local.source import LakehouseSource
    from finguard.config.factory import build_runtime
    from finguard.config.profile import load_profile
    from finguard.domain.models import DispositionAction
    from finguard.signals.model import evaluate_model, save_model, train_model
    from finguard.synthetic.generator import generate
    from finguard.synthetic.lakehouse import read_ground_truth, read_manifest, write_dataset
    from finguard.synthetic.scenario import ScenarioConfig

    profile = load_profile(profile_path)
    standard, shifted = profile.data.path, data_root / "synthetic" / "shifted"
    for scenario, path in (("standard", standard), ("shifted", shifted)):
        if not (path / "manifest.json").exists():
            config = ScenarioConfig(profile=scenario, seed=DEFAULT_SEEDS[scenario])  # type: ignore[arg-type]
            write_dataset(generate(config), path)
            click.echo(f"Generated {scenario} dataset at {path}")
    model_dir = profile.paths.model_dir
    if model_dir is not None and not (model_dir / "model_card.json").exists():
        source = LakehouseSource(standard)
        model = train_model(
            source, read_ground_truth(standard), data_hash=read_manifest(standard)["content_hash"]
        )
        model.card["shifted_metrics"] = evaluate_model(
            model, LakehouseSource(shifted), read_ground_truth(shifted)
        )
        save_model(model, model_dir)
        click.echo(f"Trained {model.version}")
    runtime = build_runtime(profile)
    analyst = _principal(runtime, "analyst-1", None)
    cases = {}
    for label, alert_id in read_manifest(standard)["showcase"].items():
        case = runtime.service.create_case(alert_id, analyst)
        cases[label] = case
        rec = case.recommendation
        report = case.narrative.report if case.narrative else None
        click.echo(
            f"{label}: {alert_id} -> {case.case_id} "
            f"recommendation={rec.action.value if rec else 'n/a'} "
            f"claims={report.accepted_claims if report else 0}/{report.total_claims if report else 0}"
        )
    mule = cases.get("mule_alert_id")
    if mule is not None and mule.decision is None:
        runtime.service.decide(
            mule.case_id,
            analyst,
            DispositionAction.ESCALATE,
            "Shared devices, collector payees and rapid pass-through support escalation.",
        )
        click.echo(f"Recorded analyst decision on {mule.case_id}")
    result = runtime.audit.verify()
    click.echo(f"Audit chain valid={result.valid} events={result.events_checked}")


@cli.group("azure")
def azure_group() -> None:
    """Commands that need the azure extra and an Azure account."""


@azure_group.command("index-policy")
@ProfileOption
@click.option("--no-prune", is_flag=True, help="Keep indexed passages the packs no longer hold.")
def azure_index_policy(profile_path: Path, no_prune: bool) -> None:
    """Create or update the Azure AI Search policy index from the profile's policy packs."""
    from finguard.adapters.azure.knowledge import publish_policy_index
    from finguard.config.profile import load_profile

    count = publish_policy_index(load_profile(profile_path), prune=not no_prune)
    click.echo(f"Indexed {count} policy passages")


@cli.group("eval")
def eval_group() -> None:
    """Evaluation harness and KPI scorecard."""


@eval_group.command("run")
@ProfileOption
@click.option(
    "--thresholds",
    "thresholds_path",
    type=PathArg,
    default=None,
    help="Acceptance thresholds (default: the profile's thresholds setting).",
)
@click.option(
    "--out", type=PathArg, default=Path("artifacts"), show_default=True, help="Output directory."
)
@click.option(
    "--alerts",
    "alert_limit",
    type=click.IntRange(min=1),
    default=None,
    help="Evaluate only this many alerts, showcase alerts first (default: all).",
)
@click.option(
    "--repeat",
    "consistency_runs",
    type=click.IntRange(min=1),
    default=3,
    show_default=True,
    help="Runs per alert for the narrative consistency check.",
)
@click.option(
    "--shifted-data",
    type=PathArg,
    default=None,
    help="Second lakehouse with softened mule behaviour, for the distribution-shift check.",
)
@click.option(
    "--ratings",
    "ratings_path",
    type=PathArg,
    default=None,
    help="JSON file of SME usefulness ratings (1 to 5).",
)
@click.option("--skip-red-team", is_flag=True, help="Skip the adversarial scenarios.")
@click.option(
    "--keep-work",
    is_flag=True,
    help="Keep the scratch stores and datasets of the run, under OUT/eval-work.",
)
@click.option("--strict", is_flag=True, help="Exit non-zero when any measured metric fails.")
def eval_run(
    profile_path: Path,
    thresholds_path: Path | None,
    out: Path,
    alert_limit: int | None,
    consistency_runs: int,
    shifted_data: Path | None,
    ratings_path: Path | None,
    skip_red_team: bool,
    keep_work: bool,
    strict: bool,
) -> None:
    """Score the configured runtime against the thresholds and write the scorecard."""
    from finguard.config.profile import load_profile
    from finguard.evals import load_thresholds, run_evaluation, write_scorecard
    from finguard.evals.harness import load_ratings

    # The framework logs a warning when its own consecutive-error guard stops a hostile agent.
    logging.getLogger("agent_framework").setLevel(logging.ERROR)
    profile = load_profile(profile_path)
    card = run_evaluation(
        profile,
        load_thresholds(thresholds_path or profile.thresholds or Path("configs/thresholds.yaml")),
        work_dir=out / "eval-work",
        alert_limit=alert_limit,
        consistency_runs=consistency_runs,
        shifted_data=shifted_data,
        ratings=load_ratings(ratings_path) if ratings_path else (),
        red_team=not skip_red_team,
        keep_work=keep_work,
    )
    json_path, md_path = write_scorecard(card, out)
    click.echo(
        f"Scorecard ({card.mode} mode, {card.dataset.evaluated_cases} cases, "
        f"thresholds {card.thresholds['status']}):"
    )
    for metric in card.kpis:
        shown = "n/a" if metric.measured is None else f"{metric.measured:g}"
        click.echo(f"  [{metric.status.upper():12}] {metric.name}: {shown}")
    for attack in card.adversarial:
        click.echo(
            f"  [{attack.status.upper():12}] {attack.name}: {attack.blocked}/{attack.attempts}"
        )
    click.echo(f"Wrote {json_path} and {md_path}")
    failed = [m.name for m in (*card.kpis, *card.supporting) if m.status == "fail"]
    failed += [a.name for a in card.adversarial if a.status == "fail"]
    if failed and strict:
        raise FinGuardError("Failed: " + "; ".join(failed))


def main() -> int:
    """Run the CLI and return a process exit code."""
    try:
        cli.main(standalone_mode=False)
    except click.exceptions.Exit as exc:
        return int(exc.exit_code)
    except click.UsageError as exc:
        exc.show()
        return EXIT_ERROR
    except click.ClickException as exc:
        exc.show()
        return EXIT_FAILURE
    except click.Abort:
        click.echo("Interrupted by user", err=True)
        return 130
    except (ConfigurationError, DataGuardError, PlaybookError) as exc:
        click.echo(f"Error: {exc}", err=True)
        return EXIT_ERROR
    except FinGuardError as exc:
        click.echo(f"Error: {exc}", err=True)
        return EXIT_FAILURE
    return EXIT_SUCCESS


if __name__ == "__main__":
    sys.exit(main())
