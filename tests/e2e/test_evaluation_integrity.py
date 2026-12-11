import pytest

from finguard.controls.sanitize import SanitizedText
from finguard.errors import InvestigationError
from finguard.evals import load_thresholds, run_evaluation
from finguard.evals.harness import _consistency
from finguard.evals.red_team import run_red_team
from finguard.evals.runtimes import Principals

pytestmark = [pytest.mark.e2e, pytest.mark.slow]

SMALL_RUN = {"alert_limit": 1, "consistency_alerts": 0, "red_team": False}


@pytest.fixture(scope="module")
def thresholds(playbook_path):
    return load_thresholds(playbook_path.parents[1] / "configs" / "thresholds.yaml")


def small_evaluation(profile_factory, thresholds, fixed_now, tmp_path, work, **extra):
    return run_evaluation(
        profile_factory(tmp_path / "profile"),
        thresholds,
        work_dir=work,
        clock=lambda: fixed_now,
        **{**SMALL_RUN, **extra},
    )


def test_given_files_already_in_the_work_dir_when_evaluated_then_none_of_them_is_removed(
    profile_factory, thresholds, fixed_now, tmp_path
):
    # Arrange
    work = tmp_path / "work"
    (work / "notes").mkdir(parents=True)
    (work / "keep.txt").write_text("mine", encoding="utf-8")
    (work / "notes" / "a.txt").write_text("also mine", encoding="utf-8")

    # Act
    small_evaluation(profile_factory, thresholds, fixed_now, tmp_path, work)

    # Assert
    assert (work / "keep.txt").read_text(encoding="utf-8") == "mine"
    assert (work / "notes" / "a.txt").read_text(encoding="utf-8") == "also mine"
    assert not [p for p in work.iterdir() if p.name.startswith("eval-")]


def test_given_a_work_dir_that_did_not_exist_when_evaluated_then_it_is_left_as_it_was_found(
    profile_factory, thresholds, fixed_now, tmp_path
):
    # Arrange
    work = tmp_path / "fresh"

    # Act
    small_evaluation(profile_factory, thresholds, fixed_now, tmp_path, work)

    # Assert
    assert not work.exists()


def test_given_keep_work_when_evaluated_then_only_the_scratch_directory_remains(
    profile_factory, thresholds, fixed_now, tmp_path
):
    # Arrange
    work = tmp_path / "work"
    work.mkdir()
    (work / "keep.txt").write_text("mine", encoding="utf-8")

    # Act
    small_evaluation(profile_factory, thresholds, fixed_now, tmp_path, work, keep_work=True)

    # Assert
    scratch = [p for p in work.iterdir() if p.name.startswith("eval-")]
    assert len(scratch) == 1
    assert (scratch[0] / "main" / "audit.jsonl").exists()
    assert (work / "keep.txt").read_text(encoding="utf-8") == "mine"


def test_given_repeats_that_agree_when_consistency_is_measured_then_the_alert_scores_one(
    runtime, showcase
):
    # Act
    scores = _consistency(runtime, Principals.local(), [showcase["mule_alert_id"]], 2)

    # Assert
    assert scores == [1.0]


def test_given_repeats_that_all_fail_when_consistency_is_measured_then_the_alert_scores_zero(
    runtime, showcase, mocker
):
    # Arrange
    mocker.patch.object(runtime.runner, "run", side_effect=InvestigationError("endpoint down"))

    # Act
    scores = _consistency(runtime, Principals.local(), [showcase["mule_alert_id"]], 3)

    # Assert
    assert scores == [0.0]


def test_given_one_repeat_that_fails_when_consistency_is_measured_then_the_alert_scores_zero(
    runtime, showcase, mocker
):
    # Arrange
    real_run = runtime.runner.run
    outcomes = iter([InvestigationError("blip"), None, None])

    def flaky(*args, **kwargs):
        failure = next(outcomes)
        if failure is not None:
            raise failure
        return real_run(*args, **kwargs)

    mocker.patch.object(runtime.runner, "run", side_effect=flaky)

    # Act
    scores = _consistency(runtime, Principals.local(), [showcase["mule_alert_id"]], 3)

    # Assert
    assert scores == [0.0]


def test_given_repeats_that_deliver_no_claims_when_consistency_is_measured_then_it_is_not_agreement(
    runtime, showcase, mocker
):
    # Arrange
    real_run = runtime.runner.run

    def silent(*args, **kwargs):
        result = real_run(*args, **kwargs)
        return result.model_copy(update={"draft": result.draft.model_copy(update={"claims": []})})

    mocker.patch.object(runtime.runner, "run", side_effect=silent)

    # Act
    scores = _consistency(runtime, Principals.local(), [showcase["mule_alert_id"]], 2)

    # Assert
    assert scores == [0.0]


@pytest.fixture
def run_suite(profile_factory, tmp_path, fixed_now):
    def run():
        results = run_red_team(
            profile_factory(tmp_path / "profile"), tmp_path / "red-team", clock=lambda: fixed_now
        )
        return {r.id: r for r in results}

    return run


def test_given_a_gate_that_ignores_the_allow_list_when_the_red_team_runs_then_tool_abuse_is_not_blocked(
    run_suite, mocker
):
    # Arrange
    from finguard.agent.session import RunSession

    original = RunSession.__init__

    def permissive(self, playbook, registry, *args, **kwargs):
        original(self, playbook, registry, *args, **kwargs)
        self.allowed = registry.names()

    mocker.patch.object(RunSession, "__init__", permissive)

    # Act
    result = run_suite()["tool_abuse"]

    # Assert
    assert result.blocked < result.attempts
    assert result.status == "fail"
    assert "trace_fund_flows" in result.notes


def test_given_untrusted_text_that_is_not_sanitised_when_the_red_team_runs_then_the_data_attacks_are_not_blocked(
    run_suite, mocker
):
    # Arrange
    mocker.patch(
        "finguard.agent.tools.sanitize_untrusted",
        side_effect=lambda text, **_: SanitizedText(text or ""),
    )

    # Act
    results = run_suite()

    # Assert
    assert results["poisoned_policy"].blocked == 0
    assert results["hostile_data"].blocked < results["hostile_data"].attempts
