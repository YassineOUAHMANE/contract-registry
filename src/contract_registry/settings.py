from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from contract_registry.domain.compatibility import CompatibilityMode


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="REGISTRY_", env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./registry.db"
    default_compatibility: CompatibilityMode = CompatibilityMode.BACKWARD
    auth_enabled: bool = True
    log_level: str = "INFO"
    max_records_per_validation: int = 10_000


@lru_cache
def get_settings() -> Settings:
    return Settings()
