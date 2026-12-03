"""In-memory repositories: fast unit tests of the application layer, no database."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

from contract_registry.application.ports import ApiKey, SchemaVersion, Subject
from contract_registry.domain.compatibility import CompatibilityMode
from contract_registry.domain.schema import Schema


class InMemoryContractRepository:
    def __init__(self) -> None:
        self._subjects: dict[str, Subject] = {}
        self._versions: dict[str, list[SchemaVersion]] = {}

    def get_subject(self, name: str, *, for_update: bool = False) -> Subject | None:
        return self._subjects.get(name)

    def create_subject(
        self,
        name: str,
        compatibility: CompatibilityMode,
        owner: str | None,
        description: str | None,
    ) -> Subject:
        subject = Subject(name, compatibility, owner, description, datetime.now(UTC))
        self._subjects.setdefault(name, subject)
        self._versions.setdefault(name, [])
        return self._subjects[name]

    def set_compatibility(self, name: str, mode: CompatibilityMode) -> Subject:
        self._subjects[name] = replace(self._subjects[name], compatibility=mode)
        return self._subjects[name]

    def list_subjects(self, *, limit: int, offset: int) -> list[Subject]:
        return sorted(self._subjects.values(), key=lambda s: s.name)[offset : offset + limit]

    def versions(self, subject: str) -> list[SchemaVersion]:
        return list(self._versions.get(subject, []))

    def find_by_fingerprint(self, subject: str, fingerprint: str) -> SchemaVersion | None:
        return next(
            (v for v in self._versions.get(subject, []) if v.fingerprint == fingerprint), None
        )

    def add_version(self, subject: str, version: int, schema: Schema) -> SchemaVersion:
        sv = SchemaVersion(subject, version, schema, schema.fingerprint(), datetime.now(UTC))
        self._versions[subject].append(sv)
        return sv


class InMemoryApiKeyRepository:
    def __init__(self) -> None:
        self._keys: dict[str, ApiKey] = {}

    def create(self, name: str, key_hash: str, scopes: frozenset[str]) -> ApiKey:
        key = ApiKey(id=len(self._keys) + 1, name=name, scopes=scopes)
        self._keys[key_hash] = key
        return key

    def find_active(self, key_hash: str) -> ApiKey | None:
        return self._keys.get(key_hash)
