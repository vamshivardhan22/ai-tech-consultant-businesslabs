"""Runtime configuration for Task 3: Meeting to Scope of Work."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_name: str = "meeting-to-scope"
    service_version: str = "1.0.0"
    task3_port: int = 8003
    task3_db_path: str = "./data/meeting_scope.db"
    task1_api_url: str = "http://localhost:8001"
    cors_origins: list[str] = ["*"]

    anthropic_api_key: str = ""
    claude_default_model: str = "claude-sonnet-4-6"
    claude_fast_model: str = "claude-haiku-4-5"

    compat_api_key: str = ""
    compat_base_url: str = "https://integrate.api.nvidia.com/v1"
    compat_default_model: str = "minimaxai/minimax-m3.1-flash"
    compat_fast_model: str = "minimaxai/minimax-m3.1-flash"

    default_hourly_rate: float = 100.0
    default_currency: str = "USD"
    default_tax_percent: float = 0.0
    transcript_chunk_chars: int = 8500
    transcript_chunk_overlap: int = 750

    @property
    def db_file(self) -> Path:
        return Path(self.task3_db_path)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
