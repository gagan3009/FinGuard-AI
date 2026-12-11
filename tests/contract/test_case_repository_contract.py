from datetime import UTC, datetime, timedelta

import pytest

from finguard.domain.models import Case, CaseStatus
from finguard.errors import ConflictError, NotFoundError

T0 = datetime(2026, 3, 31, 12, 0, tzinfo=UTC)


def make_case(case_id: str, alert_id: str, status: CaseStatus, minutes: int = 0) -> Case:
    return Case(
        case_id=case_id,
        alert_id=alert_id,
        account_id="SYN-ACC-00001",
        status=status,
        created_at=T0 + timedelta(minutes=minutes),
        created_by="analyst-1",
        playbook_id="pb",
        playbook_version="1.0.0",
        playbook_hash="hash",
        orchestrator="scripted-playbook",
    )


@pytest.mark.contract
class TestCaseRepositoryContract:
    def test_given_saved_case_when_get_then_round_trips_equal(self, repository_adapter):
        # Arrange
        case = make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW)
        repository_adapter.save(case)

        # Act
        loaded = repository_adapter.get("CASE-1")

        # Assert
        assert loaded == case

    def test_given_unknown_case_when_get_then_raises_not_found(self, repository_adapter):
        # Act & Assert
        with pytest.raises(NotFoundError):
            repository_adapter.get("CASE-MISSING")

    def test_given_updated_case_when_saved_again_then_latest_state_is_returned(
        self, repository_adapter
    ):
        # Arrange
        case = make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW)
        repository_adapter.save(case)
        case.status = CaseStatus.CLOSED
        repository_adapter.save(case)

        # Act
        loaded = repository_adapter.get("CASE-1")

        # Assert
        assert loaded.status == CaseStatus.CLOSED

    def test_given_cases_when_listed_by_status_then_only_matching_returned(
        self, repository_adapter
    ):
        # Arrange
        repository_adapter.save(make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW))
        repository_adapter.save(make_case("CASE-2", "ALR-2", CaseStatus.CLOSED, minutes=1))

        # Act
        closed = repository_adapter.list(status=CaseStatus.CLOSED)

        # Assert
        assert [c.case_id for c in closed] == ["CASE-2"]

    def test_given_alert_with_two_cases_when_get_by_alert_then_latest_returned(
        self, repository_adapter
    ):
        # Arrange
        repository_adapter.save(make_case("CASE-1", "ALR-1", CaseStatus.CLOSED, minutes=0))
        repository_adapter.save(make_case("CASE-2", "ALR-1", CaseStatus.PENDING_REVIEW, minutes=5))

        # Act
        latest = repository_adapter.get_by_alert("ALR-1")

        # Assert
        assert latest is not None
        assert latest.case_id == "CASE-2"

    def test_given_alert_without_case_when_get_by_alert_then_none(self, repository_adapter):
        # Act & Assert
        assert repository_adapter.get_by_alert("ALR-NONE") is None

    def test_given_each_save_when_revision_is_read_then_it_increases_by_one(
        self, repository_adapter
    ):
        # Arrange
        case = make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW)
        assert case.revision == 0

        # Act
        repository_adapter.save(case)
        first = case.revision
        repository_adapter.save(case)

        # Assert
        assert (first, case.revision) == (1, 2)
        assert repository_adapter.get("CASE-1").revision == 2

    def test_given_stale_copy_when_saved_then_conflict_is_raised_and_nothing_is_lost(
        self, repository_adapter
    ):
        # Arrange
        repository_adapter.save(make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW))
        decided, stale = repository_adapter.get("CASE-1"), repository_adapter.get("CASE-1")
        decided.status = CaseStatus.ESCALATED
        repository_adapter.save(decided)
        stale.status = CaseStatus.CLOSED

        # Act & Assert
        with pytest.raises(ConflictError):
            repository_adapter.save(stale)
        assert repository_adapter.get("CASE-1").status == CaseStatus.ESCALATED

    def test_given_existing_case_id_when_a_new_copy_is_saved_then_conflict_is_raised(
        self, repository_adapter
    ):
        # Arrange
        repository_adapter.save(make_case("CASE-1", "ALR-1", CaseStatus.CLOSED))

        # Act & Assert
        with pytest.raises(ConflictError):
            repository_adapter.save(make_case("CASE-1", "ALR-1", CaseStatus.PENDING_REVIEW))
        assert repository_adapter.get("CASE-1").status == CaseStatus.CLOSED
