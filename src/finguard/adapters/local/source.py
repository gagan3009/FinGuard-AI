"""SourceConnector backed by the local Delta lakehouse (synthetic data only)."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, TypeVar

from finguard.controls import guard
from finguard.domain.models import (
    Account,
    Alert,
    AlertStatus,
    Beneficiary,
    CounterpartyType,
    Customer,
    Device,
    DeviceLink,
    Direction,
    Transaction,
)
from finguard.errors import NotFoundError
from finguard.synthetic import lakehouse

V = TypeVar("V")
TableReader = Callable[[str], Sequence[Any]]


@dataclass(frozen=True)
class SourceSnapshot:
    """Whole-table access for local graph building and model training."""

    accounts: list[Account]
    customers: list[Customer]
    devices: list[Device]
    device_links: list[DeviceLink]
    beneficiaries: list[Beneficiary]
    transactions: list[Transaction]


class LakehouseSource:
    """Loads Delta tables into memory behind the synthetic-first data guard.

    By default tables come from a local directory. Pass a table reader and a manifest to load
    the same table layout from elsewhere (for example OneLake in a Fabric lakehouse).
    """

    name = "local-lakehouse"

    def __init__(
        self,
        root: Path | str | None,
        *,
        enforce_guard: bool = True,
        reader: TableReader | None = None,
        manifest: dict[str, Any] | None = None,
    ) -> None:
        self.root = root
        if manifest is None:
            if root is None:
                raise ValueError("Provide a root directory or a manifest")
            manifest = lakehouse.read_manifest(Path(root))
        self.manifest = manifest
        self.synthetic: bool = self.manifest.get("synthetic") is True
        self.as_of: datetime = datetime.fromisoformat(self.manifest["as_of"])
        if reader is None:
            if root is None:
                raise ValueError("Provide a root directory or a table reader")
            base = Path(root)

            def reader(name: str) -> Sequence[Any]:
                return lakehouse.read_table(base, name)

        self._accounts = {a.account_id: a for a in reader("accounts")}
        self._customers = {c.customer_id: c for c in reader("customers")}
        self._devices = {d.device_id: d for d in reader("devices")}
        self._beneficiaries = {b.beneficiary_id: b for b in reader("beneficiaries")}
        self._alerts = {a.alert_id: a for a in reader("alerts")}
        self._links = list(reader("device_links"))
        self._transactions = list(reader("transactions"))
        if enforce_guard:
            self._enforce_guard()
        self._txns_by_account: dict[str, list[Transaction]] = defaultdict(list)
        self._payers: dict[str, set[str]] = defaultdict(set)
        for txn in self._transactions:
            self._txns_by_account[txn.account_id].append(txn)
            if (
                txn.direction == Direction.OUT
                and txn.counterparty_type != CounterpartyType.EXTERNAL
            ):
                self._payers[txn.counterparty_id].add(txn.account_id)
        self._links_by_account: dict[str, list[DeviceLink]] = defaultdict(list)
        self._links_by_device: dict[str, list[DeviceLink]] = defaultdict(list)
        for link in self._links:
            self._links_by_account[link.account_id].append(link)
            self._links_by_device[link.device_id].append(link)

    def _enforce_guard(self) -> None:
        violations = guard.check_manifest(self.manifest)
        for table, ids in (
            ("accounts", self._accounts),
            ("customers", self._customers),
            ("devices", self._devices),
            ("beneficiaries", self._beneficiaries),
            ("alerts", self._alerts),
        ):
            violations += guard.check_ids(table, ids)
        violations += guard.check_ids("transactions", (t.txn_id for t in self._transactions))
        violations += guard.check_rows(
            "customers", (c.model_dump(mode="json") for c in self._customers.values())
        )
        violations += guard.check_rows(
            "beneficiaries", (b.model_dump(mode="json") for b in self._beneficiaries.values())
        )
        violations += guard.check_rows(
            "transactions", (t.model_dump(mode="json") for t in self._transactions)
        )
        guard.enforce(violations)

    def snapshot(self) -> SourceSnapshot:
        return SourceSnapshot(
            accounts=list(self._accounts.values()),
            customers=list(self._customers.values()),
            devices=list(self._devices.values()),
            device_links=list(self._links),
            beneficiaries=list(self._beneficiaries.values()),
            transactions=list(self._transactions),
        )

    def list_alerts(self, status: AlertStatus | None = None) -> list[Alert]:
        alerts = sorted(self._alerts.values(), key=lambda a: (a.created_at, a.alert_id))
        return [a for a in alerts if status is None or a.status == status]

    def get_alert(self, alert_id: str) -> Alert:
        return self._lookup(self._alerts, alert_id, "alert")

    def get_account(self, account_id: str) -> Account:
        return self._lookup(self._accounts, account_id, "account")

    def get_customer(self, customer_id: str) -> Customer:
        return self._lookup(self._customers, customer_id, "customer")

    def get_transactions(
        self,
        account_id: str,
        *,
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> list[Transaction]:
        self.get_account(account_id)
        return [
            t
            for t in self._txns_by_account.get(account_id, [])
            if (start is None or t.ts >= start) and (end is None or t.ts <= end)
        ]

    def get_device_links(self, account_id: str) -> list[DeviceLink]:
        self.get_account(account_id)
        return list(self._links_by_account.get(account_id, []))

    def get_device(self, device_id: str) -> Device:
        return self._lookup(self._devices, device_id, "device")

    def get_accounts_for_device(self, device_id: str) -> list[DeviceLink]:
        self.get_device(device_id)
        return list(self._links_by_device.get(device_id, []))

    def get_beneficiary(self, beneficiary_id: str) -> Beneficiary:
        return self._lookup(self._beneficiaries, beneficiary_id, "beneficiary")

    def get_counterparty_payers(self, counterparty_id: str) -> list[str]:
        return sorted(self._payers.get(counterparty_id, set()))

    @staticmethod
    def _lookup(table: dict[str, V], key: str, kind: str) -> V:
        try:
            return table[key]
        except KeyError:
            raise NotFoundError(f"Unknown {kind}: {key}") from None
