from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import Settings
from app.core.errors import AppError
from app.providers.base import ProviderRequest, ProviderResponse
from app.providers.gemini import GeminiProvider


class RecordedProvider:
    """Replay deterministic cassettes or record a live response using a content hash."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.live = GeminiProvider(settings)

    def cassette_key(self, request: ProviderRequest) -> str:
        payload = {
            "model": request.model,
            "messages": request.messages,
            "temperature": request.temperature,
            "max_output_tokens": request.max_output_tokens,
            "response_mode": request.response_mode,
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        key = self.cassette_key(request)
        path = self.settings.recordings_dir / f"{key}.json"
        mode = self.settings.record_mode
        if mode == "replay":
            if not path.exists():
                raise AppError("recorded_not_found", "Для цього запиту немає записаної відповіді. Використайте MOCK або один раз виконайте запис із безпечним тестовим документом.", 503, False)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return ProviderResponse(
                    content=data["content"], model_name=data.get("model_name", request.model), provider_kind="recorded",
                    input_tokens=int(data.get("input_tokens", 0)), output_tokens=int(data.get("output_tokens", 0)),
                    latency_ms=int(data.get("latency_ms", 0)), cost_usd=float(data.get("cost_usd", 0.0)),
                    provider_request_id=data.get("provider_request_id"), metadata={"cassette_key": key},
                )
            except Exception as exc:
                raise AppError("recording_invalid", "Записана відповідь пошкоджена або має неправильний формат.", 500, False) from exc
        response = self.live.generate(request)
        if mode == "record":
            self.settings.recordings_dir.mkdir(parents=True, exist_ok=True)
            payload: dict[str, Any] = {
                "cassette_key": key,
                "model_name": response.model_name,
                "content": response.content,
                "input_tokens": response.input_tokens,
                "output_tokens": response.output_tokens,
                "latency_ms": response.latency_ms,
                "cost_usd": response.cost_usd,
                "provider_request_id": response.provider_request_id,
                "recorded_at": datetime.now(timezone.utc).isoformat(),
                "notice": "Перевірте відповідь на персональні дані перед додаванням до репозиторію.",
            }
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        response.provider_kind = "recorded"
        response.metadata["cassette_key"] = key
        response.metadata["record_mode"] = mode
        return response
