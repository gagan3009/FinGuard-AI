"""Delta Lake storage for synthetic datasets.

Tables are written as Delta (Parquet files plus transaction log) so the same layout loads into
a Microsoft Fabric lakehouse. Ground-truth labels live under eval/, outside the tables/ folder
that the runtime source connector reads.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar

import pyarrow as pa
from deltalake import DeltaTable, write_deltalake
from pydantic import BaseModel

from finguard.domain.models import (
    Account,
    Alert,
    Beneficiary,
    Customer,
    Device,
    DeviceLink,
    GroundTruth,
    Transaction,
)
from finguard.synthetic.generator import SyntheticDataset

M = TypeVar("M", bound=BaseModel)

TS = pa.timestamp("us", tz="UTC")
STR, F64, I64, BOOL, DATE = pa.string(), pa.float64(), pa.int64(), pa.bool_(), pa.date32()

SCHEMAS: dict[str, pa.Schema] = {
    "customers": pa.schema(
        [
            ("customer_id", STR),
            ("name", STR),
            ("segment", STR),
            ("country", STR),
            ("date_of_birth", DATE),
            ("onboarded_on", DATE),
            ("kyc_status", STR),
            ("occupation", STR),
            ("declared_monthly_income", F64),
            ("email", STR),
            ("phone", STR),
        ]
    ),
    "accounts": pa.schema(
        [
            ("account_id", STR),
            ("customer_id", STR),
            ("opened_at", TS),
            ("status", STR),
            ("product", STR),
            ("currency", STR),
        ]
    ),
    "devices": pa.schema(
        [
            ("device_id", STR),
            ("fingerprint", STR),
            ("os_family", STR),
            ("model_label", STR),
            ("first_seen", TS),
        ]
    ),
    "device_links": pa.schema(
        [
            ("account_id", STR),
            ("device_id", STR),
            ("first_seen", TS),
            ("last_seen", TS),
            ("sessions", I64),
        ]
    ),
    "beneficiaries": pa.schema(
        [
            ("beneficiary_id", STR),
            ("display_name", STR),
            ("institution", STR),
            ("account_ref", STR),
        ]
    ),
    "transactions": pa.schema(
        [
            ("txn_id", STR),
            ("account_id", STR),
            ("direction", STR),
            ("amount", F64),
            ("currency", STR),
            ("ts", TS),
            ("channel", STR),
            ("counterparty_type", STR),
            ("counterparty_id", STR),
            ("memo", STR),
            ("device_id", STR),
        ]
    ),
    "alerts": pa.schema(
        [
            ("alert_id", STR),
            ("account_id", STR),
            ("created_at", TS),
            ("trigger_code", STR),
            ("trigger_score", F64),
            ("status", STR),
            ("typology_hint", STR),
            ("source_system", STR),
        ]
    ),
}
GROUND_TRUTH_SCHEMA = pa.schema(
    [("account_id", STR), ("role", STR), ("network_id", STR), ("is_mule", BOOL)]
)
MODELS: dict[str, type[BaseModel]] = {
    "customers": Customer,
    "accounts": Account,
    "devices": Device,
    "device_links": DeviceLink,
    "beneficiaries": Beneficiary,
    "transactions": Transaction,
    "alerts": Alert,
}
MANIFEST_NAME = "manifest.json"


def _row(model: BaseModel) -> dict[str, Any]:
    return {k: (v.value if isinstance(v, Enum) else v) for k, v in model.model_dump().items()}


def _write(path: Path, rows: list[BaseModel], schema: pa.Schema) -> None:
    table = pa.Table.from_pylist([_row(r) for r in rows], schema=schema)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_deltalake(str(path), table, mode="overwrite", schema_mode="overwrite")


def write_dataset(dataset: SyntheticDataset, root: Path) -> dict[str, Any]:
    """Write all tables, ground truth and manifest under root. Returns the manifest."""
    root.mkdir(parents=True, exist_ok=True)
    rows = {
        "customers": dataset.customers,
        "accounts": dataset.accounts,
        "devices": dataset.devices,
        "device_links": dataset.device_links,
        "beneficiaries": dataset.beneficiaries,
        "transactions": dataset.transactions,
        "alerts": dataset.alerts,
    }
    for name, items in rows.items():
        _write(root / "tables" / name, items, SCHEMAS[name])
    _write(root / "eval" / "ground_truth", dataset.ground_truth, GROUND_TRUTH_SCHEMA)
    manifest = dataset.manifest()
    manifest["written_at"] = datetime.now(UTC).isoformat()
    (root / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8"
    )
    return manifest


def read_manifest(root: Path) -> dict[str, Any]:
    return json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))


def read_table(root: Path, name: str, model: type[M] | None = None) -> list[M]:
    """Read a table into validated domain models."""
    cls = model or MODELS[name]
    path = root / "tables" / name
    rows = DeltaTable(str(path)).to_pyarrow_table().to_pylist()
    return [cls.model_validate(row) for row in rows]


def read_ground_truth(root: Path) -> list[GroundTruth]:
    """Evaluation-only access to labels. Never call this from runtime code paths."""
    path = root / "eval" / "ground_truth"
    rows = DeltaTable(str(path)).to_pyarrow_table().to_pylist()
    return [GroundTruth.model_validate(row) for row in rows]
