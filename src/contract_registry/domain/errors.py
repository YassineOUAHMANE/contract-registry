"""Domain errors. The API layer maps each one to an RFC 9457 problem response."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from contract_registry.domain.compatibility import Incompatibility


class RegistryError(Exception):
    """Base class for expected, user-facing errors."""


class InvalidSchemaError(RegistryError):
    pass


class SubjectNotFoundError(RegistryError):
    pass


class VersionNotFoundError(RegistryError):
    pass


class IncompatibleSchemaError(RegistryError):
    def __init__(self, mode: str, incompatibilities: list[Incompatibility]) -> None:
        self.mode = mode
        self.incompatibilities = incompatibilities
        super().__init__(f"schema is not {mode} compatible ({len(incompatibilities)} issue(s))")
