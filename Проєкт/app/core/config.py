from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", "development")
    database_path: Path = Path(os.getenv("DATABASE_PATH", str(PROJECT_ROOT / "storage" / "app.db")))
    storage_dir: Path = Path(os.getenv("STORAGE_DIR", str(PROJECT_ROOT / "storage" / "uploads")))
    provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    model: str = os.getenv("LLM_MODEL", "gemini-3.8-flash")
    base_url: str = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    api_key: str = os.getenv("LLM_API_KEY", "")
    timeout_seconds: int = _int("LLM_TIMEOUT_SECONDS", 45)
    response_mode: str = os.getenv("LLM_RESPONSE_MODE", "json_schema").strip().lower()
    temperature: float = _float("LLM_TEMPERATURE", 0.2)
    max_output_tokens: int = _int("LLM_MAX_OUTPUT_TOKENS", 3500)
    max_upload_mb: int = _int("MAX_UPLOAD_MB", 20)
    max_pages: int = _int("MAX_PAGES", 30)
    max_text_chars: int = _int("MAX_TEXT_CHARS", 60000)
    chunk_size: int = _int("CHUNK_SIZE", 600)
    chunk_overlap: int = _int("CHUNK_OVERLAP", 100)
    retrieval_top_k: int = _int("RETRIEVAL_TOP_K", 5)
    context_max_tokens: int = _int("CONTEXT_MAX_TOKENS", 12000)
    context_output_reserve_tokens: int = _int("CONTEXT_OUTPUT_RESERVE_TOKENS", 4000)
    context_metadata_max_tokens: int = _int("CONTEXT_METADATA_MAX_TOKENS", 160)
    context_per_chunk_tokens: int = _int("CONTEXT_PER_CHUNK_TOKENS", 900)
    enable_embeddings: bool = _bool("ENABLE_EMBEDDINGS", False)
    embedding_model: str = os.getenv("EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
    budget_daily_requests: int = _int("BUDGET_DAILY_REQUESTS", 25)
    budget_daily_usd: float = _float("BUDGET_DAILY_USD", 1.0)
    input_price_per_million: float = _float("INPUT_PRICE_PER_MILLION", 0.0)
    output_price_per_million: float = _float("OUTPUT_PRICE_PER_MILLION", 0.0)
    record_mode: str = os.getenv("RECORD_MODE", "replay").strip().lower()
    recordings_dir: Path = Path(os.getenv("RECORDINGS_DIR", str(PROJECT_ROOT / "tests" / "recordings" / "document-summary")))

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.recordings_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
