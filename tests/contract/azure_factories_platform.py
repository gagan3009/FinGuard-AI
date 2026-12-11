"""Contract-test registration for the Azure platform adapters (Cosmos DB case store, Log Analytics).

Each factory builds the real adapter over an in-memory fake of the Azure service it talks to
(see finguard.adapters.azure.testing_platform), so the shared contract tests check these
adapters against the same behaviour as the local reference adapters. These adapters are written
and tested against fakes; they have not been validated against live Azure services.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from finguard.adapters.azure.audit import LogsAnalyticsAuditSink
from finguard.adapters.azure.casestore import CosmosCaseRepository
from finguard.adapters.azure.testing_platform import (
    RULE_ID,
    STREAM,
    WORKSPACE_ID,
    FakeCosmosContainer,
    FakeLogsIngestionClient,
    FakeLogsQueryClient,
)


def _case_repository(tmp_path: Path) -> CosmosCaseRepository:
    return CosmosCaseRepository(FakeCosmosContainer())


def _audit(tmp_path: Path) -> LogsAnalyticsAuditSink:
    ingestion = FakeLogsIngestionClient()
    return LogsAnalyticsAuditSink(
        ingestion,
        FakeLogsQueryClient(ingestion),
        workspace_id=WORKSPACE_ID,
        rule_id=RULE_ID,
        stream_name=STREAM,
    )


FACTORIES: dict[str, dict[str, Callable[..., Any]]] = {
    "case_repository": {"azure-cosmos": _case_repository},
    "audit": {"azure-log-analytics": _audit},
}
