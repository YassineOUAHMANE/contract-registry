"""Ports: what the application needs from persistence. Adapters implement them."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from contract_registry.domain.compatibility import CompatibilityMode
from contract_registry.domain.schema import Schema


@dataclass(frozen=True, slots=True)
class Subject:
    name: str
    compatibility: CompatibilityMode
    owner: str | None
    description: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SchemaVersion:
    subject: str
    version: int
    schema: Schema
    fingerprint: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class ApiKey:
    id: int
    name: str
    scopes: frozenset[str]


class ContractRepository(Protocol):
    def get_subject(self, name: str, *, for_update: bool = False) -> Subject | None: ...

    def create_subject(
        self,
        name: str,
        compatibility: CompatibilityMode,
        owner: str | None,
        description: str | None,
    ) -> Subject: ...

    def set_compatibility(self, name: str, mode: CompatibilityMode) -> Subject: ...

    def list_subjects(self, *, limit: int, offset: int) -> list[Subject]: ...

    def versions(self, subject: str) -> list[SchemaVersion]: ...

    def find_by_fingerprint(self, subject: str, fingerprint: str) -> SchemaVersion | None: ...

    def add_version(self, subject: str, version: int, schema: Schema) -> SchemaVersion: ...


class ApiKeyRepository(Protocol):
    def create(self, name: str, key_hash: str, scopes: frozenset[str]) -> ApiKey: ...

    def find_active(self, key_hash: str) -> ApiKey | None: ...
