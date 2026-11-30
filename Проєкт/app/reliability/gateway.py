from __future__ import annotations

import random
import threading
import time
from datetime import datetime, timezone
from collections import deque
from typing import Callable

from app.core.config import Settings
from app.core.errors import AppError
from app.observability import log_event
from app.providers.base import LLMProvider, ProviderRequest, ProviderResponse

TEMPORARY_FAILURES = {"timeout", "unavailable", "provider_unavailable", "rate_limit", "connection_error", "provider_busy"}
BREAKER_FAILURES = TEMPORARY_FAILURES - {"provider_busy"}


class CircuitBreaker:
    """Thread-safe closed/open/half-open circuit breaker for one dependency."""

    def __init__(self, threshold: int = 3, window_seconds: float = 60.0, reset_seconds: float = 30.0):
        self.threshold = max(1, threshold)
        self.window_seconds = max(0.01, window_seconds)
        self.reset_seconds = max(0.01, reset_seconds)
        self._failures: deque[float] = deque()
        self._state = "closed"
        self._opened_at: float | None = None
        self._opened_at_iso: str | None = None
        self._half_open_probe = False
        self._lock = threading.RLock()

    def _prune(self, now: float) -> None:
        while self._failures and now - self._failures[0] > self.window_seconds:
            self._failures.popleft()

    def snapshot(self) -> dict:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            if self._state == "open" and self._opened_at is not None and now - self._opened_at >= self.reset_seconds:
                self._state = "half_open"
                self._half_open_probe = False
            return {
                "state": self._state,
                "failure_count": len(self._failures),
                "opened_at_monotonic": self._opened_at,
                "since": self._opened_at_iso,
                "retry_after": max(0, int(self.reset_seconds - (now - self._opened_at))) if self._state == "open" and self._opened_at is not None else None,
            }

    def acquire_permission(self) -> bool:
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            if self._state == "open":
                if self._opened_at is None or now - self._opened_at < self.reset_seconds:
                    return False
                self._state = "half_open"
                self._half_open_probe = False
            if self._state == "half_open":
                if self._half_open_probe:
                    return False
                self._half_open_probe = True
            return True

    def record_success(self) -> None:
        with self._lock:
            was_open = self._state != "closed"
            self._failures.clear()
            self._state = "closed"
            self._opened_at = None
            self._opened_at_iso = None
            self._half_open_probe = False
        if was_open:
            log_event(30, "circuit_breaker_closed", dependency="llm_provider", breaker="closed")

    def record_failure(self, kind: str) -> None:
        if kind not in BREAKER_FAILURES:
            self.release_probe()
            return
        now = time.monotonic()
        opened = False
        with self._lock:
            self._prune(now)
            self._failures.append(now)
            if self._state == "half_open" or len(self._failures) >= self.threshold:
                self._state = "open"
                self._opened_at = now
                self._opened_at_iso = datetime.now(timezone.utc).isoformat()
                self._half_open_probe = False
                opened = True
        if opened:
            log_event(30, "circuit_breaker_opened", dependency="llm_provider", breaker="open", failure_count=len(self._failures), kind=kind)

    def release_probe(self) -> None:
        with self._lock:
            if self._state == "half_open":
                # A non-availability failure (for example bad credentials) does not
                # prove an outage. Return to closed instead of leaving the probe stuck.
                self._state = "closed"
                self._opened_at = None
                self._opened_at_iso = None
                self._half_open_probe = False
                self._failures.clear()


class ProviderGateway:
    def __init__(
        self,
        provider: LLMProvider,
        settings: Settings,
        *,
        sleeper: Callable[[float], None] = time.sleep,
        random_value: Callable[[], float] = random.random,
    ):
        self.provider = provider
        self.settings = settings
        self.breaker = CircuitBreaker(
            threshold=settings.breaker_failure_threshold,
            window_seconds=settings.breaker_window_seconds,
            reset_seconds=settings.breaker_reset_seconds,
        )
        self._semaphore = threading.BoundedSemaphore(max(1, settings.provider_max_concurrent))
        self._sleep = sleeper
        self._random = random_value
        self._stats_lock = threading.Lock()
        self.total_attempts = 0

    def health(self) -> dict:
        snapshot = self.breaker.snapshot()
        return {
            "name": self.settings.provider,
            "model": self.settings.model,
            "breaker": snapshot["state"],
            "since": snapshot["since"],
            "failure_count": snapshot["failure_count"],
            "retry_after": snapshot["retry_after"],
        }

    def _pause(self, attempt: int, retry_after: int | None) -> float:
        exponential = min(
            self.settings.retry_max_seconds,
            self.settings.retry_base_seconds * (2 ** max(0, attempt - 1)),
        )
        jittered = exponential * (0.5 + self._random())
        return max(float(retry_after or 0), jittered)

    def generate(
        self,
        request: ProviderRequest,
        *,
        deadline: float | None = None,
        before_attempt: Callable[[], bool] | None = None,
    ) -> ProviderResponse:
        max_attempts = max(1, self.settings.provider_max_attempts)
        last_error: AppError | None = None

        if not self.breaker.acquire_permission():
            state = self.breaker.snapshot()
            retry_after = state.get("retry_after") or int(self.settings.breaker_reset_seconds)
            log_event(30, "provider_circuit_open", request_id=request.request_id, dependency="llm_provider", breaker="open", retry_after=retry_after)
            raise AppError(
                "provider_unavailable",
                "Сервіс генерації тимчасово недоступний. Спробуйте пізніше.",
                503,
                True,
                retry_after=retry_after,
            )

        for attempt in range(1, max_attempts + 1):
            now = time.monotonic()
            remaining = (deadline - now) if deadline is not None else self.settings.total_timeout_seconds
            if remaining <= 0:
                timeout_error = AppError("timeout", "Вичерпано загальний час очікування аналізу.", 504, True)
                self.breaker.record_failure(timeout_error.kind)
                raise timeout_error

            wait_budget = min(self.settings.semaphore_wait_seconds, remaining)
            acquired = self._semaphore.acquire(timeout=max(0.0, wait_budget))
            if not acquired:
                # The local concurrency gate is not evidence of provider outage.
                # Release a half-open probe instead of leaving the breaker stuck.
                self.breaker.release_probe()
                raise AppError("provider_busy", "Сервіс генерації зараз перевантажений. Спробуйте ще раз.", 503, True, retry_after=1)
            started = None
            try:
                remaining = (deadline - time.monotonic()) if deadline is not None else self.settings.total_timeout_seconds
                if remaining <= 0:
                    raise AppError("timeout", "Вичерпано загальний час очікування аналізу.", 504, True)
                attempt_timeout = min(float(self.settings.attempt_timeout_seconds), remaining)
                request.timeout_seconds = attempt_timeout
                started = time.perf_counter()
                if before_attempt is not None and not before_attempt():
                    raise AppError("budget", "Досягнуто денного ліміту запитів або витрат на генерацію.", 429, False)
                with self._stats_lock:
                    self.total_attempts += 1
                log_event(
                    20, "provider_attempt_started", request_id=request.request_id,
                    provider=self.settings.provider, model=request.model, attempt=attempt,
                    dependency="llm_provider", breaker=self.breaker.snapshot()["state"],
                    stage="model", prompt_version=request.prompt_version, schema_version=request.schema_version,
                )
                response = self.provider.generate(request)
                response.metadata["gateway_attempts"] = attempt
                duration_ms = int((time.perf_counter() - started) * 1000)
                self.breaker.record_success()
                log_event(
                    20, "provider_attempt_succeeded", request_id=request.request_id,
                    provider=response.provider_kind, model=response.model_name, attempt=attempt,
                    duration_ms=duration_ms, status="ok", kind="none", fallback=response.provider_kind not in {"main", "mock", "recorded"},
                    input_tokens=response.input_tokens, output_tokens=response.output_tokens, cost_usd=response.cost_usd,
                    prompt_version=request.prompt_version, schema_version=request.schema_version, stage="model",
                )
                return response
            except AppError as exc:
                last_error = exc
                self.breaker.record_failure(exc.kind)
                duration_ms = int((time.perf_counter() - started) * 1000) if started is not None else 0
                log_event(
                    30 if exc.retryable else 40, "provider_attempt_failed", request_id=request.request_id,
                    provider=self.settings.provider, model=request.model, attempt=attempt,
                    duration_ms=duration_ms, status=exc.status_code, kind=exc.kind,
                    retry_after=exc.retry_after, dependency="llm_provider", stage="model",
                    prompt_version=request.prompt_version, schema_version=request.schema_version,
                )
            except Exception as exc:
                last_error = AppError("unavailable", "Сервіс генерації тимчасово недоступний.", 503, True)
                self.breaker.record_failure("unavailable")
                log_event(40, "provider_attempt_failed", request_id=request.request_id, provider=self.settings.provider, model=request.model, attempt=attempt, status=503, kind="unavailable", exception_type=type(exc).__name__)
            finally:
                self._semaphore.release()

            assert last_error is not None
            can_retry = (
                last_error.retryable
                and last_error.kind in TEMPORARY_FAILURES
                and attempt < max_attempts
                and self.breaker.snapshot()["state"] != "open"
            )
            if not can_retry:
                raise last_error
            pause = self._pause(attempt, last_error.retry_after)
            remaining = (deadline - time.monotonic()) if deadline is not None else self.settings.total_timeout_seconds
            if remaining <= pause + 0.05:
                raise last_error
            log_event(30, "provider_retry_scheduled", request_id=request.request_id, provider=self.settings.provider, model=request.model, attempt=attempt, kind=last_error.kind, retry_after=last_error.retry_after)
            self._sleep(pause)

        assert last_error is not None
        raise last_error


class SlidingWindowRateLimiter:
    """Small process-local per-client limiter for the document analysis endpoint."""

    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def check(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            events = self._events.setdefault(client_key, deque())
            while events and now - events[0] >= self.window_seconds:
                events.popleft()
            if len(events) >= self.max_requests:
                retry_after = max(1, int(self.window_seconds - (now - events[0])))
                raise AppError("client_rate_limit", "Забагато запитів за короткий час. Зачекайте й повторіть дію.", 429, False, retry_after=retry_after)
            events.append(now)
