from pathlib import Path

import yaml
from click.testing import CliRunner

from finguard import __version__
from finguard.cli import cli
from finguard.errors import DataGuardError, PlaybookError

REPO = Path(__file__).resolve().parents[2]
THRESHOLDS = REPO / "configs" / "thresholds.yaml"


def write_profile(tmp_path, dataset_root, model_dir) -> Path:
    profile = {
        "client": "cli-test",
        "environment": "dev",
        "data": {"mode": "synthetic", "path": str(dataset_root)},
        "playbook": {"path": str(REPO / "playbooks" / "money-mule.yaml")},
        "policy_packs": [str(REPO / "packs" / "policy" / "neutral")],
        "paths": {
            "audit_log": str(tmp_path / "audit.jsonl"),
            "case_db": str(tmp_path / "cases.sqlite3"),
            "model_dir": str(model_dir),
        },
    }
    path = tmp_path / "profile.yaml"
    path.write_text(yaml.safe_dump(profile), encoding="utf-8")
    return path


def test_given_version_flag_when_invoked_then_prints_package_version():
    # Arrange
    runner = CliRunner()

    # Act
    result = runner.invoke(cli, ["--version"])

    # Assert
    assert result.exit_code == 0
    assert __version__ in result.output


def test_given_shipped_playbooks_when_verified_then_both_pass_their_integrity_check():
    # Arrange
    runner = CliRunner()

    # Act
    results = [
        runner.invoke(cli, ["playbook", "verify", str(REPO / "playbooks" / name)])
        for name in ("money-mule.yaml", "structuring-review.yaml")
    ]

    # Assert
    assert [r.exit_code for r in results] == [0, 0]
    assert all(r.output.startswith("OK") for r in results)


def test_given_an_edited_playbook_when_verified_then_the_command_fails(tmp_path):
    # Arrange
    text = (REPO / "playbooks" / "money-mule.yaml").read_text(encoding="utf-8")
    edited = tmp_path / "money-mule.yaml"
    edited.write_text(text.replace("max_tool_calls: 32", "max_tool_calls: 64"), encoding="utf-8")

    # Act
    result = CliRunner().invoke(cli, ["playbook", "verify", str(edited)])

    # Assert
    assert result.exit_code != 0
    assert isinstance(result.exception, PlaybookError)


def test_given_real_looking_personal_data_when_guard_checked_then_the_command_fails(tmp_path):
    # Arrange
    leaky = tmp_path / "notes.md"
    leaky.write_text("Contact jane.doe@gmail.com about the case.", encoding="utf-8")

    # Act
    result = CliRunner().invoke(cli, ["guard-check", str(tmp_path)])

    # Assert
    assert result.exit_code != 0
    assert isinstance(result.exception, DataGuardError)


def test_given_a_profile_when_eval_run_then_scorecard_files_are_written(
    tmp_path, dataset_root, model_dir
):
    # Arrange
    profile = write_profile(tmp_path, dataset_root, model_dir)
    out = tmp_path / "artifacts"

    # Act
    result = CliRunner().invoke(
        cli,
        [
            "eval",
            "run",
            "--profile",
            str(profile),
            "--thresholds",
            str(THRESHOLDS),
            "--out",
            str(out),
            "--alerts",
            "3",
            "--repeat",
            "2",
            "--skip-red-team",
        ],
    )

    # Assert
    assert result.exit_code == 0, result.output
    assert "Scorecard (deterministic mode, 3 cases" in result.output
    assert (out / "scorecard.json").exists()
    assert (out / "scorecard.md").read_text(encoding="utf-8").startswith("# FinGuard AI scorecard")


def test_given_an_unreachable_target_when_eval_run_strict_then_the_command_fails_but_lenient_passes(
    tmp_path, dataset_root, model_dir
):
    # Arrange
    profile = write_profile(tmp_path, dataset_root, model_dir)
    thresholds = tmp_path / "impossible.yaml"
    thresholds.write_text(
        yaml.safe_dump(
            {
                "version": "1",
                "status": "proposed",
                "kpis": {
                    "citation_coverage": {"name": "Coverage", "target": 1.5, "operator": ">="}
                },
                "supporting": {},
            }
        ),
        encoding="utf-8",
    )
    base = [
        "eval",
        "run",
        "--profile",
        str(profile),
        "--thresholds",
        str(thresholds),
        "--out",
        str(tmp_path / "artifacts"),
        "--alerts",
        "2",
        "--repeat",
        "1",
        "--skip-red-team",
    ]

    # Act
    lenient = CliRunner().invoke(cli, base)
    strict = CliRunner().invoke(cli, [*base, "--strict"])

    # Assert
    assert lenient.exit_code == 0
    assert "[FAIL" in lenient.output
    assert strict.exit_code != 0
