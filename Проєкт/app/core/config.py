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


_DEFAULT_DATA_DIR = Path(os.getenv("DATA_DIR", str(PROJECT_ROOT / "storage")))


@dataclass(frozen=True)
class Settings:
    app_env: str = os.getenv("APP_ENV", "development").strip().lower()
    data_dir: Path = _DEFAULT_DATA_DIR
    database_path: Path = Path(os.getenv("DATABASE_PATH", str(_DEFAULT_DATA_DIR / "app.db")))
    storage_dir: Path = Path(os.getenv("STORAGE_DIR", str(_DEFAULT_DATA_DIR / "uploads")))
    provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()
    model: str = os.getenv("LLM_MODEL", "gemini-3.8-flash")
    base_url: str = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    api_key: str = os.getenv("LLM_API_KEY", "")
    demo_token: str = os.getenv("DEMO_TOKEN", "")
    cors_allowed_origins: str = os.getenv("CORS_ALLOWED_ORIGINS", "")
    host: str = os.getenv(
        "HOST",
        "0.0.0.0" if os.getenv("APP_ENV", "development").strip().lower() == "production" else "127.0.0.1",
    )
    port: int = _int("PORT", 8000)
    app_commit: str = os.getenv("APP_COMMIT", os.getenv("RENDER_GIT_COMMIT", "unknown"))
    judge_model: str = os.getenv("JUDGE_MODEL", "")
    # PR18: values are derived from the live PR15 measurement sample (14 calls, p95=3.285 s).
    timeout_seconds: int = _int("LLM_TIMEOUT_SECONDS", 20)
    attempt_timeout_seconds: float = _float("LLM_ATTEMPT_TIMEOUT_SECONDS", 20.0)
    stream_idle_timeout_seconds: float = _float("LLM_STREAM_IDLE_TIMEOUT_SECONDS", 30.0)
    total_timeout_seconds: float = _float("LLM_TOTAL_TIMEOUT_SECONDS", 45.0)
    connect_timeout_seconds: float = _float("LLM_CONNECT_TIMEOUT_SECONDS", 3.0)
    provider_max_attempts: int = _int("LLM_PROVIDER_MAX_ATTEMPTS", 2)
    retry_base_seconds: float = _float("LLM_RETRY_BASE_SECONDS", 0.25)
    retry_max_seconds: float = _float("LLM_RETRY_MAX_SECONDS", 0.8)
    provider_max_concurrent: int = _int("LLM_MAX_CONCURRENT", 2)
    semaphore_wait_seconds: float = _float("LLM_SEMAPHORE_WAIT_SECONDS", 1.0)
    breaker_failure_threshold: int = _int("BREAKER_FAILURE_THRESHOLD", 3)
    breaker_window_seconds: float = _float("BREAKER_WINDOW_SECONDS", 60.0)
    breaker_reset_seconds: float = _float("BREAKER_RESET_SECONDS", 30.0)
    client_rate_limit_requests: int = _int("CLIENT_RATE_LIMIT_REQUESTS", 30)
    client_rate_limit_window_seconds: int = _int("CLIENT_RATE_LIMIT_WINDOW_SECONDS", 60)
    ai_enabled: bool = _bool("AI_ENABLED", True)
    extraction_cache_ttl_seconds: int = _int("EXTRACTION_CACHE_TTL_SECONDS", 900)
    extraction_cache_max_entries: int = _int("EXTRACTION_CACHE_MAX_ENTRIES", 32)
    log_dir: Path = Path(os.getenv("LOG_DIR", str(_DEFAULT_DATA_DIR / "logs")))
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

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def auth_enabled(self) -> bool:
        return bool(self.demo_token.strip())

    @property
    def cors_origins(self) -> list[str]:
        return [item.strip() for item in self.cors_allowed_origins.split(",") if item.strip()]

    def validate(self) -> None:
        """Fail fast on unsafe or incomplete deployment configuration."""
        if self.app_env not in {"development", "test", "production"}:
            raise ValueError("APP_ENV має бути development, test або production.")
        if self.provider not in {"mock", "gemini", "recorded"}:
            raise ValueError("LLM_PROVIDER має бути mock, gemini або recorded.")
        if self.port < 1 or self.port > 65535:
            raise ValueError("PORT має бути числом від 1 до 65535.")
        if self.max_upload_mb < 1 or self.max_pages < 1 or self.max_text_chars < 1:
            raise ValueError("MAX_UPLOAD_MB, MAX_PAGES і MAX_TEXT_CHARS мають бути додатними.")
        if self.chunk_size < 1 or self.chunk_overlap < 0 or self.chunk_overlap >= self.chunk_size:
            raise ValueError("CHUNK_OVERLAP має бути невід'ємним і меншим за CHUNK_SIZE.")
        if self.budget_daily_requests < 0 or self.budget_daily_usd < 0:
            raise ValueError("Денні ліміти бюджету не можуть бути від'ємними.")
        for origin in self.cors_origins:
            if origin == "*":
                raise ValueError("CORS_ALLOWED_ORIGINS не може містити wildcard '*'.")
            if not (origin.startswith("https://") or origin.startswith("http://localhost") or origin.startswith("http://127.0.0.1")):
                raise ValueError("CORS origin має використовувати HTTPS або localhost для розробки.")
        if self.is_production:
            if self.host not in {"0.0.0.0", "::"}:
                raise ValueError("У production HOST має бути 0.0.0.0 (або ::), щоб платформа могла приймати запити.")
            if not self.demo_token.strip():
                raise ValueError("Для APP_ENV=production обов'язково задайте DEMO_TOKEN.")
            if len(self.demo_token) < 16:
                raise ValueError("DEMO_TOKEN у production має містити щонайменше 16 символів.")
            if self.provider == "gemini" and not self.api_key.strip():
                raise ValueError("Для LLM_PROVIDER=gemini у production обов'язково задайте LLM_API_KEY.")
            if self.provider == "gemini" and self.ai_enabled:
                if self.budget_daily_requests < 1 or self.budget_daily_usd <= 0:
                    raise ValueError("Для увімкненого Gemini у production задайте додатні BUDGET_DAILY_REQUESTS і BUDGET_DAILY_USD.")
                if self.input_price_per_million <= 0 or self.output_price_per_million <= 0:
                    raise ValueError(
                        "Для контролю вартості Gemini задайте INPUT_PRICE_PER_MILLION і "
                        "OUTPUT_PRICE_PER_MILLION відповідно до тарифу обраної моделі."
                    )
            if self.provider == "recorded" and self.record_mode == "passthrough" and not self.api_key.strip():
                raise ValueError("Для RECORDED passthrough обов'язково задайте LLM_API_KEY.")

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.storage_dir.mkdir(parents=True, exist_ok=True)
        self.recordings_dir.mkdir(parents=True, exist_ok=True)
        if not self.is_production:
            self.log_dir.mkdir(parents=True, exist_ok=True)

# One immutable settings snapshot shared by the application entry points.
settings = Settings()
