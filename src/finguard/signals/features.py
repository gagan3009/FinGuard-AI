"""Account-level behavioural features shared by the rules and the ML model.

Features are computed only through the SourceConnector port, so the same code runs against
the local lakehouse and against an Azure-backed source.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from finguard.domain.models import Channel, Direction, Transaction
from finguard.ports import SourceConnector

DEFAULT_REVIEW_THRESHOLD = 10_000.0
NEAR_THRESHOLD_FLOOR = 0.90


@dataclass(frozen=True)
class AccountFeatures:
    account_id: str
    as_of: datetime
    account_age_days: float
    declared_monthly_income: float
    inflow_total: float
    outflow_total: float
    inflow_total_30d: float
    inflow_count: int
    outflow_count: int
    unique_senders: int
    unique_receivers: int
    top_receiver_id: str | None
    top_receiver_share: float
    pass_through_24h: float
    pass_through_72h: float
    median_dwell_hours: float
    near_threshold_count: int
    first_inflow_delay_days: float
    device_count: int
    shared_device_accounts: int
    shared_device_new_accounts: int
    receiver_other_payers: int
    receiver_new_payer_share: float
    income_ratio_30d: float
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD
    matched_txn_ids: list[str] = field(default_factory=list)
    near_threshold_txn_ids: list[str] = field(default_factory=list)


def fifo_pass_through(
    txns: list[Transaction], window: timedelta
) -> tuple[float, list[tuple[float, float]], list[str]]:
    """Match outflows to earlier inflows (first in, first out) within a time window.

    Returns the share of inflow value that left within the window, (dwell hours, amount)
    samples and the transaction IDs that took part in a match.
    """
    inflows: deque[list] = deque()
    total_in, matched, dwell, ids = 0.0, 0.0, [], []
    for txn in txns:
        if txn.direction == Direction.IN:
            inflows.append([txn.ts, txn.amount, txn.txn_id])
            total_in += txn.amount
            continue
        while inflows and inflows[0][0] < txn.ts - window:
            inflows.popleft()
        remaining = txn.amount
        while remaining > 1e-9 and inflows:
            head = inflows[0]
            take = min(remaining, head[1])
            matched += take
            remaining -= take
            head[1] -= take
            dwell.append(((txn.ts - head[0]).total_seconds() / 3600.0, take))
            ids.extend((head[2], txn.txn_id))
            if head[1] <= 1e-9:
                inflows.popleft()
    return (matched / total_in if total_in > 0 else 0.0), dwell, ids


def weighted_median(samples: list[tuple[float, float]]) -> float:
    if not samples:
        return 0.0
    ordered = sorted(samples)
    half = sum(w for _, w in ordered) / 2.0
    running = 0.0
    for value, weight in ordered:
        running += weight
        if running >= half:
            return value
    return ordered[-1][0]


def _unique_in_order(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [i for i in items if not (i in seen or seen.add(i))]


def compute_features(
    source: SourceConnector,
    account_id: str,
    as_of: datetime,
    *,
    review_threshold: float = DEFAULT_REVIEW_THRESHOLD,
) -> AccountFeatures:
    acct = source.get_account(account_id)
    cust = source.get_customer(acct.customer_id)
    txns = sorted(source.get_transactions(account_id, end=as_of), key=lambda t: (t.ts, t.txn_id))
    inflows = [t for t in txns if t.direction == Direction.IN]
    outflows = [t for t in txns if t.direction == Direction.OUT]
    inflow_total = sum(t.amount for t in inflows)
    outflow_total = sum(t.amount for t in outflows)
    since_30d = as_of - timedelta(days=30)
    inflow_30d = sum(t.amount for t in inflows if t.ts >= since_30d)
    income = max(cust.declared_monthly_income or 0.0, 500.0)

    ratio24, _, ids24 = fifo_pass_through(txns, timedelta(hours=24))
    ratio72, dwell72, _ = fifo_pass_through(txns, timedelta(hours=72))

    payee_flows: dict[str, float] = {}
    for t in outflows:
        if t.channel not in (Channel.CARD, Channel.CASH):
            payee_flows[t.counterparty_id] = payee_flows.get(t.counterparty_id, 0.0) + t.amount
    top_id = max(payee_flows, key=lambda k: payee_flows[k]) if payee_flows else None
    top_share = payee_flows[top_id] / outflow_total if top_id and outflow_total > 0 else 0.0

    other_payers: list[str] = []
    new_payer_share = 0.0
    if top_id:
        other_payers = [p for p in source.get_counterparty_payers(top_id) if p != account_id]
        if other_payers:
            cutoff = as_of - timedelta(days=90)
            recent = sum(1 for p in other_payers if source.get_account(p).opened_at >= cutoff)
            new_payer_share = recent / len(other_payers)

    near = [
        t
        for t in txns
        if NEAR_THRESHOLD_FLOOR * review_threshold <= t.amount < review_threshold
        and t.channel not in (Channel.CARD, Channel.CASH)
    ]
    shared_accounts: set[str] = set()
    shared_new: set[str] = set()
    links = source.get_device_links(account_id)
    for link in links:
        for other in source.get_accounts_for_device(link.device_id):
            if other.account_id == account_id:
                continue
            shared_accounts.add(other.account_id)
            other_opened = source.get_account(other.account_id).opened_at
            if abs((other_opened - acct.opened_at).days) <= 30:
                shared_new.add(other.account_id)

    first_in = inflows[0].ts if inflows else None
    delay = (first_in - acct.opened_at).total_seconds() / 86400.0 if first_in else 999.0
    return AccountFeatures(
        account_id=account_id,
        as_of=as_of,
        account_age_days=(as_of - acct.opened_at).total_seconds() / 86400.0,
        declared_monthly_income=cust.declared_monthly_income or 0.0,
        inflow_total=round(inflow_total, 2),
        outflow_total=round(outflow_total, 2),
        inflow_total_30d=round(inflow_30d, 2),
        inflow_count=len(inflows),
        outflow_count=len(outflows),
        unique_senders=len({t.counterparty_id for t in inflows}),
        unique_receivers=len(payee_flows),
        top_receiver_id=top_id,
        top_receiver_share=round(top_share, 4),
        pass_through_24h=round(ratio24, 4),
        pass_through_72h=round(ratio72, 4),
        median_dwell_hours=round(weighted_median(dwell72), 2),
        near_threshold_count=len(near),
        first_inflow_delay_days=round(delay, 2),
        device_count=len(links),
        shared_device_accounts=len(shared_accounts),
        shared_device_new_accounts=len(shared_new),
        receiver_other_payers=len(other_payers),
        receiver_new_payer_share=round(new_payer_share, 4),
        income_ratio_30d=round(inflow_30d / income, 3),
        review_threshold=review_threshold,
        matched_txn_ids=_unique_in_order(ids24)[:12],
        near_threshold_txn_ids=[t.txn_id for t in near][:12],
    )
