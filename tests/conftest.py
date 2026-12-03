from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from contract_registry.adapters.db import make_engine, make_session_factory, unit_of_work
from contract_registry.adapters.sql_repository import SqlApiKeyRepository
from contract_registry.api.app import create_app
from contract_registry.application.service import ApiKeyService
from contract_registry.cli import migrate
from contract_registry.settings import Settings

POSTGRES_URL = os.environ.get("TEST_POSTGRES_URL")  # e.g. postgresql+psycopg://u@localhost/db

ORDERS_V1: dict[str, Any] = {
    "fields": [
        {"name": "order_id", "type": "string"},
        {"name": "amount", "type": "int"},
        {"name": "created_at", "type": "timestamp"},
    ]
}


def _reset_postgres(url: str) -> None:
    engine = make_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    engine.dispose()


@pytest.fixture(
    params=[
        "sqlite",
        pytest.param(
            "postgres",
            marks=pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL not set"),
        ),
    ]
)
def database_url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    """A freshly migrated database, on SQLite and (when available) PostgreSQL."""
    if request.param == "sqlite":
        url = f"sqlite:///{tmp_path / 'registry.db'}"
    else:
        assert POSTGRES_URL
        url = POSTGRES_URL
        _reset_postgres(url)
    migrate(url)
    return url


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(database_url=database_url, log_level="WARNING")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings)
    with TestClient(app) as c:
        yield c
    app.state.engine.dispose()


@pytest.fixture
def issue_key(settings: Settings) -> Callable[..., str]:
    factory = make_session_factory(make_engine(settings.database_url))

    def issue(*scopes: str, name: str = "test") -> str:
        with unit_of_work(factory) as session:
            raw, _ = ApiKeyService(SqlApiKeyRepository(session)).issue(name, scopes)
        return raw

    return issue


@pytest.fixture
def writer(issue_key: Callable[..., str]) -> dict[str, str]:
    return {"X-API-Key": issue_key("write")}


@pytest.fixture
def reader(issue_key: Callable[..., str]) -> dict[str, str]:
    return {"X-API-Key": issue_key("read")}


@pytest.fixture
def admin(issue_key: Callable[..., str]) -> dict[str, str]:
    return {"X-API-Key": issue_key("admin")}
