"""Use cases. Orchestrates the domain rules over a repository; knows nothing about HTTP."""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from contract_registry.application.ports import (
    ApiKey,
    ApiKeyRepository,
    ContractRepository,
    SchemaVersion,
    Subject,
)
from contract_registry.domain import compatibility
from contract_registry.domain.compatibility import CompatibilityMode, Incompatibility
from contract_registry.domain.errors import (
    IncompatibleSchemaError,
    SubjectNotFoundError,
    VersionNotFoundError,
)
from contract_registry.domain.schema import Schema
from contract_registry.domain.validation import ValidationReport, validate_records

KEY_PREFIX = "crk_"


@dataclass(frozen=True, slots=True)
class RegisterResult:
    version: SchemaVersion
    created: bool  # False when an identical schema was already registered


class RegistryService:
    def __init__(self, repo: ContractRepository, default_mode: CompatibilityMode) -> None:
        self.repo = repo
        self.default_mode = default_mode

    # --- subjects ------------------------------------------------------------------
    def subject(self, name: str) -> Subject:
        subject = self.repo.get_subject(name)
        if subject is None:
            raise SubjectNotFoundError(f"subject '{name}' does not exist")
        return subject

    def list_subjects(self, limit: int = 100, offset: int = 0) -> list[Subject]:
        return self.repo.list_subjects(limit=limit, offset=offset)

    def set_compatibility(self, name: str, mode: CompatibilityMode) -> Subject:
        self.subject(name)
        return self.repo.set_compatibility(name, mode)

    # --- versions ------------------------------------------------------------------
    def register(
        self,
        name: str,
        schema: Schema,
        *,
        owner: str | None = None,
        description: str | None = None,
    ) -> RegisterResult:
        """Register a new version if it is compatible. Idempotent for identical schemas."""
        subject = self.repo.get_subject(name, for_update=True)  # serialises concurrent writers
        if subject is None:
            subject = self.repo.create_subject(name, self.default_mode, owner, description)

        existing = self.repo.find_by_fingerprint(name, schema.fingerprint())
        if existing is not None:
            return RegisterResult(existing, created=False)

        history = self.repo.versions(name)
        issues = compatibility.check(
            schema, [(v.version, v.schema) for v in history], subject.compatibility
        )
        if issues:
            raise IncompatibleSchemaError(subject.compatibility.value, issues)
        next_version = history[-1].version + 1 if history else 1
        return RegisterResult(self.repo.add_version(name, next_version, schema), created=True)

    def check(self, name: str, schema: Schema) -> tuple[CompatibilityMode, list[Incompatibility]]:
        """Dry run of `register`: would this schema be accepted?

        A subject that does not exist yet is not an error: `register` would create it with
        this schema as version 1, so the answer is "compatible" under the default mode.
        """
        subject = self.repo.get_subject(name)
        if subject is None:
            return self.default_mode, []
        history = [(v.version, v.schema) for v in self.repo.versions(name)]
        return subject.compatibility, compatibility.check(schema, history, subject.compatibility)

    def versions(self, name: str) -> list[SchemaVersion]:
        self.subject(name)
        return self.repo.versions(name)

    def version(self, name: str, version: int | str) -> SchemaVersion:
        history = self.versions(name)
        if version == "latest":
            if not history:
                raise VersionNotFoundError(f"subject '{name}' has no versions")
            return history[-1]
        for v in history:
            if v.version == version:
                return v
        raise VersionNotFoundError(f"subject '{name}' has no version {version}")

    def validate(
        self,
        name: str,
        version: int | str,
        records: Iterable[Mapping[str, Any]],
        *,
        strict: bool = False,
    ) -> tuple[SchemaVersion, ValidationReport]:
        sv = self.version(name, version)
        return sv, validate_records(sv.schema, records, strict=strict)


def hash_key(raw_key: str) -> str:
    # API keys are 256-bit random tokens, so a fast hash is enough (no dictionary attack).
    return hashlib.sha256(raw_key.encode()).hexdigest()


class ApiKeyService:
    VALID_SCOPES = frozenset({"read", "write", "admin"})

    def __init__(self, repo: ApiKeyRepository) -> None:
        self.repo = repo

    def issue(self, name: str, scopes: Iterable[str]) -> tuple[str, ApiKey]:
        wanted = frozenset(scopes)
        unknown = wanted - self.VALID_SCOPES
        if unknown or not wanted:
            raise ValueError(f"invalid scopes {sorted(unknown) or '[]'}")
        raw = KEY_PREFIX + secrets.token_urlsafe(32)
        return raw, self.repo.create(name, hash_key(raw), wanted)

    def authenticate(self, raw_key: str) -> ApiKey | None:
        if not raw_key.startswith(KEY_PREFIX):
            return None
        return self.repo.find_active(hash_key(raw_key))
