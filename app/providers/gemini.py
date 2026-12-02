from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

import httpx

from app.core.config import Settings
from app.core.errors import AppError
from app.providers.base import ProviderRequest, ProviderResponse


class GeminiProvider:
    """Gemini through Google's OpenAI-compatible Chat Completions endpoint."""

    def __init__(self, settings: Settings):
        self.settings = settings

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        if not self.settings.api_key.strip():
            raise AppError("auth", "Не налаштовано LLM_API_KEY. Додайте ключ у локальний файл .env.", 503, False)
        url = self.settings.base_url.rstrip("/") + "/chat/completions"
        body: dict = {
            "model": request.model,
            "messages": request.messages,
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
        }
        if request.response_mode == "json_schema":
            body["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "document_summary", "strict": True, "schema": request.response_schema},
            }
        else:
            body["response_format"] = {"type": "json_object"}
        started = time.perf_counter()
        try:
            attempt_timeout = float(request.timeout_seconds or self.settings.attempt_timeout_seconds)
            timeout = httpx.Timeout(
                connect=min(self.settings.connect_timeout_seconds, attempt_timeout),
                read=max(0.1, self.settings.stream_idle_timeout_seconds),
                write=min(attempt_timeout, self.settings.stream_idle_timeout_seconds),
                pool=min(self.settings.connect_timeout_seconds, attempt_timeout),
            )
            # HTTPX timeouts limit individual network operations. asyncio.timeout
            # additionally cancels the in-flight HTTP request at the attempt-wide
            # wall-clock deadline; no orphaned request continues after a timeout.
            async def send_request():
                async with httpx.AsyncClient(timeout=timeout) as client:
                    return await client.post(
                        url,
                        headers={"Authorization": f"Bearer {self.settings.api_key}", "Content-Type": "application/json"},
                        json=body,
                    )

            # HTTPX does not retry requests implicitly; ProviderGateway owns the
            # only retry loop so each attempt is visible in the JSONL journal.
            async def bounded_request():
                async with asyncio.timeout(attempt_timeout):
                    return await send_request()

            response = asyncio.run(bounded_request())
            if response.status_code >= 400:
                self._raise_http_error(
                    response.status_code,
                    response.headers.get("Retry-After"),
                    response.text,
                )
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise AppError("timeout", "Модель не відповіла в межах установленого часу. Спробуйте повторити запит.", 504, True) from exc
        except httpx.RequestError as exc:
            raise AppError("unavailable", "Не вдалося з’єднатися із сервісом генерації. Перевірте мережу й повторіть запит.", 503, True) from exc
        except AppError:
            raise
        except Exception as exc:
            raise AppError("provider_unavailable", "Сервіс генерації повернув некоректну відповідь.", 502, True) from exc
        try:
            data = response.json()
        except (ValueError, TypeError) as exc:
            raise AppError("invalid_output", "Сервіс генерації повернув відповідь у невідомому форматі.", 502, False) from exc
        try:
            content = data["choices"][0]["message"]["content"]
            if isinstance(content, list):
                content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
            if not isinstance(content, str) or not content.strip():
                raise ValueError("empty completion")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise AppError("invalid_output", "Модель не повернула структурований конспект. Перевірте документ або запустіть нове завдання.", 502, False) from exc
        usage = data.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or usage.get("output_tokens") or 0)
        elapsed = int((time.perf_counter() - started) * 1000)
        cost = (input_tokens / 1_000_000) * self.settings.input_price_per_million + (output_tokens / 1_000_000) * self.settings.output_price_per_million
        return ProviderResponse(
            content=content,
            model_name=str(data.get("model") or request.model),
            provider_kind="main",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            latency_ms=elapsed,
            cost_usd=cost,
            provider_request_id=str(data.get("id") or uuid.uuid4()),
            metadata={"response_mode": request.response_mode},
        )


    @staticmethod
    def _raise_http_error(
        status: int,
        retry_after_header: str | None = None,
        response_text: str = "",
    ) -> None:
        if status == 400:
            print(
                "\n========== GEMINI API ERROR ==========\n"
                f"HTTP status: {status}\n"
                f"Response: {response_text[:4000]}\n"
                "======================================\n"
            )
            raise AppError(
                "bad_request",
                "Сервіс генерації відхилив формат запиту.",
                502,
                False,
            )

        if status in (401, 403):
            raise AppError(
                "auth",
                "Сервіс генерації відхилив ключ доступу.",
                503,
                False,
            )

        if status == 429:
            raise AppError(
                "rate_limit",
                "Досягнуто обмеження запитів.",
                429,
                True,
            )

        if status in (408, 504):
            raise AppError(
                "timeout",
                "Сервіс генерації не відповів вчасно.",
                504,
                True,
            )

        if status >= 500:
            raise AppError(
                "unavailable",
                "Сервіс генерації тимчасово недоступний.",
                503,
                True,
            )

        raise AppError(
            "provider_error",
            "Не вдалося виконати запит до сервісу генерації.",
            502,
            False,
        )
