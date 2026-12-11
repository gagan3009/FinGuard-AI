"""Error hierarchy. Each error maps to a distinct control failure."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class FinGuardError(Exception):
    """Base class for all FinGuard errors."""


def describe_error(exc: BaseException) -> str:
    """Text safe to persist about an exception.

    FinGuard errors carry messages the code base wrote, so they are included. Any other
    exception may carry remote or untrusted text, so only its type is.
    """
    return str(exc) if isinstance(exc, FinGuardError) else type(exc).__name__


class NotFoundError(FinGuardError):
    """A requested entity does not exist."""


class AuthenticationError(FinGuardError):
    """The caller could not be authenticated."""


class AuthorizationError(FinGuardError):
    """The authenticated caller lacks the role or kind required for the action."""


class InvalidTransitionError(FinGuardError):
    """The requested case state transition is not permitted."""


class ConflictError(FinGuardError):
    """A concurrent change was detected. The caller should reload the case and retry."""


class AuditError(FinGuardError):
    """The audit log could not be written or read, or it is not trustworthy. Fail closed."""


class CaseStoreError(FinGuardError):
    """The case store could not complete a request, or it holds a document it cannot trust."""


class PlaybookError(FinGuardError):
    """A playbook is malformed, tampered with, unapproved or references an unknown tool."""


class ToolNotAllowedError(FinGuardError):
    """A tool call was attempted outside the playbook allow-list or with invalid arguments."""


class ConfigurationError(FinGuardError):
    """The client profile violates a mandatory control and the system refuses to start."""


class DataGuardError(FinGuardError):
    """Data failed the synthetic-first guard."""


class DecisionValidationError(FinGuardError):
    """A disposition was submitted without the required content."""


class InvestigationError(FinGuardError):
    """The investigation could not be completed.

    run_trace holds the tool calls recorded before the failure, so a failed case can still show
    what was attempted and what the gate refused.
    """

    def __init__(self, message: str = "", *, run_trace: Sequence[Any] | None = None) -> None:
        super().__init__(message)
        self.run_trace: list[Any] = list(run_trace or [])
