from __future__ import annotations

import ast
import json
import logging
import time
from pathlib import Path
from dataclasses import replace

import pytest

from app.core.config import settings
from app.core.errors import AppError, ERROR_CONTRACTS
from app.observability import AllowlistedJsonFormatter
from app.providers.base import ProviderRequest, ProviderResponse
from app.providers.gemini import GeminiProvider
from app.reliability.cache import PageExtractionCache
from app.reliability.gateway import CircuitBreaker, ProviderGateway, SlidingWindowRateLimiter


class SuccessfulResponse:
    def generate(self, request):
        return ProviderResponse(
            content='{"ok":true}', model_name="test-model", provider_kind="main",
            input_tokens=10, output_tokens=5, latency_ms=12, cost_usd=0.001,
        )


class FlakyProvider:
    def __init__(self, first_error: str = "timeout"):
        self.calls = 0
        self.first_error = first_error

    def generate(self, request):
        self.calls += 1
        if self.calls == 1:
            if self.first_error == "rate_limit":
                raise AppError("rate_limit", "rate limited", 429, True, retry_after=1)
            raise AppError(self.first_error, "temporary failure", 504, True)
        return SuccessfulResponse().generate(request)


def _settings(**changes):
    defaults = dict(
        provider="mock",
        provider_max_attempts=2,
        attempt_timeout_seconds=1.0,
        total_timeout_seconds=5.0,
        retry_base_seconds=0.1,
        retry_max_seconds=0.1,
        breaker_failure_threshold=3,
        breaker_window_seconds=60,
        breaker_reset_seconds=30,
        provider_max_concurrent=1,
        semaphore_wait_seconds=0.1,
    )
    defaults.update(changes)
    return replace(settings, **defaults)


def test_gateway_retries_only_transient_failure_and_records_second_attempt():
    provider = FlakyProvider("timeout")
    sleeps = []
    gateway = ProviderGateway(provider, _settings(), sleeper=sleeps.append, random_value=lambda: 0)
    response = gateway.generate(SuccessfulResponseRequest())
    assert response.model_name == "test-model"
    assert provider.calls == 2
    assert len(sleeps) == 1
    assert gateway.total_attempts == 2
    assert gateway.health()["breaker"] == "closed"


def SuccessfulResponseRequest():
    # A tiny duck-typed request is enough for the gateway unit tests.
    class Request:
        request_id = "req_pr18_gateway"
        model = "test-model"
        timeout_seconds = None
        prompt_version = "summarize-v1"
        schema_version = "summary-v1"
    return Request()


def test_gateway_does_not_retry_authentication_or_bad_request_errors():
    class AuthFailure:
        calls = 0
        def generate(self, request):
            self.calls += 1
            raise AppError("auth", "bad credentials", 503, False)

    provider = AuthFailure()
    gateway = ProviderGateway(provider, _settings(), sleeper=lambda _: None)
    with pytest.raises(AppError) as caught:
        gateway.generate(SuccessfulResponseRequest())
    assert caught.value.kind == "auth"
    assert provider.calls == 1
    assert gateway.health()["breaker"] == "closed"


def test_gateway_honours_retry_after_and_shared_deadline():
    provider = FlakyProvider("rate_limit")
    sleeps = []
    gateway = ProviderGateway(
        provider,
        _settings(total_timeout_seconds=0.2, retry_base_seconds=0.01, retry_max_seconds=0.01),
        sleeper=sleeps.append,
        random_value=lambda: 0,
    )
    with pytest.raises(AppError) as caught:
        gateway.generate(SuccessfulResponseRequest(), deadline=time.monotonic() + 0.2)
    assert caught.value.kind == "rate_limit"
    assert provider.calls == 1
    assert sleeps == []


def test_circuit_breaker_opens_then_allows_one_half_open_probe():
    breaker = CircuitBreaker(threshold=1, window_seconds=10, reset_seconds=0.02)
    breaker.record_failure("timeout")
    assert breaker.snapshot()["state"] == "open"
    assert breaker.acquire_permission() is False
    time.sleep(0.03)
    assert breaker.acquire_permission() is True
    assert breaker.acquire_permission() is False
    breaker.record_success()
    assert breaker.snapshot()["state"] == "closed"
    assert breaker.snapshot()["failure_count"] == 0


def test_circuit_breaker_ignores_auth_and_invalid_output():
    breaker = CircuitBreaker(threshold=1)
    breaker.record_failure("auth")
    breaker.record_failure("invalid_output")
    assert breaker.snapshot()["state"] == "closed"
    assert breaker.snapshot()["failure_count"] == 0


def test_sliding_window_rate_limit_returns_retry_after():
    limiter = SlidingWindowRateLimiter(max_requests=1, window_seconds=60)
    limiter.check("127.0.0.1")
    with pytest.raises(AppError) as caught:
        limiter.check("127.0.0.1")
    assert caught.value.kind == "client_rate_limit"
    assert caught.value.status_code == 429
    assert caught.value.retry_after >= 1


def test_extraction_cache_keys_content_and_owner_and_returns_copies():
    cache = PageExtractionCache(ttl_seconds=10, max_entries=2)
    key_a = cache.make_key(b"same bytes", ".txt", max_pages=30, max_text_chars=60000, cache_owner="owner-a")
    key_b = cache.make_key(b"same bytes", ".txt", max_pages=30, max_text_chars=60000, cache_owner="owner-b")
    key_changed = cache.make_key(b"changed", ".txt", max_pages=30, max_text_chars=60000, cache_owner="owner-a")
    assert key_a != key_b != key_changed
    value = ([{"page": 1, "text": "safe fixture"}], 1)
    cache.set(key_a, value)
    returned = cache.get(key_a)
    returned[0][0]["text"] = "mutated"
    assert cache.get(key_a)[0][0]["text"] == "safe fixture"
    assert cache.stats()["cache_hits"] == 2


def test_extraction_cache_expires_entries():
    cache = PageExtractionCache(ttl_seconds=0.01, max_entries=2)
    cache.set("key", {"text": "fixture"})
    time.sleep(0.02)
    assert cache.get("key") is None
    assert cache.stats()["cache_entries"] == 0


def test_structured_log_formatter_drops_unapproved_fields_and_message_text():
    record = logging.makeLogRecord({
        "msg": "this raw message must not appear",
        "levelname": "INFO",
        "event_name": "provider_attempt_succeeded",
        "event_fields": {
            "request_id": "req-safe",
            "stage": "model",
            "duration_ms": 123,
            "prompt": "PRIVATE PROMPT",
            "api_key": "sk-test-secret",
            "document_text": "PRIVATE DOCUMENT",
        },
    })
    rendered = AllowlistedJsonFormatter().format(record)
    data = json.loads(rendered)
    assert data["request_id"] == "req-safe"
    assert data["duration_ms"] == 123
    assert "PRIVATE" not in rendered
    assert "sk-test-secret" not in rendered
    assert "raw message" not in rendered


def test_app_health_exposes_breaker_without_provider_call(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.providers.mock import MockProvider

    cfg = _settings(
        database_path=tmp_path / "health.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        log_dir=tmp_path / "logs",
        breaker_failure_threshold=1,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    app.state.provider_gateway.breaker.record_failure("timeout")
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["provider_health"]["breaker"] == "open"
    assert response.json()["provider_health"]["since"]
    assert response.json()["status"] == "degraded"


def test_ai_switch_off_rejects_analysis_before_job_creation(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.providers.mock import MockProvider

    cfg = _settings(
        database_path=tmp_path / "disabled.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        log_dir=tmp_path / "logs",
        ai_enabled=False,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    with TestClient(app) as client:
        response = client.post("/api/v1/documents/analyze", files={"file": ("sample.txt", b"Enough text for a check. " * 20, "text/plain")})
        history = client.get("/api/v1/history")
    assert response.status_code == 503
    assert response.json()["error"]["kind"] == "ai_disabled"
    assert history.json() == []


def test_per_client_rate_limit_returns_retry_after_header(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.providers.mock import MockProvider

    cfg = _settings(
        database_path=tmp_path / "limited.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        log_dir=tmp_path / "logs",
        client_rate_limit_requests=1,
        client_rate_limit_window_seconds=60,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    payload = ("Текст документа для перевірки обмеження частоти. " * 20).encode("utf-8")
    with TestClient(app) as client:
        first = client.post("/api/v1/documents/analyze", files={"file": ("sample.txt", payload, "text/plain")})
        second = client.post("/api/v1/documents/analyze", files={"file": ("sample.txt", payload, "text/plain")})
        retry = client.post(f"/api/v1/jobs/{first.json()['job_id']}/retry")
    assert first.status_code == 202
    assert second.status_code == 429
    assert second.json()["error"]["kind"] == "client_rate_limit"
    assert second.headers.get("Retry-After")
    assert retry.status_code == 429
    assert retry.json()["error"]["kind"] == "client_rate_limit"


def test_same_document_reuses_extraction_cache_and_user_retry_bypasses_it(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app.providers.mock import MockProvider

    cfg = _settings(
        database_path=tmp_path / "cache.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        log_dir=tmp_path / "logs",
        client_rate_limit_requests=10,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    payload = ("Повторне вилучення одного і того самого тексту документа. " * 20).encode("utf-8")
    with TestClient(app) as client:
        first = client.post("/api/v1/documents/analyze", files={"file": ("same.txt", payload, "text/plain")}).json()
        second = client.post("/api/v1/documents/analyze", files={"file": ("same.txt", payload, "text/plain")}).json()
        stats_after_second = client.get("/health").json()["extraction_cache"]
        retry = client.post(f"/api/v1/jobs/{second['job_id']}/retry")
        stats_after_retry = client.get("/health").json()["extraction_cache"]
    assert first["job_id"] != second["job_id"]
    assert stats_after_second["cache_hits"] >= 1
    assert retry.status_code == 202
    assert stats_after_retry["cache_hits"] == stats_after_second["cache_hits"]


def test_error_catalogue_covers_every_literal_app_error_kind():
    project_root = Path(__file__).resolve().parents[1]
    discovered = set()
    for source_path in (project_root / "app").rglob("*.py"):
        tree = ast.parse(source_path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            is_app_error = (isinstance(function, ast.Name) and function.id == "AppError") or (
                isinstance(function, ast.Attribute) and function.attr == "AppError"
            )
            if is_app_error and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                discovered.add(node.args[0].value)
    assert discovered <= set(ERROR_CONTRACTS), sorted(discovered - set(ERROR_CONTRACTS))
    assert ERROR_CONTRACTS["rate_limit"]["status"] == 429
    assert ERROR_CONTRACTS["client_rate_limit"]["retryable"] is False
    assert ERROR_CONTRACTS["invalid_output"]["retryable"] is False


def test_half_open_probe_is_released_when_local_semaphore_is_busy():
    gateway = ProviderGateway(SuccessfulResponse(), _settings(
        breaker_failure_threshold=1, breaker_reset_seconds=0.01, semaphore_wait_seconds=0.01
    ), sleeper=lambda _: None)
    gateway.breaker.record_failure("timeout")
    time.sleep(0.02)
    assert gateway._semaphore.acquire(blocking=False)
    try:
        with pytest.raises(AppError) as caught:
            gateway.generate(SuccessfulResponseRequest())
        assert caught.value.kind == "provider_busy"
        assert gateway.breaker.snapshot()["state"] == "closed"
    finally:
        gateway._semaphore.release()


def test_embeddings_failure_degrades_to_bm25(monkeypatch):
    import app.retrieval.search as search

    monkeypatch.setattr(search, "_semantic_scores", lambda query, chunks, model_name: None)
    chunks = [
        {"chunk_id": "c1", "text": "Надійність системи та керування помилками"},
        {"chunk_id": "c2", "text": "Кешування даних і час відповіді"},
    ]
    selected, manifest = search.hybrid_search(
        "надійність системи", chunks, top_k=2, enable_embeddings=True
    )
    assert selected
    assert manifest["method"] == "bm25"
    assert manifest["warning"]
    assert manifest["semantic_enabled"] is False


def test_gemini_attempt_wall_clock_timeout_cancels_http_request(monkeypatch):
    import asyncio

    state = {"cancelled": False}

    class SlowAsyncClient:
        def __init__(self, **kwargs):
            self.timeout = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, *args, **kwargs):
            try:
                await asyncio.sleep(0.08)
            finally:
                state["cancelled"] = True

    monkeypatch.setattr("app.providers.gemini.httpx.AsyncClient", SlowAsyncClient)
    cfg = _settings(api_key="test-key", base_url="https://example.test/v1/", attempt_timeout_seconds=0.01,
                    connect_timeout_seconds=0.01, stream_idle_timeout_seconds=0.2)
    request = ProviderRequest(
        messages=[{"role": "user", "content": "test"}], model="test-model", temperature=0.0,
        max_output_tokens=10, response_schema={}, response_mode="json_object", request_id="req_timeout",
        chunks=[], filename="sample.txt", detail_level="short", timeout_seconds=0.01,
    )
    with pytest.raises(AppError) as caught:
        GeminiProvider(cfg).generate(request)
    assert caught.value.kind == "timeout"
    assert state["cancelled"] is True


def test_worker_interruption_preserves_request_id(tmp_path):
    from datetime import datetime, timezone
    from app.repositories.sqlite import Database

    db = Database(tmp_path / "worker.db")
    now = datetime.now(timezone.utc).isoformat()
    db.create_document({
        "document_id": "doc_worker", "original_name": "sample.txt", "stored_path": str(tmp_path / "sample.txt"),
        "extension": ".txt", "size_bytes": 10, "created_at": now,
    })
    db.create_job({
        "job_id": "job_worker", "document_id": "doc_worker", "status": "processing", "stage": "model",
        "progress": 50, "request_id": "req_worker_preserved", "detail_level": "standard",
        "created_at": now, "updated_at": now,
    })
    assert db.recover_interrupted_jobs() == 1
    job = db.get_job("job_worker")
    assert job["status"] == "failed"
    assert job["error"]["kind"] == "worker_interrupted"
    assert job["error"]["request_id"] == "req_worker_preserved"
