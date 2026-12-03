"""Database-level guarantees: migrations match the models, concurrent writers are safe."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient

from contract_registry.adapters.db import make_engine
from contract_registry.adapters.orm import Base
from contract_registry.cli import main
from contract_registry.settings import get_settings


def test_migrations_match_the_orm_models(database_url: str) -> None:
    engine = make_engine(database_url)
    with engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    engine.dispose()
    assert diff == [], f"models and migrations drifted: {diff}"


def test_concurrent_registrations_get_contiguous_versions(
    database_url: str, client: TestClient, writer: dict[str, str]
) -> None:
    if database_url.startswith("sqlite"):
        pytest.skip("row-level locking is exercised on PostgreSQL")

    def body(i: int) -> dict[str, Any]:
        fields = [{"name": "id", "type": "string"}]
        fields += [{"name": f"f{j}", "type": "int", "nullable": True} for j in range(i)]
        return {"fields": fields}

    def post(i: int) -> int:
        r = client.post("/subjects/race/versions", json=body(i), headers=writer)
        return r.status_code

    with ThreadPoolExecutor(max_workers=8) as pool:
        codes = list(pool.map(post, range(16)))

    assert set(codes) <= {201, 409}
    versions = client.get("/subjects/race/versions", headers=writer).json()
    assert versions == list(range(1, len(versions) + 1))  # no gaps, no duplicates
    assert codes.count(201) == len(versions)


def test_cli_issues_working_keys(
    database_url: str,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("REGISTRY_DATABASE_URL", database_url)
    get_settings.cache_clear()
    try:
        main(["migrate"])
        main(["create-api-key", "--name", "ci", "--scopes", "read"])
    finally:
        get_settings.cache_clear()
    out = capsys.readouterr().out
    assert "database is up to date" in out
    raw = next(line for line in out.splitlines() if line.startswith("crk_"))
    assert client.get("/subjects", headers={"X-API-Key": raw}).status_code == 200
