"""Admin CLI: database migrations and API-key management."""

from __future__ import annotations

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config

from contract_registry.adapters.db import make_engine, make_session_factory, unit_of_work
from contract_registry.adapters.sql_repository import SqlApiKeyRepository
from contract_registry.application.service import ApiKeyService
from contract_registry.settings import get_settings

ROOT = Path(__file__).resolve().parent  # migrations ship inside the package


def alembic_config(database_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def migrate(database_url: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(database_url), revision)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="contract-registry")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate", help="apply database migrations (alembic upgrade head)")
    key_cmd = sub.add_parser("create-api-key", help="issue an API key (printed once)")
    key_cmd.add_argument("--name", required=True)
    key_cmd.add_argument("--scopes", default="read", help="comma-separated: read,write,admin")
    args = parser.parse_args(argv)

    settings = get_settings()
    if args.cmd == "migrate":
        migrate(settings.database_url)
        print("database is up to date")
    elif args.cmd == "create-api-key":
        factory = make_session_factory(make_engine(settings.database_url))
        with unit_of_work(factory) as session:
            raw, key = ApiKeyService(SqlApiKeyRepository(session)).issue(
                args.name, args.scopes.split(",")
            )
        print(f"API key for '{key.name}' (scopes: {','.join(sorted(key.scopes))}):\n{raw}")
        print("Store it now: only its hash is kept.")


if __name__ == "__main__":
    main()
