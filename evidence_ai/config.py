from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_prefix="EVIDENCE_", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://evidence:evidence@postgres:5432/evidence"
    redis_url: str = "redis://redis:6379/0"
    qdrant_url: str = "http://qdrant:6333"
    qdrant_collection: str = "paper_chunks"
    data_dir: Path = Path("/data")
    mineru_command: str = "mineru-kit"
    mineru_backend: str = "standard"

    embedding_model: str = "intfloat/multilingual-e5-small"
    reranker_model: str = "BAAI/bge-reranker-base"
    embedding_device: str = "cpu"
    retrieval_limit: int = 30
    rerank_limit: int = 8
    refusal_threshold: float = 0.52

    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_seconds: int = 90

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    return Settings()
