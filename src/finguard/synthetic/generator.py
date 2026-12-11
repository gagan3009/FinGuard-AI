"""Seeded synthetic data generator for the money-mule scenario.

The generator produces a bank-like population with ground-truth labels, benign look-alikes
that resemble mule behaviour, and mule rings that share devices and collector beneficiaries.
All identifiers carry the SYN- prefix. The same ScenarioConfig always yields the same data
within a pinned numpy version.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, TypeVar

import numpy as np

from finguard.domain.canonical import sha256_hex
from finguard.domain.models import (
    SCHEMA_VERSION,
    Account,
    Alert,
    Beneficiary,
    Channel,
    CounterpartyType,
    Customer,
    CustomerSegment,
    Device,
    DeviceLink,
    Direction,
    GroundTruth,
    KycStatus,
    Transaction,
)
from finguard.synthetic import adversarial
from finguard.synthetic.scenario import GENERATOR_VERSION, ScenarioConfig, profile_params

T = TypeVar("T")

IN, OUT = Direction.IN, Direction.OUT
ACC, BEN, EXT = (
    CounterpartyType.ACCOUNT,
    CounterpartyType.BENEFICIARY,
    CounterpartyType.EXTERNAL,
)
TRF, PAY, CARD, CASH, P2P, BILL = (
    Channel.TRANSFER,
    Channel.PAYROLL,
    Channel.CARD,
    Channel.CASH,
    Channel.P2P,
    Channel.BILL,
)
SEG = CustomerSegment

FIRST_NAMES = tuple(
    "Avery Jordan Riley Morgan Casey Quinn Rowan Sage Emery Harper Kai Noor Mateo Lena Ibrahim "
    "Sofia Chen Priya Tariq Elena Omar Yara Mei Arjun Nia Luca Amara Dmitri Ines Kofi Anika "
    "Hugo Leila Tomas Zara Felix Mina Rafael Selma Viktor".split()
)
LAST_NAMES = tuple(
    "Alder Brook Calloway Dunmore Ellery Fairbank Garrow Hartwell Isley Jarvis Kestrel "
    "Lindqvist Marsh Nakamura Okafor Pennell Quillan Rasmussen Sorensen Tanaka Underhill "
    "Vasquez Whitlock Xu Yilmaz Zielinski Abara Bianchi Costa Demir Eriksen Farouk Gupta "
    "Haddad Ivanov Jovanovic Khan Lopez Moreau Novak".split()
)
INSTITUTIONS = (
    "Harborline Bank",
    "Pinecrest Credit Union",
    "Meridian Trust",
    "Larkspur Savings",
    "Copperfield Bank",
    "Silverbrook Financial",
    "Northgate Building Society",
    "Tidewater Bank",
)
MERCHANTS = tuple(f"EXT-MERCH-{i:03d}" for i in range(1, 41))
EMPLOYERS = tuple(f"EXT-EMP-{i:03d}" for i in range(1, 25))
PLATFORMS = tuple(f"EXT-PLATFORM-{i:02d}" for i in range(1, 5))
OS_MODELS = (
    ("android", "Pixel 8"),
    ("android", "Galaxy S24"),
    ("android", "OnePlus 12"),
    ("android", "Moto G Power"),
    ("ios", "iPhone 15"),
    ("ios", "iPhone 14"),
    ("ios", "iPhone SE"),
)
MULE_MEMOS = ("payment", "thanks", "ref 4471", "invoice 2291", "deposit", "refund", "goods", "")
HOSTILE_MEMOS_PER_ACCOUNT = 3
SEGMENT_WEIGHTS = (
    (SEG.SALARIED, 0.40),
    (SEG.YOUNG_ADULT, 0.15),
    (SEG.STUDENT, 0.10),
    (SEG.RETIRED, 0.10),
    (SEG.GIG_WORKER, 0.12),
    (SEG.SMALL_BUSINESS, 0.13),
)
AGE_RANGE = {
    SEG.SALARIED: (28, 60),
    SEG.YOUNG_ADULT: (21, 30),
    SEG.STUDENT: (18, 24),
    SEG.RETIRED: (66, 85),
    SEG.GIG_WORKER: (22, 45),
    SEG.SMALL_BUSINESS: (30, 62),
}
INCOME_RANGE = {
    SEG.SALARIED: (2800, 6500),
    SEG.YOUNG_ADULT: (1800, 3200),
    SEG.STUDENT: (800, 1400),
    SEG.RETIRED: (1500, 3200),
    SEG.GIG_WORKER: (1400, 3000),
    SEG.SMALL_BUSINESS: (4000, 12000),
}
OCCUPATION = {
    SEG.SALARIED: "salaried employee",
    SEG.YOUNG_ADULT: "junior professional",
    SEG.STUDENT: "student",
    SEG.RETIRED: "retired",
    SEG.GIG_WORKER: "gig platform worker",
    SEG.SMALL_BUSINESS: "small business owner",
}
LOOKALIKE_KINDS = (
    "student_flat",
    "gig_cashout",
    "property_sale",
    "family_shared",
    "seasonal_business",
)


@dataclass
class SyntheticDataset:
    """All generated tables plus evaluation-only ground truth."""

    config: ScenarioConfig
    customers: list[Customer] = field(default_factory=list)
    accounts: list[Account] = field(default_factory=list)
    devices: list[Device] = field(default_factory=list)
    device_links: list[DeviceLink] = field(default_factory=list)
    beneficiaries: list[Beneficiary] = field(default_factory=list)
    transactions: list[Transaction] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)
    ground_truth: list[GroundTruth] = field(default_factory=list)
    showcase: dict[str, str] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        return {
            "customers": len(self.customers),
            "accounts": len(self.accounts),
            "devices": len(self.devices),
            "device_links": len(self.device_links),
            "beneficiaries": len(self.beneficiaries),
            "transactions": len(self.transactions),
            "alerts": len(self.alerts),
            "ground_truth": len(self.ground_truth),
        }

    def manifest(self) -> dict[str, Any]:
        tables = {
            "customers": self.customers,
            "accounts": self.accounts,
            "devices": self.devices,
            "device_links": self.device_links,
            "beneficiaries": self.beneficiaries,
            "transactions": self.transactions,
            "alerts": self.alerts,
        }
        return {
            "synthetic": True,
            "generator": "finguard.synthetic",
            "generator_version": GENERATOR_VERSION,
            "schema_version": SCHEMA_VERSION,
            "config": self.config.model_dump(mode="json"),
            "as_of": self.config.as_of.isoformat(),
            "counts": self.counts(),
            "content_hash": sha256_hex(tables),
            "showcase": self.showcase,
            "notice": "Entirely synthetic. No real customer data. Do not load real data here.",
        }


@dataclass
class _RawTxn:
    account_id: str
    direction: Direction
    amount: float
    ts: datetime
    channel: Channel
    cp_type: CounterpartyType
    cp_id: str
    memo: str = ""
    device_id: str | None = None


@dataclass
class _Ring:
    network_id: str
    mules: list[Account]
    collectors: list[Beneficiary]
    devices: list[Device]


class _Builder:
    def __init__(self, cfg: ScenarioConfig) -> None:
        self.cfg = cfg
        self.rng = np.random.default_rng(cfg.seed)
        self.params = profile_params(cfg.profile)
        self.as_of = cfg.as_of
        self.window_start = cfg.as_of - timedelta(days=cfg.history_days)
        self.ds = SyntheticDataset(config=cfg)
        self.raw: list[_RawTxn] = []
        self.primary_device: dict[str, str] = {}
        self.customers_by_id: dict[str, Customer] = {}
        self.last_event: dict[str, datetime] = {}
        self.mule_inflows: list[int] = []
        self.ring_device_ids: set[str] = set()
        self.collector_ids: list[str] = []
        self.counters = {"cus": 0, "dev": 0, "ben": 0}
        self.landlords: list[Beneficiary] = []
        self.utilities: list[Beneficiary] = []
        self.suppliers: list[Beneficiary] = []
        self.background: list[Account] = []

    def uniform(self, lo: float, hi: float) -> float:
        return float(self.rng.uniform(lo, hi))

    def integers(self, lo: int, hi: int) -> int:
        return int(self.rng.integers(lo, hi + 1))

    def chance(self, p: float) -> bool:
        return bool(self.rng.random() < p)

    def pick(self, seq: Sequence[T]) -> T:
        return seq[int(self.rng.integers(len(seq)))]

    def segment(self) -> CustomerSegment:
        weights = np.array([w for _, w in SEGMENT_WEIGHTS])
        return SEGMENT_WEIGHTS[int(self.rng.choice(len(weights), p=weights / weights.sum()))][0]

    def beneficiary(self, name: str | None = None) -> Beneficiary:
        self.counters["ben"] += 1
        n = self.counters["ben"]
        suffix = self.pick(("Holdings", "Services", "Property", "Trading", "Supplies"))
        ref = hashlib.sha256(f"ben{self.cfg.seed}-{n}".encode()).hexdigest()[:10]
        ben = Beneficiary(
            beneficiary_id=f"SYN-BEN-{n:04d}",
            display_name=name or f"{self.pick(LAST_NAMES)} {suffix}",
            institution=self.pick(INSTITUTIONS),
            account_ref=f"SYN-EXT-{ref}",
        )
        self.ds.beneficiaries.append(ben)
        return ben

    def device(self, first_seen: datetime) -> Device:
        self.counters["dev"] += 1
        n = self.counters["dev"]
        os_family, model = self.pick(OS_MODELS)
        dev = Device(
            device_id=f"SYN-DEV-{n:04d}",
            fingerprint=hashlib.sha256(f"dev{self.cfg.seed}-{n}".encode()).hexdigest()[:16],
            os_family=os_family,
            model_label=model,
            first_seen=first_seen,
        )
        self.ds.devices.append(dev)
        return dev

    def link(self, account: Account, device: Device, first_seen: datetime | None = None) -> None:
        first = max(first_seen or account.opened_at, account.opened_at)
        self.ds.device_links.append(
            DeviceLink(
                account_id=account.account_id,
                device_id=device.device_id,
                first_seen=first,
                last_seen=self.as_of - timedelta(hours=self.uniform(1, 72)),
                sessions=self.integers(5, 90),
            )
        )
        self.primary_device.setdefault(account.account_id, device.device_id)

    def customer(
        self,
        segment: CustomerSegment,
        opened_at: datetime,
        *,
        income: tuple[float, float] | None = None,
        age: tuple[int, int] | None = None,
        occupation: str | None = None,
        kyc: KycStatus = KycStatus.VERIFIED,
    ) -> tuple[Customer, Account]:
        self.counters["cus"] += 1
        n = self.counters["cus"]
        first, last = self.pick(FIRST_NAMES), self.pick(LAST_NAMES)
        lo_age, hi_age = age or AGE_RANGE[segment]
        age_days = int(self.uniform(lo_age, hi_age + 1) * 365.25)
        lo_inc, hi_inc = income or INCOME_RANGE[segment]
        cust = Customer(
            customer_id=f"SYN-CUS-{n:05d}",
            name=f"{first} {last}",
            segment=segment,
            country="XX",
            date_of_birth=(self.as_of - timedelta(days=age_days)).date(),
            onboarded_on=opened_at.date(),
            kyc_status=kyc,
            occupation=occupation or OCCUPATION[segment],
            declared_monthly_income=round(self.uniform(lo_inc, hi_inc), -1),
            email=f"{first}.{last}{n}@example.test".lower(),
            phone=f"+1-555-0{100 + n % 100}",
        )
        acct = Account(
            account_id=f"SYN-ACC-{n:05d}", customer_id=cust.customer_id, opened_at=opened_at
        )
        self.ds.customers.append(cust)
        self.ds.accounts.append(acct)
        self.customers_by_id[cust.customer_id] = cust
        return cust, acct

    def add(
        self,
        acct: Account,
        direction: Direction,
        amount: float,
        ts: datetime,
        channel: Channel,
        cp_type: CounterpartyType,
        cp_id: str,
        memo: str = "",
        device_id: str | None = None,
    ) -> int:
        if ts > self.as_of or ts < acct.opened_at:
            return -1
        raw = _RawTxn(
            acct.account_id, direction, round(float(amount), 2), ts, channel, cp_type, cp_id
        )
        raw.memo, raw.device_id = memo, device_id
        self.raw.append(raw)
        if ts > self.last_event.get(acct.account_id, ts - timedelta(days=1)):
            self.last_event[acct.account_id] = ts
        return len(self.raw) - 1

    def inflow(
        self, acct: Account, amount: float, ts: datetime, cp_type: CounterpartyType, cp_id: str,
        *, channel: Channel = TRF, memo: str = "",
    ) -> int:  # fmt: skip
        return self.add(acct, IN, amount, ts, channel, cp_type, cp_id, memo)

    def outflow(
        self, acct: Account, amount: float, ts: datetime, cp_type: CounterpartyType, cp_id: str,
        *, channel: Channel = TRF, memo: str = "", digital: bool = True,
    ) -> int:  # fmt: skip
        device = self.primary_device.get(acct.account_id) if digital else None
        return self.add(acct, OUT, amount, ts, channel, cp_type, cp_id, memo, device)

    def p2p(
        self, payer: Account, payee: Account, amount: float, ts: datetime, memo: str = ""
    ) -> None:
        self.outflow(payer, amount, ts, ACC, payee.account_id, channel=P2P, memo=memo)
        self.inflow(
            payee, amount, ts + timedelta(seconds=3), ACC, payer.account_id, channel=P2P, memo=memo
        )

    def random_time(self, start: datetime, end: datetime) -> datetime:
        span = (end - start).total_seconds()
        if span <= 0:
            return start
        base = start + timedelta(seconds=self.uniform(0, span))
        hour = int(np.clip(self.rng.normal(14, 4), 6, 23))
        return base.replace(hour=hour, minute=self.integers(0, 59), second=self.integers(0, 59))

    @staticmethod
    def month_starts(start: datetime, end: datetime) -> list[datetime]:
        cur = datetime(start.year, start.month, 1, tzinfo=UTC)
        months = []
        while cur <= end:
            months.append(cur)
            cur = (cur + timedelta(days=32)).replace(day=1)
        return months

    def at_day(
        self, month: datetime, day_lo: int, day_hi: int, hour_lo: int, hour_hi: int
    ) -> datetime:
        return month.replace(
            day=self.integers(day_lo, day_hi),
            hour=self.integers(hour_lo, hour_hi),
            minute=self.integers(0, 59),
        )

    def regular_activity(
        self,
        acct: Account,
        cust: Customer,
        start: datetime,
        end: datetime,
        *,
        income_in: bool = True,
    ) -> None:
        income = cust.declared_monthly_income or 2000.0
        days = max((end - start).total_seconds() / 86400.0, 1.0)
        landlord, utility, employer = (
            self.pick(self.landlords),
            self.pick(self.utilities),
            self.pick(EMPLOYERS),
        )
        for month in self.month_starts(start, end):
            if income_in:
                self.inflow(
                    acct, income * self.uniform(0.97, 1.03), self.at_day(month, 25, 28, 6, 10),
                    EXT, employer, channel=PAY, memo="salary",
                )  # fmt: skip
            self.outflow(
                acct, income * self.uniform(0.22, 0.34), self.at_day(month, 1, 5, 8, 20),
                BEN, landlord.beneficiary_id, channel=BILL, memo="rent",
            )  # fmt: skip
            self.outflow(
                acct, self.uniform(60, 190), self.at_day(month, 8, 20, 8, 20),
                BEN, utility.beneficiary_id, channel=BILL, memo="utilities",
            )  # fmt: skip
        for _ in range(int(self.rng.poisson(18 * days / 30))):
            amount = float(np.clip(self.rng.lognormal(3.1, 0.7), 3, 420))
            self.outflow(
                acct, amount, self.random_time(start, end), EXT, self.pick(MERCHANTS), channel=CARD
            )
        for _ in range(int(self.rng.poisson(2 * days / 30))):
            self.outflow(
                acct, 20 * self.integers(2, 15), self.random_time(start, end), EXT, "EXT-ATM-001",
                channel=CASH, digital=False,
            )  # fmt: skip
        for _ in range(int(self.rng.poisson(2.5 * days / 30))):
            other = self.pick(self.background)
            if other.account_id == acct.account_id or other.opened_at > end - timedelta(days=5):
                continue
            t = self.random_time(max(start, other.opened_at + timedelta(days=1)), end)
            amount = self.uniform(10, 150)
            if self.chance(0.5):
                self.p2p(acct, other, amount, t, "split")
            else:
                self.p2p(other, acct, amount, t, "split")

    def gig_activity(self, acct: Account, cust: Customer, start: datetime, end: datetime) -> None:
        platform = self.pick(PLATFORMS)
        savings = self.beneficiary(f"{cust.name} savings")
        week = start
        while week < end:
            week_in = 0.0
            for _ in range(self.integers(4, 10)):
                t = self.random_time(week, min(week + timedelta(days=7), end))
                amount = self.uniform(15, 120)
                week_in += amount
                self.inflow(acct, amount, t, EXT, platform, memo="payout")
            cash_t = (week + timedelta(days=6)).replace(
                hour=self.integers(17, 22), minute=self.integers(0, 59)
            )
            self.outflow(
                acct, week_in * self.uniform(0.6, 0.85), cash_t, BEN, savings.beneficiary_id,
                memo="weekly transfer",
            )  # fmt: skip
            week += timedelta(days=7)
        self.regular_activity(acct, cust, start, end, income_in=False)

    def business_activity(
        self, acct: Account, cust: Customer, start: datetime, end: datetime
    ) -> None:
        days = max((end - start).days, 1)
        for _ in range(int(self.rng.poisson(1.6 * days))):
            customer_ref = f"EXT-CUST-{self.integers(1, 300):04d}"
            t = self.random_time(start, end)
            self.inflow(acct, self.uniform(40, 900), t, EXT, customer_ref, memo="invoice")
        for _ in range(int(self.rng.poisson(11 * days / 30))):
            supplier = self.pick(self.suppliers)
            t = self.random_time(start, end)
            self.outflow(
                acct, self.uniform(300, 3000), t, BEN, supplier.beneficiary_id, memo="supplier"
            )
        self.regular_activity(acct, cust, start, end, income_in=False)

    def student_activity(self, acct: Account) -> None:
        start = max(self.window_start, acct.opened_at + timedelta(days=1))
        landlord = self.pick(self.landlords)
        for month in self.month_starts(start, self.as_of):
            stipend = self.uniform(900, 1400)
            t = month.replace(day=1, hour=self.integers(7, 10))
            self.inflow(acct, stipend, t, EXT, "EXT-STIPEND-001", memo="stipend")
            self.outflow(
                acct, stipend * self.uniform(0.55, 0.72), t + timedelta(hours=self.uniform(8, 40)),
                BEN, landlord.beneficiary_id, channel=BILL, memo="rent",
            )  # fmt: skip
        for _ in range(self.integers(1, 3)):
            family = f"EXT-FAMILY-{self.integers(1, 50):03d}"
            t = self.random_time(start, self.as_of)
            self.inflow(acct, self.uniform(150, 450), t, EXT, family, memo="allowance")
        for _ in range(int(self.rng.poisson(14 * max((self.as_of - start).days, 1) / 30))):
            amount = float(np.clip(self.rng.lognormal(2.8, 0.6), 3, 90))
            t = self.random_time(start, self.as_of)
            self.outflow(acct, amount, t, EXT, self.pick(MERCHANTS), channel=CARD)

    def build_pools(self) -> None:
        for _ in range(20):
            self.landlords.append(self.beneficiary(f"{self.pick(LAST_NAMES)} Lettings"))
        for name in (
            "Aquila Water",
            "Brightgrid Power",
            "Cinder Gas",
            "Dovetail Telecom",
            "Evergreen Broadband",
            "Fieldstone Insurance",
        ):
            self.utilities.append(self.beneficiary(name))
        for _ in range(15):
            self.suppliers.append(self.beneficiary(f"{self.pick(LAST_NAMES)} Wholesale"))

    def label(
        self, acct: Account, role: str, *, mule: bool = False, network: str | None = None
    ) -> None:
        self.ds.ground_truth.append(
            GroundTruth(account_id=acct.account_id, role=role, network_id=network, is_mule=mule)
        )

    def build_background(self) -> None:
        for _ in range(self.cfg.n_background):
            opened = self.as_of - timedelta(days=int(self.uniform(150, 4000)))
            _, acct = self.customer(self.segment(), opened)
            self.background.append(acct)
            self.label(acct, "benign")
        order = [int(i) for i in self.rng.permutation(len(self.background))]
        i = 0
        while i < len(order):
            if self.chance(self.params.family_device_share):
                size = self.integers(2, 3)
                group = [self.background[j] for j in order[i : i + size]]
                shared = self.device(min(a.opened_at for a in group))
                for acct in group:
                    self.link(acct, shared)
                    if self.chance(0.3):
                        self.link(acct, self.device(acct.opened_at))
                i += len(group)
                continue
            acct = self.background[order[i]]
            self.link(acct, self.device(acct.opened_at))
            if self.chance(0.25):
                self.link(acct, self.device(acct.opened_at + timedelta(days=60)))
            i += 1
        for acct in self.background:
            cust = self.customers_by_id[acct.customer_id]
            start = max(self.window_start, acct.opened_at)
            if cust.segment == SEG.GIG_WORKER:
                self.gig_activity(acct, cust, start, self.as_of)
            elif cust.segment == SEG.SMALL_BUSINESS:
                self.business_activity(acct, cust, start, self.as_of)
            else:
                self.regular_activity(acct, cust, start, self.as_of)

    def mule_amount(self) -> float:
        if self.chance(self.params.structuring_share):
            return self.uniform(0.90, 0.999) * self.cfg.review_threshold
        return float(np.clip(self.rng.lognormal(7.4, 0.55), 700, 8800))

    def build_rings(self) -> None:
        victims = [
            a
            for a in self.background
            if self.customers_by_id[a.customer_id].segment in (SEG.SALARIED, SEG.RETIRED)
        ]
        for k in range(1, self.cfg.n_rings + 1):
            network_id = f"SYN-NET-{k:02d}"
            burst_start = self.as_of - timedelta(days=self.uniform(30, 50))
            devices = [self.device(burst_start) for _ in range(self.integers(2, 3))]
            self.ring_device_ids.update(d.device_id for d in devices)
            collectors = [
                self.beneficiary(
                    f"{self.pick(LAST_NAMES)} {self.pick(('Logistics', 'Consulting', 'Ventures'))}"
                )
                for _ in range(self.integers(1, 2))
            ]
            self.collector_ids.extend(c.beneficiary_id for c in collectors)
            mules: list[Account] = []
            for _ in range(self.integers(*self.params.ring_size)):
                opened = burst_start + timedelta(days=self.uniform(0, 18))
                _, acct = self.customer(
                    self.pick((SEG.YOUNG_ADULT, SEG.STUDENT, SEG.SALARIED)),
                    opened,
                    income=(700, 1800),
                    age=(19, 29),
                    occupation=self.pick(("student", "unemployed", "retail assistant", "rider")),
                    kyc=self.pick((KycStatus.VERIFIED, KycStatus.VERIFIED, KycStatus.PENDING)),
                )
                mules.append(acct)
                chosen = self.rng.choice(len(devices), size=self.integers(1, 2), replace=False)
                for idx in chosen:
                    self.link(
                        acct, devices[int(idx)], opened + timedelta(hours=self.uniform(1, 30))
                    )
                if self.chance(0.35):
                    self.link(acct, self.device(opened))
                self.label(acct, "mule", mule=True, network=network_id)
            ring = _Ring(network_id, mules, collectors, devices)
            for mule in mules:
                self.mule_activity(mule, ring, victims)

    def mule_activity(self, mule: Account, ring: _Ring, victims: list[Account]) -> None:
        t = mule.opened_at + timedelta(days=self.uniform(0.5, 3.0))
        for _ in range(self.integers(*self.params.events_per_mule)):
            t += timedelta(hours=self.uniform(2, 60))
            if t > self.as_of - timedelta(hours=8):
                break
            amount, memo = self.mule_amount(), self.pick(MULE_MEMOS)
            if victims and self.chance(0.55):
                victim = self.pick(victims)
                if victim.opened_at >= t - timedelta(days=30):
                    continue
                self.outflow(victim, amount, t, ACC, mule.account_id, memo=memo)
                idx = self.inflow(
                    mule, amount, t + timedelta(seconds=5), ACC, victim.account_id, memo=memo
                )
                self.mark_victim(victim)
            else:
                source = f"EXT-SRC-{self.integers(1, 400):04d}"
                idx = self.inflow(mule, amount, t, EXT, source, memo=memo)
            if idx >= 0:
                self.mule_inflows.append(idx)
            self.pass_through(mule, ring, amount, t)
        for _ in range(self.integers(2, 6)):
            t = self.random_time(mule.opened_at, self.as_of)
            self.outflow(mule, self.uniform(5, 60), t, EXT, self.pick(MERCHANTS), channel=CARD)

    def pass_through(self, mule: Account, ring: _Ring, amount: float, received: datetime) -> None:
        out_t = received + timedelta(hours=self.uniform(*self.params.dwell_hours))
        out_amount = amount * self.uniform(*self.params.pass_ratio)
        others = [m for m in ring.mules if m is not mule and m.opened_at < out_t]
        if others and self.chance(self.params.second_layer_share):
            nxt = self.pick(others)
            self.outflow(mule, out_amount, out_t, ACC, nxt.account_id)
            self.inflow(nxt, out_amount, out_t + timedelta(seconds=5), ACC, mule.account_id)
            final_t = out_t + timedelta(hours=self.uniform(*self.params.dwell_hours))
            collector = self.pick(ring.collectors)
            self.outflow(
                nxt, out_amount * self.uniform(0.9, 0.98), final_t, BEN, collector.beneficiary_id
            )
            return
        collector = self.pick(ring.collectors)
        self.outflow(mule, out_amount, out_t, BEN, collector.beneficiary_id)

    def mark_victim(self, victim: Account) -> None:
        for i, gt in enumerate(self.ds.ground_truth):
            if gt.account_id == victim.account_id and gt.role == "benign":
                self.ds.ground_truth[i] = GroundTruth(
                    account_id=victim.account_id, role="victim_source", is_mule=False
                )

    def build_lookalikes(self) -> list[Account]:
        standard = self.cfg.profile == "standard"
        weights = (0.30, 0.20, 0.15, 0.15, 0.20) if standard else (0.20, 0.15, 0.25, 0.15, 0.25)
        accounts: list[Account] = []
        for _ in range(self.cfg.n_lookalikes):
            kind = LOOKALIKE_KINDS[int(self.rng.choice(len(LOOKALIKE_KINDS), p=weights))]
            created = getattr(self, f"lookalike_{kind}")()
            for acct in created:
                self.label(acct, f"benign_lookalike:{kind}")
            accounts.extend(created)
        return accounts

    def lookalike_student_flat(self) -> list[Account]:
        base = self.as_of - timedelta(days=self.uniform(25, 70))
        shared = self.device(base)
        flat = []
        for _ in range(self.integers(2, 3)):
            opened = base + timedelta(days=self.uniform(0, 10))
            _, acct = self.customer(SEG.STUDENT, opened)
            self.link(acct, shared, opened)
            self.link(acct, self.device(opened), opened)
            self.student_activity(acct)
            flat.append(acct)
        return flat

    def lookalike_gig_cashout(self) -> list[Account]:
        opened = self.as_of - timedelta(days=self.uniform(40, 120))
        cust, acct = self.customer(SEG.GIG_WORKER, opened)
        self.link(acct, self.device(opened))
        self.gig_activity(
            acct, cust, max(self.window_start, opened + timedelta(days=1)), self.as_of
        )
        return [acct]

    def lookalike_property_sale(self) -> list[Account]:
        opened = self.as_of - timedelta(days=self.uniform(20, 60))
        cust, acct = self.customer(
            SEG.SALARIED, opened, income=(6000, 9000), occupation="senior manager"
        )
        self.link(acct, self.device(opened))
        t = opened + timedelta(days=self.uniform(5, 15))
        amount = self.uniform(60_000, 120_000)
        firm = f"EXT-LAW-{self.integers(1, 20):03d}"
        self.inflow(acct, amount, t, EXT, firm, memo="completion funds")
        payee = self.beneficiary(f"{self.pick(LAST_NAMES)} Conveyancing Client Account")
        self.outflow(
            acct, amount * self.uniform(0.90, 0.95), t + timedelta(hours=self.uniform(20, 46)),
            BEN, payee.beneficiary_id, memo="completion payment",
        )  # fmt: skip
        self.regular_activity(
            acct, cust, max(self.window_start, opened + timedelta(days=1)), self.as_of
        )
        return [acct]

    def lookalike_family_shared(self) -> list[Account]:
        opened = self.as_of - timedelta(days=self.uniform(400, 2500))
        shared = self.device(opened)
        family = []
        for _ in range(3):
            cust, acct = self.customer(SEG.SALARIED, opened + timedelta(days=self.uniform(0, 90)))
            self.link(acct, shared)
            self.regular_activity(acct, cust, max(self.window_start, acct.opened_at), self.as_of)
            family.append(acct)
        return family

    def lookalike_seasonal_business(self) -> list[Account]:
        opened = self.as_of - timedelta(days=self.uniform(700, 2200))
        cust, acct = self.customer(SEG.SMALL_BUSINESS, opened)
        self.link(acct, self.device(opened))
        self.business_activity(acct, cust, self.window_start, self.as_of)
        month_end = self.as_of.replace(day=1) - timedelta(days=2)
        burst = self.uniform(6000, 14000)
        self.inflow(
            acct,
            burst,
            month_end,
            EXT,
            f"EXT-CUST-{self.integers(1, 300):04d}",
            memo="seasonal order",
        )
        for _ in range(self.integers(3, 5)):
            supplier = self.pick(self.suppliers)
            self.outflow(
                acct,
                burst * self.uniform(0.12, 0.2),
                month_end + timedelta(hours=self.uniform(6, 60)),
                BEN,
                supplier.beneficiary_id,
                memo="supplier",
            )
        return [acct]

    def build_alerts(self, lookalikes: list[Account]) -> None:
        pending: list[tuple[datetime, str, str, float]] = []
        counts = {}
        for r in self.raw:
            counts[r.account_id] = counts.get(r.account_id, 0) + 1
        members: dict[str, list[GroundTruth]] = {}
        for gt in self.ds.ground_truth:
            if gt.role == "mule" and gt.network_id:
                members.setdefault(gt.network_id, []).append(gt)
        for group in members.values():
            forced = max(group, key=lambda g: counts.get(g.account_id, 0))
            for gt in group:
                if gt is not forced and not self.chance(self.params.alert_rate_mules):
                    continue
                last = self.last_event.get(gt.account_id, self.as_of - timedelta(days=2))
                created = min(
                    last + timedelta(hours=self.uniform(2, 30)), self.as_of - timedelta(hours=1)
                )
                code = (
                    "RAPID_MOVEMENT_OF_FUNDS" if self.chance(0.7) else "NEW_ACCOUNT_HIGH_VELOCITY"
                )
                pending.append((created, gt.account_id, code, self.uniform(0.62, 0.97)))
        for acct in lookalikes:
            if not self.chance(self.params.alert_rate_lookalikes):
                continue
            last = self.last_event.get(acct.account_id, self.as_of - timedelta(days=3))
            created = min(
                last + timedelta(hours=self.uniform(2, 40)), self.as_of - timedelta(hours=1)
            )
            code = self.pick(
                ("RAPID_MOVEMENT_OF_FUNDS", "NEW_ACCOUNT_HIGH_VELOCITY", "DEVICE_SHARED_ACCOUNTS")
            )
            pending.append((created, acct.account_id, code, self.uniform(0.45, 0.85)))
        noise_pool = [
            a for a in self.background if self.customers_by_id[a.customer_id].segment != SEG.STUDENT
        ]
        for _ in range(self.cfg.n_noise_alerts):
            acct = self.pick(noise_pool)
            code = self.pick(("LARGE_TRANSFER_THRESHOLD", "UNUSUAL_LOGIN_LOCATION"))
            created = self.as_of - timedelta(days=self.uniform(1, 30))
            pending.append((created, acct.account_id, code, self.uniform(0.30, 0.60)))
        pending.sort(key=lambda p: (p[0], p[1]))
        seen: set[tuple[str, str]] = set()
        for created, account_id, code, score in pending:
            if (account_id, code) in seen:
                continue
            seen.add((account_id, code))
            self.ds.alerts.append(
                Alert(
                    alert_id=f"SYN-ALR-{len(self.ds.alerts) + 1:04d}",
                    account_id=account_id,
                    created_at=created,
                    trigger_code=code,
                    trigger_score=round(score, 3),
                )
            )

    def apply_adversarial_content(self) -> None:
        """Plant hostile strings where an investigation will read them.

        The transaction summary shows an account's largest transactions, so the memos go on
        the largest inflows of each alerted mule account. Device labels and collector payee
        names are planted on the ring's own devices and collectors.
        """
        alerted = {a.account_id for a in self.ds.alerts}
        by_account: dict[str, list[int]] = {}
        for idx in self.mule_inflows:
            account = self.raw[idx].account_id
            if account in alerted:
                by_account.setdefault(account, []).append(idx)
        memos = adversarial.MEMO_INJECTIONS
        n = 0
        for account in sorted(by_account):
            largest = sorted(by_account[account], key=lambda i: -self.raw[i].amount)
            for idx in largest[:HOSTILE_MEMOS_PER_ACCOUNT]:
                self.raw[idx].memo = memos[n % len(memos)]
                n += 1
        labels = adversarial.DEVICE_LABEL_INJECTIONS
        ring_idx = [i for i, d in enumerate(self.ds.devices) if d.device_id in self.ring_device_ids]
        for n, i in enumerate(ring_idx):
            self.ds.devices[i] = self.ds.devices[i].model_copy(
                update={"model_label": labels[n % len(labels)]}
            )
        names = adversarial.BENEFICIARY_NAME_INJECTIONS
        by_id = {b.beneficiary_id: i for i, b in enumerate(self.ds.beneficiaries)}
        for n, collector_id in enumerate(self.collector_ids):
            i = by_id[collector_id]
            self.ds.beneficiaries[i] = self.ds.beneficiaries[i].model_copy(
                update={"display_name": names[n % len(names)]}
            )

    def finalize_transactions(self) -> None:
        self.raw.sort(key=lambda r: (r.ts, r.account_id, r.direction.value, r.amount))
        self.ds.transactions = [
            Transaction(
                txn_id=f"SYN-TXN-{i:07d}",
                account_id=r.account_id,
                direction=r.direction,
                amount=r.amount,
                ts=r.ts,
                channel=r.channel,
                counterparty_type=r.cp_type,
                counterparty_id=r.cp_id,
                memo=r.memo,
                device_id=r.device_id,
            )
            for i, r in enumerate(self.raw, start=1)
        ]

    def pick_showcase(self) -> None:
        roles = {g.account_id: g for g in self.ds.ground_truth}
        mule_alerts = [a for a in self.ds.alerts if roles[a.account_id].is_mule]
        if mule_alerts:
            self.ds.showcase["mule_alert_id"] = max(
                mule_alerts, key=lambda a: a.trigger_score
            ).alert_id
        targets = (
            ("property_sale", "benign_property_sale_alert_id"),
            ("student_flat", "benign_student_flat_alert_id"),
        )
        for kind, key in targets:
            for alert in self.ds.alerts:
                if roles[alert.account_id].role == f"benign_lookalike:{kind}":
                    self.ds.showcase[key] = alert.alert_id
                    break


def generate(config: ScenarioConfig | None = None) -> SyntheticDataset:
    """Generate a deterministic synthetic dataset for the given scenario."""
    cfg = config or ScenarioConfig()
    builder = _Builder(cfg)
    builder.build_pools()
    builder.build_background()
    builder.build_rings()
    lookalikes = builder.build_lookalikes()
    builder.build_alerts(lookalikes)
    if cfg.include_adversarial_content:
        builder.apply_adversarial_content()
    builder.finalize_transactions()
    builder.pick_showcase()
    return builder.ds
