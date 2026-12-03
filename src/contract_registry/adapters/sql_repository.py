"""SQL implementation of the repository ports (PostgreSQL in production, SQLite in tests)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from contract_registry.adapters.orm import ApiKeyRow, SchemaVersionRow, SubjectRow
from contract_registry.application.ports import ApiKey, SchemaVersion, Subject
from contract_registry.domain.compatibility import CompatibilityMode
from contract_registry.domain.errors import SubjectNotFoundError
from contract_registry.domain.schema import Schema


def _aware(ts: datetime) -> datetime:
    # SQLite drops tzinfo; every timestamp we store is UTC.
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _subject(row: SubjectRow) -> Subject:
    return Subject(
        name=row.name,
        compatibility=CompatibilityMode(row.compatibility),
        owner=row.owner,
        description=row.description,
        created_at=_aware(row.created_at),
    )


def _version(row: SchemaVersionRow, subject: str) -> SchemaVersion:
    return SchemaVersion(
        subject=subject,
        version=row.version,
        schema=Schema.from_dict(row.definition),
        fingerprint=row.fingerprint,
        created_at=_aware(row.created_at),
    )


class SqlContractRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def _row(self, name: str, *, for_update: bool = False) -> SubjectRow | None:
        stmt = select(SubjectRow).where(SubjectRow.name == name)
        if for_update:
            stmt = stmt.with_for_update()
        return self.session.scalars(stmt).one_or_none()

    def _require(self, name: str, *, for_update: bool = False) -> SubjectRow:
        row = self._row(name, for_update=for_update)
        if row is None:
            raise SubjectNotFoundError(f"subject '{name}' does not exist")
        return row

    def get_subject(self, name: str, *, for_update: bool = False) -> Subject | None:
        row = self._row(name, for_update=for_update)
        return _subject(row) if row else None

    def create_subject(
        self,
        name: str,
        compatibility: CompatibilityMode,
        owner: str | None,
        description: str | None,
    ) -> Subject:
        # Two writers may race to create the same subject: the loser falls back to the
        # winner's row (savepoint keeps the outer transaction usable).
        try:
            with self.session.begin_nested():
                row = SubjectRow(
                    name=name,
                    compatibility=compatibility.value,
                    owner=owner,
                    description=description,
                )
                self.session.add(row)
        except IntegrityError:
            row = self._require(name, for_update=True)
        return _subject(row)

    def set_compatibility(self, name: str, mode: CompatibilityMode) -> Subject:
        row = self._require(name)
        row.compatibility = mode.value
        self.session.flush()
        return _subject(row)

    def list_subjects(self, *, limit: int, offset: int) -> list[Subject]:
        stmt = select(SubjectRow).order_by(SubjectRow.name).limit(limit).offset(offset)
        return [_subject(r) for r in self.session.scalars(stmt)]

    def versions(self, subject: str) -> list[SchemaVersion]:
        stmt = (
            select(SchemaVersionRow)
            .join(SubjectRow)
            .where(SubjectRow.name == subject)
            .order_by(SchemaVersionRow.version)
        )
        return [_version(r, subject) for r in self.session.scalars(stmt)]

    def find_by_fingerprint(self, subject: str, fingerprint: str) -> SchemaVersion | None:
        stmt = (
            select(SchemaVersionRow)
            .join(SubjectRow)
            .where(SubjectRow.name == subject, SchemaVersionRow.fingerprint == fingerprint)
        )
        row = self.session.scalars(stmt).one_or_none()
        return _version(row, subject) if row else None

    def add_version(self, subject: str, version: int, schema: Schema) -> SchemaVersion:
        parent = self._require(subject)
        row = SchemaVersionRow(
            subject_id=parent.id,
            version=version,
            fingerprint=schema.fingerprint(),
            definition=schema.to_dict(),
        )
        self.session.add(row)
        self.session.flush()
        return _version(row, subject)


class SqlApiKeyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def create(self, name: str, key_hash: str, scopes: frozenset[str]) -> ApiKey:
        row = ApiKeyRow(name=name, key_hash=key_hash, scopes=",".join(sorted(scopes)))
        self.session.add(row)
        self.session.flush()
        return ApiKey(id=row.id, name=row.name, scopes=scopes)

    def find_active(self, key_hash: str) -> ApiKey | None:
        stmt = select(ApiKeyRow).where(
            ApiKeyRow.key_hash == key_hash, ApiKeyRow.revoked_at.is_(None)
        )
        row = self.session.scalars(stmt).one_or_none()
        if row is None:
            return None
        return ApiKey(id=row.id, name=row.name, scopes=frozenset(row.scopes.split(",")))
