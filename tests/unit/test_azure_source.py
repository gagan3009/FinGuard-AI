from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from deltalake import DeltaTable

from finguard.adapters.azure import _sdk
from finguard.adapters.azure import source as source_module
from finguard.adapters.azure.source import (
    MANIFEST_PATH,
    STORAGE_SCOPE,
    DeltaOneLakeClient,
    FabricLakehouseSource,
    OneLakeClient,
    build_source,
)
from finguard.adapters.azure.testing_data import FakeCredential, FakeOneLakeClient
from finguard.config.factory import build_runtime
from finguard.config.profile import ClientProfile, PathsConfig
from finguard.errors import ConfigurationError, DataGuardError
from finguard.synthetic import lakehouse

REPO = Path(__file__).resolve().parents[2]
WORKSPACE = "00000000-0000-0000-0000-000000000001"
LAKEHOUSE = "00000000-0000-0000-0000-000000000002"
TABLES = ["accounts", "customers", "devices", "device_links", "beneficiaries", "transactions"]


@pytest.fixture
def manifest(dataset_root) -> dict[str, Any]:
    return lakehouse.read_manifest(dataset_root)


class LocalDeltaTable:
    """Stands in for deltalake.DeltaTable: serves the local table named by the OneLake URI."""

    def __init__(self, root: Path, calls: list[tuple[str, dict[str, str]]] | None = None) -> None:
        self.root = root
        self.calls = calls if calls is not None else []

    def __call__(self, uri: str, storage_options: dict[str, str]) -> DeltaTable:
        self.calls.append((uri, dict(storage_options)))
        return DeltaTable(str(self.root / "tables" / uri.rsplit("/", 1)[1]))


class FakeDataLakeService:
    """Stands in for DataLakeServiceClient and records the file that was requested."""

    def __init__(self, content: bytes | Exception) -> None:
        self.content = content
        self.requested: list[tuple[str, str]] = []
        self._file_system = ""

    def get_file_system_client(self, file_system: str) -> FakeDataLakeService:
        self._file_system = file_system
        return self

    def get_file_client(self, path: str) -> FakeDataLakeService:
        self.requested.append((self._file_system, path))
        return self

    def download_file(self) -> FakeDataLakeService:
        if isinstance(self.content, Exception):
            raise self.content
        return self

    def readall(self) -> bytes:
        assert isinstance(self.content, bytes)
        return self.content


def delta_client(
    dataset_root: Path,
    manifest: dict[str, Any],
    credential: FakeCredential | None = None,
    calls: list[tuple[str, dict[str, str]]] | None = None,
) -> DeltaOneLakeClient:
    return DeltaOneLakeClient(
        WORKSPACE,
        LAKEHOUSE,
        credential or FakeCredential("SECRET-TOKEN-77aa"),
        delta_table=LocalDeltaTable(dataset_root, calls),
        service_client=FakeDataLakeService(json.dumps(manifest).encode()),
    )


# Parity with the local lakehouse source


def test_given_fake_onelake_when_source_loaded_then_every_table_equals_the_local_source(
    dataset_root, source
):
    # Arrange
    client = FakeOneLakeClient(dataset_root)

    # Act
    fabric = FabricLakehouseSource(client)

    # Assert
    assert fabric.snapshot() == source.snapshot()
    assert fabric.list_alerts() == source.list_alerts()
    assert fabric.as_of == source.as_of
    assert fabric.synthetic is True
    assert fabric.name == "fabric-lakehouse"
    assert isinstance(client, OneLakeClient)


def test_given_showcase_alert_when_queried_then_account_data_equals_the_local_source(
    dataset_root, source, showcase
):
    # Arrange
    fabric = FabricLakehouseSource(FakeOneLakeClient(dataset_root))
    alert = source.get_alert(showcase["mule_alert_id"])

    # Act & Assert
    assert fabric.get_alert(alert.alert_id) == alert
    assert fabric.get_transactions(alert.account_id) == source.get_transactions(alert.account_id)
    assert fabric.get_device_links(alert.account_id) == source.get_device_links(alert.account_id)
    payee = next(
        t.counterparty_id
        for t in source.get_transactions(alert.account_id)
        if t.counterparty_id.startswith("SYN-BEN-")
    )
    assert fabric.get_counterparty_payers(payee) == source.get_counterparty_payers(payee)


# Synthetic-first guard and manifest handling


@pytest.mark.parametrize(
    "change",
    [
        {"synthetic": False},
        {"synthetic": "true"},
        {"synthetic": None},
        {"synthetic": 1},
    ],
)
def test_given_manifest_not_declared_synthetic_when_source_loaded_then_data_guard_refuses_before_reading_tables(
    dataset_root, manifest, change
):
    # Arrange
    client = FakeOneLakeClient(dataset_root, manifest={**manifest, **change})

    # Act & Assert
    with pytest.raises(DataGuardError, match="not declared synthetic"):
        FabricLakehouseSource(client)
    assert client.tables_read == []


def test_given_manifest_without_synthetic_flag_when_source_loaded_then_it_is_never_assumed_synthetic(
    dataset_root, manifest
):
    # Arrange
    undeclared = {k: v for k, v in manifest.items() if k != "synthetic"}
    client = FakeOneLakeClient(dataset_root, manifest=undeclared)

    # Act & Assert
    with pytest.raises(DataGuardError):
        FabricLakehouseSource(client)
    assert client.tables_read == []


def test_given_guard_disabled_and_non_synthetic_manifest_when_loaded_then_flag_is_reported_false(
    dataset_root, manifest
):
    # Arrange
    client = FakeOneLakeClient(dataset_root, manifest={**manifest, "synthetic": False})

    # Act
    fabric = FabricLakehouseSource(client, enforce_guard=False)

    # Assert
    assert fabric.synthetic is False


@pytest.mark.parametrize(
    "error",
    [
        FileNotFoundError("missing"),
        OSError("unreadable"),
        PermissionError("denied"),
        ValueError("x"),
    ],
)
def test_given_manifest_that_cannot_be_read_when_source_loaded_then_it_fails_closed(
    dataset_root, error
):
    # Arrange
    client = FakeOneLakeClient(dataset_root, manifest_error=error)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="could not be read"):
        FabricLakehouseSource(client)
    assert client.tables_read == []


@pytest.mark.parametrize("bad", [["not", "an", "object"], "text", None, 5])
def test_given_manifest_that_is_not_an_object_when_source_loaded_then_it_fails_closed(
    dataset_root, bad
):
    # Arrange
    client = FakeOneLakeClient(dataset_root)
    client.read_manifest = lambda: bad  # type: ignore[method-assign]

    # Act & Assert
    with pytest.raises(ConfigurationError, match="not a JSON object"):
        FabricLakehouseSource(client)
    assert client.tables_read == []


@pytest.mark.parametrize(
    "as_of",
    [None, "", "yesterday", 20260331, "2026-03-31T12:00:00"],
)
def test_given_manifest_with_unusable_as_of_when_source_loaded_then_it_fails_closed(
    dataset_root, manifest, as_of
):
    # Arrange
    client = FakeOneLakeClient(dataset_root, manifest={**manifest, "as_of": as_of})

    # Act & Assert
    with pytest.raises(ConfigurationError, match="as_of"):
        FabricLakehouseSource(client)
    assert client.tables_read == []


def test_given_manifest_without_as_of_when_source_loaded_then_it_fails_closed(
    dataset_root, manifest
):
    # Arrange
    client = FakeOneLakeClient(
        dataset_root, manifest={k: v for k, v in manifest.items() if k != "as_of"}
    )

    # Act & Assert
    with pytest.raises(ConfigurationError, match="as_of"):
        FabricLakehouseSource(client)


def test_given_identifiers_without_synthetic_prefix_when_source_loaded_then_data_guard_refuses(
    dataset_root,
):
    # Arrange
    class StrippedIds(FakeOneLakeClient):
        def read_table(self, name: str):
            rows = super().read_table(name)
            if name != "accounts":
                return rows
            return [
                r.model_copy(update={"account_id": r.account_id.removeprefix("SYN-")}) for r in rows
            ]

    # Act & Assert
    with pytest.raises(DataGuardError, match="SYN-"):
        FabricLakehouseSource(StrippedIds(dataset_root))


def test_given_table_read_failure_when_source_loaded_then_no_partial_source_is_returned(
    dataset_root,
):
    # Arrange
    class Failing(FakeOneLakeClient):
        def read_table(self, name: str):
            if name == "transactions":
                raise ConfigurationError("transactions unreadable")
            return super().read_table(name)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="transactions unreadable"):
        FabricLakehouseSource(Failing(dataset_root))


# The default OneLake client


def test_given_default_client_when_table_read_then_it_uses_the_abfss_uri_and_fabric_options(
    dataset_root, manifest, source
):
    # Arrange
    calls: list[tuple[str, dict[str, str]]] = []
    client = delta_client(dataset_root, manifest, calls=calls)

    # Act
    accounts = client.read_table("accounts")

    # Assert
    uri, options = calls[0]
    assert (
        uri == f"abfss://{WORKSPACE}@onelake.dfs.fabric.microsoft.com/{LAKEHOUSE}/Tables/accounts"
    )
    assert options == {"bearer_token": "SECRET-TOKEN-77aa", "use_fabric_endpoint": "true"}
    assert accounts == source.snapshot().accounts


def test_given_default_client_when_tables_read_twice_then_a_fresh_token_is_requested_each_time(
    dataset_root, manifest
):
    # Arrange
    credential = FakeCredential("SECRET-TOKEN-77aa")
    client = delta_client(dataset_root, manifest, credential)

    # Act
    client.read_table("accounts")
    client.read_table("customers")

    # Assert
    assert credential.scopes == [(STORAGE_SCOPE,), (STORAGE_SCOPE,)]


def test_given_default_client_when_manifest_read_then_the_lakehouse_file_is_fetched(
    dataset_root, manifest
):
    # Arrange
    client = delta_client(dataset_root, manifest)

    # Act
    loaded = client.read_manifest()

    # Assert
    assert loaded == manifest
    assert client._service.requested == [(WORKSPACE, f"{LAKEHOUSE}/{MANIFEST_PATH}")]
    assert MANIFEST_PATH == "Files/finguard/manifest.json"


def test_given_default_client_when_source_loaded_then_it_equals_the_local_source(
    dataset_root, manifest, source
):
    # Act
    fabric = FabricLakehouseSource(delta_client(dataset_root, manifest))

    # Assert
    assert fabric.snapshot() == source.snapshot()
    assert fabric.list_alerts() == source.list_alerts()


@pytest.mark.parametrize(
    "content",
    [
        FileNotFoundError("ResourceNotFound secret-detail"),
        b"{not json",
        b'["a", "list"]',
        b"",
    ],
)
def test_given_default_client_when_manifest_missing_or_invalid_then_source_fails_closed(
    dataset_root, content
):
    # Arrange
    client = DeltaOneLakeClient(
        WORKSPACE,
        LAKEHOUSE,
        FakeCredential(),
        delta_table=LocalDeltaTable(dataset_root),
        service_client=FakeDataLakeService(content),
    )

    # Act & Assert
    with pytest.raises(ConfigurationError) as caught:
        FabricLakehouseSource(client)
    assert "secret-detail" not in str(caught.value)


def test_given_default_client_when_table_unreadable_then_error_hides_the_cause_message(
    dataset_root, manifest
):
    # Arrange
    def broken(uri: str, storage_options: dict[str, str]) -> Any:
        raise OSError("token=SECRET-TOKEN-77aa abfss://private")

    client = DeltaOneLakeClient(
        WORKSPACE,
        LAKEHOUSE,
        FakeCredential(),
        delta_table=broken,
        service_client=FakeDataLakeService(json.dumps(manifest).encode()),
    )

    # Act & Assert
    with pytest.raises(ConfigurationError, match="accounts could not be read") as caught:
        client.read_table("accounts")
    assert "SECRET-TOKEN-77aa" not in str(caught.value)
    assert "OSError" in str(caught.value)


def test_given_table_with_unexpected_schema_when_read_then_configuration_error_without_row_values(
    dataset_root, manifest
):
    # Arrange
    class Table:
        def to_pyarrow_table(self) -> Table:
            return self

        def to_pylist(self) -> list[dict[str, Any]]:
            return [{"account_id": "SYN-ACC-1", "surprise": "SECRET-ROW-VALUE"}]

    client = DeltaOneLakeClient(
        WORKSPACE,
        LAKEHOUSE,
        FakeCredential(),
        delta_table=lambda uri, storage_options: Table(),
        service_client=FakeDataLakeService(json.dumps(manifest).encode()),
    )

    # Act & Assert
    with pytest.raises(ConfigurationError, match="expected schema") as caught:
        client.read_table("accounts")
    assert "SECRET-ROW-VALUE" not in str(caught.value)


def test_given_unknown_table_name_when_read_then_configuration_error(dataset_root, manifest):
    # Arrange
    client = delta_client(dataset_root, manifest)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="Unknown lakehouse table"):
        client.read_table("accounts/../secrets")


@pytest.mark.parametrize("bad", ["", "a/b", "../x", "a@b", "a b", "a?b#c"])
def test_given_unsafe_lakehouse_identifier_when_client_built_then_configuration_error(
    dataset_root, manifest, bad
):
    # Act & Assert
    with pytest.raises(ConfigurationError, match="Fabric identifier"):
        DeltaOneLakeClient(
            bad,
            LAKEHOUSE,
            FakeCredential(),
            delta_table=LocalDeltaTable(dataset_root),
            service_client=FakeDataLakeService(b"{}"),
        )


def test_given_real_datalake_sdk_when_default_client_built_then_no_network_call_is_needed(
    dataset_root,
):
    # Act
    client = DeltaOneLakeClient(
        WORKSPACE, LAKEHOUSE, FakeCredential(), delta_table=LocalDeltaTable(dataset_root)
    )

    # Assert
    assert type(client._service).__name__ == "DataLakeServiceClient"
    assert client._service.url.startswith("https://onelake.dfs.fabric.microsoft.com")


@pytest.mark.parametrize("missing", ["deltalake", "azure.storage.filedatalake"])
def test_given_missing_sdk_when_default_client_built_then_configuration_error_shows_install_hint(
    monkeypatch, missing
):
    # Arrange
    def import_module(name: str) -> Any:
        if name == missing:
            raise ImportError(f"No module named {name}")
        return SimpleNamespace(DeltaTable=object, DataLakeServiceClient=object)

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=import_module))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        DeltaOneLakeClient(WORKSPACE, LAKEHOUSE, FakeCredential())


def test_given_requests_and_failures_when_logging_captured_then_token_is_never_logged(
    dataset_root, manifest, caplog
):
    # Arrange
    caplog.set_level(logging.DEBUG)
    credential = FakeCredential("SECRET-TOKEN-77aa")
    client = delta_client(dataset_root, manifest, credential)

    # Act
    FabricLakehouseSource(client)
    with pytest.raises(ConfigurationError) as caught:
        client.read_table("nope")

    # Assert
    assert "SECRET-TOKEN-77aa" not in caplog.text
    assert "SECRET-TOKEN-77aa" not in str(caught.value)
    assert "SECRET-TOKEN-77aa" not in repr(client)


# Construction from a profile


def fabric_profile(tmp_path: Path, dataset_root: Path, **azure: str) -> ClientProfile:
    settings = {"fabric_workspace_id": WORKSPACE, "fabric_lakehouse_id": LAKEHOUSE, **azure}
    return ClientProfile(
        data={"path": dataset_root},
        adapters={"source": "fabric_lakehouse"},
        policy_packs=[REPO / "packs" / "policy" / "neutral"],
        playbook={"path": REPO / "playbooks" / "money-mule.yaml"},
        paths=PathsConfig(
            audit_log=tmp_path / "audit.jsonl", case_db=tmp_path / "cases.sqlite3", model_dir=None
        ),
        azure=settings,
    )


def test_given_injected_onelake_client_when_runtime_built_then_source_is_the_fabric_adapter(
    tmp_path, dataset_root, source
):
    # Arrange
    client = FakeOneLakeClient(dataset_root)

    # Act
    runtime = build_runtime(
        fabric_profile(tmp_path, dataset_root), overrides={"onelake_client": client}
    )

    # Assert
    assert isinstance(runtime.source, FabricLakehouseSource)
    assert runtime.source.client is client
    assert runtime.source.list_alerts() == source.list_alerts()


def test_given_non_synthetic_manifest_when_runtime_built_then_system_refuses_to_start(
    tmp_path, dataset_root, manifest
):
    # Arrange
    client = FakeOneLakeClient(dataset_root, manifest={**manifest, "synthetic": False})

    # Act & Assert
    with pytest.raises(DataGuardError):
        build_runtime(fabric_profile(tmp_path, dataset_root), overrides={"onelake_client": client})


def test_given_no_client_when_source_built_then_default_client_gets_ids_and_credential(
    tmp_path, dataset_root, monkeypatch
):
    # Arrange
    seen: list[tuple[Any, ...]] = []

    def fake_client(workspace: str, lakehouse: str, credential: Any) -> FakeOneLakeClient:
        seen.append((workspace, lakehouse, credential))
        return FakeOneLakeClient(dataset_root)

    monkeypatch.setattr(source_module, "DeltaOneLakeClient", fake_client)
    credential = FakeCredential()

    # Act
    built = build_source(fabric_profile(tmp_path, dataset_root), {"credential": credential})

    # Assert
    assert seen == [(WORKSPACE, LAKEHOUSE, credential)]
    assert built.name == "fabric-lakehouse"


def test_given_no_credential_and_missing_sdk_when_source_built_then_install_hint_is_shown(
    tmp_path, dataset_root, monkeypatch
):
    # Arrange
    def missing(name: str) -> Any:
        raise ImportError(f"No module named {name}")

    monkeypatch.setattr(_sdk, "importlib", SimpleNamespace(import_module=missing))

    # Act & Assert
    with pytest.raises(ConfigurationError, match="uv sync --extra azure"):
        build_source(fabric_profile(tmp_path, dataset_root), {})


def test_given_missing_setting_when_source_built_then_configuration_error_names_it():
    # Arrange
    profile = ClientProfile(adapters={"source": "fabric_lakehouse"})

    # Act & Assert
    with pytest.raises(ConfigurationError, match=r"azure\.fabric_workspace_id"):
        build_source(profile, {})
