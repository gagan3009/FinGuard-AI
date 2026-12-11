import pytest

from finguard.signals.rules import RULES


@pytest.mark.contract
class TestSignalContract:
    @pytest.fixture
    def mule_account(self, source, showcase):
        return source.get_alert(showcase["mule_alert_id"]).account_id

    @pytest.fixture
    def benign_account(self, source, showcase):
        return source.get_alert(showcase["benign_property_sale_alert_id"]).account_id

    def test_given_account_when_scored_then_one_result_per_rule(
        self, signal_adapter, source, mule_account
    ):
        # Act
        codes = [r.code for r in signal_adapter.score_account(mule_account, source.as_of)]

        # Assert
        assert codes[: len(RULES)] == [r.code for r in RULES]

    def test_given_account_when_scored_then_scores_are_probabilities(
        self, signal_adapter, source, mule_account
    ):
        # Act
        results = signal_adapter.score_account(mule_account, source.as_of)

        # Assert
        assert all(0.0 <= r.score <= 1.0 for r in results)

    def test_given_same_input_when_scored_twice_then_signal_ids_are_stable(
        self, signal_adapter, source, mule_account
    ):
        # Act
        first = [r.signal_id for r in signal_adapter.score_account(mule_account, source.as_of)]
        second = [r.signal_id for r in signal_adapter.score_account(mule_account, source.as_of)]

        # Assert
        assert first == second

    def test_given_mule_account_when_scored_then_rapid_pass_through_triggers(
        self, signal_adapter, source, mule_account
    ):
        # Act
        results = {r.code: r for r in signal_adapter.score_account(mule_account, source.as_of)}

        # Assert
        assert results["RULE_RAPID_PASS_THROUGH"].triggered

    def test_given_benign_look_alike_when_scored_then_no_rule_triggers(
        self, signal_adapter, source, benign_account
    ):
        # Act
        results = signal_adapter.score_account(benign_account, source.as_of)

        # Assert
        assert not any(r.triggered for r in results)

    def test_given_every_result_when_inspected_then_signal_id_has_prefix(
        self, signal_adapter, source, mule_account
    ):
        # Act
        results = signal_adapter.score_account(mule_account, source.as_of)

        # Assert
        assert all(r.signal_id.startswith("SIG-") for r in results)
