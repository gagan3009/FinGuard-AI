"""Lazy access to the optional Azure SDK packages.

Adapters import SDKs through these helpers so that a missing package becomes an actionable
ConfigurationError when the adapter is built, not an ImportError deep inside a request.
Adapters accept ready-made clients through the deps mapping, which is how tests supply fakes.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from types import ModuleType
from typing import Any

from finguard.errors import ConfigurationError

INSTALL_HINT = "Install the azure extra: uv sync --extra azure"


def require(module: str) -> ModuleType:
    """Import an optional SDK module, or raise ConfigurationError with the install hint."""
    try:
        return importlib.import_module(module)
    except ImportError as exc:
        raise ConfigurationError(
            f"The Azure SDK module {module} is not installed ({exc}). {INSTALL_HINT}"
        ) from exc


def credential(deps: Mapping[str, Any]) -> Any:
    """The injected credential, or DefaultAzureCredential (managed identity in Azure)."""
    injected = deps.get("credential")
    if injected is not None:
        return injected
    return require("azure.identity").DefaultAzureCredential()


def setting(value: str | None, name: str) -> str:
    """A required profile setting. Raises ConfigurationError when it is missing."""
    if not value:
        raise ConfigurationError(f"The Azure setting azure.{name} is required for this adapter")
    return value
