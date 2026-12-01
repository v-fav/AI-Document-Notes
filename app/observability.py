from __future__ import annotations

import contextvars
import json
import logging
import re
import sys
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

REQUEST_ID = contextvars.ContextVar("request_id", default=None)

# Only these explicitly approved fields can enter the application log.
_ALLOWED_FIELDS = {
    "request_id", "job_id", "stage", "provider", "model", "prompt_version", "schema_version",
    "attempt", "duration_ms", "ttft_ms", "status", "kind", "cached",
    "fallback", "input_tokens", "output_tokens", "cost_usd", "dependency",
    "breaker", "retry_after", "calls_today", "failure_count", "cache_key_prefix",
    "cache_entries", "cache_hits", "cache_misses", "total_attempts", "exception_type",
    "commit", "principal_hash",
}
_SAFE_ID = re.compile(r"[^A-Za-z0-9_.:-]")


class AllowlistedJsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        fields = getattr(record, "event_fields", {})
        if not isinstance(fields, dict):
            fields = {}
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": getattr(record, "event_name", "application_event"),
        }
        for key in _ALLOWED_FIELDS:
            if key not in fields:
                continue
            value = fields[key]
            if key in {
                "request_id", "job_id", "stage", "provider", "model", "prompt_version", "schema_version",
                "kind", "dependency", "breaker", "status", "exception_type", "commit", "principal_hash",
            }:
                value = _SAFE_ID.sub("_", str(value))[:160]
            if isinstance(value, (str, int, float, bool)) or value is None:
                payload[key] = value
        request_id = REQUEST_ID.get()
        if request_id and "request_id" not in payload:
            payload["request_id"] = _SAFE_ID.sub("_", str(request_id))[:64]
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging(log_dir: Path, *, production: bool = False) -> None:
    """Use stdout in production; keep a rotating local file only in development."""
    logger = logging.getLogger("ai_document_notes")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if getattr(logger, "_pr18_configured", False):
        # create_app may be constructed several times by tests. Do not add duplicate handlers.
        return
    formatter = AllowlistedJsonFormatter()
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    if not production:
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "app.jsonl", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    logger._pr18_configured = True  # type: ignore[attr-defined]


def log_event(level: int, event: str, **fields: Any) -> None:
    # Silently discard fields not on the allow-list. Never pass documents, prompts,
    # provider response bodies, filenames, API keys, or personal data here.
    safe_fields = {key: value for key, value in fields.items() if key in _ALLOWED_FIELDS}
    logging.getLogger("ai_document_notes").log(
        level, event, extra={"event_name": event, "event_fields": safe_fields}
    )
