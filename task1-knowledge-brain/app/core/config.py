"""Application settings loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration for the Knowledge Brain service."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service
    service_name: str = "knowledge-brain"
    service_version: str = "1.0.0"
    task1_port: int = 8001
    task1_db_path: str = "./data/knowledge_brain.db"
    cors_origins: list[str] = ["*"]

    # Anthropic Claude (Primary)
    anthropic_api_key: str = ""
    claude_default_model: str = "claude-sonnet-4-6"
    claude_fast_model: str = "claude-haiku-4-5"

    # Free OpenAI-compatible fallback (NVIDIA NIM / Groq / OpenRouter / Ollama)
    compat_api_key: str = ""
    compat_base_url: str = "https://integrate.api.nvidia.com/v1"
    compat_default_model: str = "minimaxai/minimax-m3.1-flash"
    compat_fast_model: str = "minimaxai/minimax-m3.1-flash"
    compat_vision_model: str = "moonshotai/kimi-k3.1-pro"

    # Embeddings
    embedding_provider: str = "local"  # local | openai | voyage
    openai_api_key: str = ""
    voyage_api_key: str = ""
    local_embedding_model: str = "BAAI/bge-small-en-v1.5"

    # Polite Crawler Safeguards
    crawl_concurrency: int = 2
    crawl_delay_seconds: float = 0.35
    crawl_timeout_seconds: float = 20.0
    crawl_max_retries: int = 3
    crawl_user_agent: str = "AI-Tech-Consultant-KB/1.0"
    auto_seed_pages: int = 0

    # Default Tenant (plug-and-play)
    default_tenant_id: str = "brilliant_directories"
    default_tenant_name: str = "Brilliant Directories"
    default_sitemap_url: str = "https://support.brilliantdirectories.com/support/sitemap.xml"
    default_article_prefix: str = "/support/solutions/articles/"

    # Retrieval & RAG
    retrieval_top_k: int = 6
    min_relevance_threshold: float = 0.24
    chunk_max_chars: int = 1600
    chunk_overlap_chars: int = 200

    @property
    def db_file(self) -> Path:
        """Resolved SQLite database path."""
        return Path(self.task1_db_path)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
