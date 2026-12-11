"""SourceConnector over a Microsoft Fabric lakehouse in OneLake.

Written and tested against fakes; not validated against live Azure services.

FabricLakehouseSource loads the same Delta tables as the local lakehouse source through an
injected OneLakeClient. The default DeltaOneLakeClient reads tables with deltalake over an
abfss:// OneLake URI and the dataset manifest (Files/finguard/manifest.json) with the Azure
Data Lake client. The OneLake paths and the delta-rs storage options follow the public
documentation and have not been exercised against a real workspace.

The synthetic-first guard runs on the manifest before any table is read. A manifest that is
missing, unreadable, malformed or not declared synthetic fails closed; nothing defaults to
synthetic.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from pydantic import ValidationError

from finguard.adapters.azure._sdk import credential, require, setting
from finguard.adapters.local.source import LakehouseSource
from finguard.config.profile import ClientProfile
from finguard.controls import guard
from finguard.errors import ConfigurationError, FinGuardError
from finguard.synthetic.lakehouse import MODELS

ONELAKE_HOST = "onelake.dfs.fabric.microsoft.com"
ONELAKE_ACCOUNT_URL = f"https://{ONELAKE_HOST}"
STORAGE_SCOPE = "https://storage.azure.com/.default"
MANIFEST_PATH = "Files/finguard/manifest.json"
# \Z, not $: in Python "$" also matches before a trailing newline, which would let one through.
_FABRIC_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")


@runtime_checkable
class OneLakeClient(Protocol):
    """Reads the lakehouse tables as domain models and the dataset manifest."""

    def read_table(self, name: str) -> Sequence[Any]: ...

    def read_manifest(self) -> dict[str, Any]: ...


def _fabric_id(value: str, name: str) -> str:
    if not _FABRIC_ID.match(value):
        raise ConfigurationError(f"The Azure setting azure.{name} is not a valid Fabric identifier")
    return value


class DeltaOneLakeClient:
    """Default OneLakeClient: deltalake for tables, azure-storage-file-datalake for the manifest."""

    def __init__(
        self,
        workspace_id: str,
        lakehouse_id: str,
        token_credential: Any,
        *,
        delta_table: Any | None = None,
        service_client: Any | None = None,
    ) -> None:
        self._workspace_id = _fabric_id(workspace_id, "fabric_workspace_id")
        self._lakehouse_id = _fabric_id(lakehouse_id, "fabric_lakehouse_id")
        self._credential = token_credential
        self._delta_table = delta_table or require("deltalake").DeltaTable
        self._service = service_client or require(
            "azure.storage.filedatalake"
        ).DataLakeServiceClient(ONELAKE_ACCOUNT_URL, credential=token_credential)

    def table_uri(self, name: str) -> str:
        return f"abfss://{self._workspace_id}@{ONELAKE_HOST}/{self._lakehouse_id}/Tables/{name}"

    def _token(self) -> str:
        return self._credential.get_token(STORAGE_SCOPE).token

    def read_table(self, name: str) -> Sequence[Any]:
        model = MODELS.get(name)
        if model is None:
            raise ConfigurationError(f"Unknown lakehouse table: {name}")
        try:
            table = self._delta_table(
                self.table_uri(name),
                storage_options={"bearer_token": self._token(), "use_fabric_endpoint": "true"},
            )
            rows = table.to_pyarrow_table().to_pylist()
        except Exception as exc:
            raise ConfigurationError(
                f"The lakehouse table {name} could not be read ({type(exc).__name__})"
            ) from exc
        try:
            return [model.model_validate(row) for row in rows]
        except ValidationError:
            raise ConfigurationError(
                f"The lakehouse table {name} does not match the expected schema"
            ) from None

    def read_manifest(self) -> dict[str, Any]:
        try:
            file_system = self._service.get_file_system_client(self._workspace_id)
            file_client = file_system.get_file_client(f"{self._lakehouse_id}/{MANIFEST_PATH}")
            manifest = json.loads(file_client.download_file().readall())
        except Exception as exc:
            raise ConfigurationError(
                f"The dataset manifest {MANIFEST_PATH} could not be read ({type(exc).__name__})"
            ) from exc
        if not isinstance(manifest, dict):
            raise ConfigurationError(f"The dataset manifest {MANIFEST_PATH} is not a JSON object")
        return manifest


def _load_manifest(client: OneLakeClient, enforce_guard: bool) -> dict[str, Any]:
    try:
        manifest = client.read_manifest()
    except FinGuardError:
        raise
    except Exception as exc:
        raise ConfigurationError(
            f"The dataset manifest could not be read ({type(exc).__name__}); "
            "refusing to load data without it"
        ) from exc
    if not isinstance(manifest, dict):
        raise ConfigurationError("The dataset manifest is not a JSON object; refusing to load data")
    if enforce_guard:
        guard.enforce(guard.check_manifest(manifest))
    try:
        as_of = datetime.fromisoformat(manifest["as_of"])
    except (KeyError, TypeError, ValueError):
        raise ConfigurationError("The dataset manifest lacks a valid as_of timestamp") from None
    if as_of.tzinfo is None:
        raise ConfigurationError("The dataset manifest as_of timestamp must be timezone aware")
    return manifest


class FabricLakehouseSource(LakehouseSource):
    """The local lakehouse source over tables served by a OneLakeClient.

    The manifest is checked first, so a dataset that is not declared synthetic is refused
    before any table is read.
    """

    name = "fabric-lakehouse"

    def __init__(self, client: OneLakeClient, *, enforce_guard: bool = True) -> None:
        manifest = _load_manifest(client, enforce_guard)
        super().__init__(
            None, enforce_guard=enforce_guard, reader=client.read_table, manifest=manifest
        )
        self.client = client


def build_source(profile: ClientProfile, deps: Mapping[str, Any]) -> FabricLakehouseSource:
    """Build the source from profile.azure, using an injected onelake_client when present."""
    azure = profile.azure
    workspace = setting(azure.fabric_workspace_id, "fabric_workspace_id")
    lakehouse = setting(azure.fabric_lakehouse_id, "fabric_lakehouse_id")
    client = deps.get("onelake_client")
    if client is None:
        client = DeltaOneLakeClient(workspace, lakehouse, credential(deps))
    return FabricLakehouseSource(client, enforce_guard=profile.controls.data_guard)
