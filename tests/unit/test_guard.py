import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from finguard.adapters.local.source import LakehouseSource
from finguard.config.factory import build_runtime
from finguard.config.profile import DataConfig
from finguard.controls import guard
from finguard.errors import ConfigurationError, DataGuardError


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ("card 4111 1111 1111 1111 was used", "pan"),
        ("ssn 123-45-6789 on file", "ssn"),
        ("account GB82WEST12345698765432 paid", "iban"),
        ("contact bob@gmail.com today", "email"),
        ("call +1 415 555 2671 now", "phone"),
        ("login from 8.8.8.8", "ip"),
    ],
)
def test_given_real_looking_personal_data_when_scanned_then_rule_is_reported(text, rule):
    # Act
    rules = {v.rule for v in guard.scan_text(text)}

    # Assert
    assert rule in rules


def test_given_reserved_and_synthetic_values_when_scanned_then_no_violation():
    # Arrange
    text = "mail a.b@example.test phone +1-555-0142 ip 203.0.113.9 id SYN-TXN-0000001"

    # Act & Assert
    assert guard.scan_text(text) == []


def test_given_non_prefixed_identifiers_when_checked_then_violation_is_reported():
    # Act
    violations = guard.check_ids("accounts", ["SYN-ACC-1", "ACC-2"])

    # Assert
    assert [v.rule for v in violations] == ["id_prefix"]


def test_given_manifest_not_declared_synthetic_when_checked_then_violation_is_reported():
    # Act
    violations = guard.check_manifest({"synthetic": False})

    # Assert
    assert [v.rule for v in violations] == ["manifest"]


def test_given_violations_when_enforced_then_data_guard_error_is_raised():
    # Act & Assert
    with pytest.raises(DataGuardError):
        guard.enforce(guard.scan_text("ssn 123-45-6789"))


def test_given_dataset_not_declared_synthetic_when_source_loads_then_it_refuses(
    dataset_root, tmp_path
):
    # Arrange
    copy = tmp_path / "copy"
    shutil.copytree(dataset_root, copy)
    manifest = json.loads((copy / "manifest.json").read_text(encoding="utf-8"))
    manifest["synthetic"] = False
    (copy / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    # Act & Assert
    with pytest.raises(DataGuardError):
        LakehouseSource(copy)


def test_given_repository_content_when_scanned_then_no_real_looking_data_is_found():
    # Arrange
    root = Path(__file__).resolve().parents[2]

    # Act
    violations = [
        v for sub in ("packs", "playbooks", "configs") for v in guard.scan_path(root / sub)
    ]

    # Assert
    assert violations == []


def test_given_a_source_override_that_is_not_declared_synthetic_when_the_runtime_is_built_then_it_is_refused(
    tmp_path, profile_factory, shared_components, source, mocker
):
    # Arrange
    mocker.patch.object(source, "synthetic", False)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="synthetic-first guard"):
        build_runtime(profile_factory(tmp_path), overrides=shared_components)


def test_given_a_source_override_without_a_synthetic_declaration_when_the_runtime_is_built_then_it_is_refused(
    tmp_path, profile_factory, shared_components, source
):
    # Arrange
    undeclared = SimpleNamespace(name="undeclared", as_of=source.as_of)

    # Act & Assert
    with pytest.raises(ConfigurationError, match="synthetic-first guard"):
        build_runtime(
            profile_factory(tmp_path), overrides={**shared_components, "source": undeclared}
        )


def test_given_a_de_identified_profile_when_a_non_synthetic_source_is_supplied_then_the_guard_does_not_apply(
    tmp_path, profile_factory, shared_components, source, mocker
):
    # Arrange
    mocker.patch.object(source, "synthetic", False)
    base = profile_factory(tmp_path)
    profile = base.model_copy(
        update={
            "data": DataConfig(
                mode="de_identified",
                deidentification_approval_ref="APPROVAL-1",
                path=base.data.path,
            )
        }
    )

    # Act
    runtime = build_runtime(profile, overrides=shared_components)

    # Assert
    assert runtime.source is source
