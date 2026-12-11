from datetime import datetime

import pytest

from finguard.domain.models import Alert, Direction
from finguard.errors import NotFoundError


@pytest.mark.contract
class TestSourceContract:
    def test_given_known_alert_when_get_alert_then_returns_matching_alert(
        self, source_adapter, showcase
    ):
        # Act
        alert = source_adapter.get_alert(showcase["mule_alert_id"])

        # Assert
        assert isinstance(alert, Alert)
        assert alert.alert_id == showcase["mule_alert_id"]

    def test_given_unknown_alert_when_get_alert_then_raises_not_found(self, source_adapter):
        # Act & Assert
        with pytest.raises(NotFoundError):
            source_adapter.get_alert("SYN-ALR-9999")

    def test_given_alerts_when_listed_then_ordered_by_creation_time(self, source_adapter):
        # Act
        times = [a.created_at for a in source_adapter.list_alerts()]

        # Assert
        assert times == sorted(times)

    def test_given_end_bound_when_get_transactions_then_none_after_bound(
        self, source_adapter, showcase
    ):
        # Arrange
        alert = source_adapter.get_alert(showcase["mule_alert_id"])
        end = alert.created_at

        # Act
        txns = source_adapter.get_transactions(alert.account_id, end=end)

        # Assert
        assert txns
        assert all(t.account_id == alert.account_id and t.ts <= end for t in txns)

    def test_given_account_device_when_get_accounts_for_device_then_includes_account(
        self, source_adapter, showcase
    ):
        # Arrange
        account_id = source_adapter.get_alert(showcase["mule_alert_id"]).account_id
        link = source_adapter.get_device_links(account_id)[0]

        # Act
        accounts = {li.account_id for li in source_adapter.get_accounts_for_device(link.device_id)}

        # Assert
        assert account_id in accounts

    def test_given_collector_payee_when_get_payers_then_sorted_and_distinct(
        self, source_adapter, showcase
    ):
        # Arrange
        account_id = source_adapter.get_alert(showcase["mule_alert_id"]).account_id
        payee = next(
            t.counterparty_id
            for t in source_adapter.get_transactions(account_id)
            if t.direction == Direction.OUT and t.counterparty_id.startswith("SYN-BEN-")
        )

        # Act
        payers = source_adapter.get_counterparty_payers(payee)

        # Assert
        assert payers == sorted(set(payers))
        assert account_id in payers

    def test_given_source_when_as_of_read_then_timezone_aware(self, source_adapter):
        # Assert
        assert isinstance(source_adapter.as_of, datetime)
        assert source_adapter.as_of.tzinfo is not None
