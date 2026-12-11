import pytest

from finguard.domain.models import Principal, PrincipalKind, Role

ACTOR = Principal(
    principal_id="analyst-1",
    display_name="Alex",
    kind=PrincipalKind.HUMAN,
    roles=[Role.ANALYST],
)


@pytest.mark.contract
class TestAuditContract:
    def test_given_appended_events_when_verified_then_chain_is_valid(self, audit_adapter):
        # Arrange
        for i in range(3):
            audit_adapter.append(ACTOR, f"test.action.{i}", case_id="CASE-1", payload={"i": i})

        # Act
        result = audit_adapter.verify()

        # Assert
        assert result.valid
        assert result.events_checked == 3

    def test_given_events_when_appended_then_sequence_numbers_increase_by_one(self, audit_adapter):
        # Act
        seqs = [audit_adapter.append(ACTOR, "a", payload={}).seq for _ in range(3)]

        # Assert
        assert seqs == [1, 2, 3]

    def test_given_events_when_appended_then_each_links_to_the_previous_hash(self, audit_adapter):
        # Act
        first = audit_adapter.append(ACTOR, "a", payload={})
        second = audit_adapter.append(ACTOR, "b", payload={})

        # Assert
        assert second.prev_hash == first.hash

    def test_given_two_cases_when_filtered_then_only_matching_events_returned(self, audit_adapter):
        # Arrange
        audit_adapter.append(ACTOR, "a", case_id="CASE-1")
        audit_adapter.append(ACTOR, "b", case_id="CASE-2")

        # Act
        events = audit_adapter.events("CASE-1")

        # Assert
        assert [e.action for e in events] == ["a"]

    def test_given_empty_log_when_verified_then_valid_with_zero_events(self, audit_adapter):
        # Act
        result = audit_adapter.verify()

        # Assert
        assert result.valid
        assert result.events_checked == 0
