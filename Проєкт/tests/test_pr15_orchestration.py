from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from app.core.config import settings
from app.providers.base import ProviderRequest, ProviderResponse
from app.repositories.sqlite import Database
from app.services.analysis import AnalysisService


class SequenceProvider:
    def __init__(self, invalid_attempts: int = 1):
        self.invalid_attempts = invalid_attempts
        self.calls = 0

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        self.calls += 1
        if self.calls <= self.invalid_attempts:
            content = '{"private_raw_model_response":"must never be saved"}'
        else:
            ref = request.chunks[0]["chunk_id"]
            content = json.dumps({
                "title": "Навчальний конспект",
                "short_summary": "Короткий огляд підтвердженого матеріалу.",
                "sections": [],
                "key_points": [{"text": "Текст містить головне положення без числових даних.", "source_refs": [ref]}],
                "terms": [],
                "review_questions": ["Яке головне положення документа?"],
                "insufficient_data": False,
                "missing": [],
                "warnings": [],
            }, ensure_ascii=False)
        return ProviderResponse(
            content=content,
            model_name="sequence-test-v1",
            provider_kind="mock",
            input_tokens=50,
            output_tokens=20,
            latency_ms=5,
            cost_usd=0.0,
        )


def _create_job(tmp_path: Path, *, daily_limit: int = 10):
    db = Database(tmp_path / "app.sqlite3")
    source = tmp_path / "source.txt"
    source.write_text(
        ("Основи аналізу документів. Текст містить пояснення, приклади та важливі положення. "
         "Документ можна поділити на фрагменти, знайти релевантні частини й створити конспект.\n\n") * 12,
        encoding="utf-8",
    )
    now = datetime.now(timezone.utc).isoformat()
    db.create_document({
        "document_id": "doc_pr15_test",
        "original_name": "source.txt",
        "stored_path": str(source),
        "extension": ".txt",
        "size_bytes": source.stat().st_size,
        "created_at": now,
    })
    db.create_job({
        "job_id": "job_pr15_test",
        "document_id": "doc_pr15_test",
        "status": "queued",
        "stage": "queued",
        "request_id": "req_pr15_test",
        "detail_level": "standard",
        "created_at": now,
        "updated_at": now,
    })
    cfg = replace(
        settings,
        database_path=tmp_path / "app.sqlite3",
        storage_dir=tmp_path / "uploads",
        provider="mock",
        enable_embeddings=False,
        budget_daily_requests=daily_limit,
        budget_daily_usd=10.0,
    )
    return db, cfg


def test_invalid_output_gets_exactly_one_retry_then_only_validated_content_is_saved(tmp_path):
    db, cfg = _create_job(tmp_path)
    provider = SequenceProvider(invalid_attempts=1)
    AnalysisService(db, cfg, provider).run("job_pr15_test")

    job = db.get_job("job_pr15_test")
    result = db.get_summary("job_pr15_test")
    assert provider.calls == 2
    assert job["status"] == "completed"
    assert result is not None
    assert "private_raw_model_response" not in json.dumps(result, ensure_ascii=False)
    assert result["checks"]["schema"] is True
    assert result["checks"]["source_refs"] is True
    assert result["checks"]["content_grounding"] is True

    with db.connect() as con:
        logs = con.execute("SELECT context_manifest_json FROM provider_logs").fetchall()
    assert len(logs) == 2
    manifest = json.loads(logs[0]["context_manifest_json"])
    assert manifest["layers"]["retrieved_untrusted_data"]["sources"]
    assert "Текст містить пояснення" not in json.dumps(manifest, ensure_ascii=False)


def test_second_invalid_output_becomes_controlled_error_without_saving_raw_text(tmp_path):
    db, cfg = _create_job(tmp_path)
    provider = SequenceProvider(invalid_attempts=2)
    AnalysisService(db, cfg, provider).run("job_pr15_test")

    job = db.get_job("job_pr15_test")
    assert provider.calls == 2
    assert job["status"] == "failed"
    assert job["error"]["kind"] == "invalid_output"
    assert db.get_summary("job_pr15_test") is None


def test_daily_request_budget_stops_the_validation_retry(tmp_path):
    db, cfg = _create_job(tmp_path, daily_limit=1)
    provider = SequenceProvider(invalid_attempts=2)
    AnalysisService(db, cfg, provider).run("job_pr15_test")

    job = db.get_job("job_pr15_test")
    calls, _ = db.get_usage()
    assert provider.calls == 1
    assert calls == 1
    assert job["status"] == "failed"
    assert job["error"]["kind"] == "budget"


def test_gemini_provider_classifies_http_failures_without_echoing_secrets():
    import pytest

    from app.core.errors import AppError
    from app.providers.gemini import GeminiProvider

    for status, expected in ((401, "auth"), (429, "rate_limit"), (504, "timeout"), (503, "unavailable"), (400, "bad_request")):
        with pytest.raises(AppError) as caught:
            GeminiProvider._raise_http_error(status)
        assert caught.value.kind == expected
        assert "sk-test-secret" not in caught.value.message
        assert "secret" not in caught.value.message.lower()


def test_recorded_provider_can_write_then_replay_a_response(tmp_path):
    import json
    from dataclasses import replace

    from app.core.config import settings
    from app.providers.base import ProviderRequest, ProviderResponse
    from app.providers.recorded import RecordedProvider

    request = ProviderRequest(
        messages=[{"role": "user", "content": "safe cassette prompt"}],
        model="test-model",
        temperature=0.2,
        max_output_tokens=100,
        response_schema={"type": "object"},
        response_mode="json_object",
        request_id="req-record-test",
        chunks=[{"chunk_id": "src_safe", "text": "public fixture text"}],
        filename="public.txt",
        detail_level="short",
    )
    cfg_record = replace(settings, recordings_dir=tmp_path, record_mode="record")
    record_provider = RecordedProvider(cfg_record)
    record_provider.live.generate = lambda req: ProviderResponse(
        content='{"title":"safe result"}', model_name="test-model", provider_kind="main",
        input_tokens=10, output_tokens=5, latency_ms=9, cost_usd=0.001,
        provider_request_id="provider-test-id",
    )
    recorded = record_provider.generate(request)
    assert recorded.provider_kind == "recorded"
    cassette = tmp_path / f"{record_provider.cassette_key(request)}.json"
    assert cassette.exists()
    raw = cassette.read_text(encoding="utf-8")
    assert "safe cassette prompt" not in raw
    assert "api_key" not in raw.lower()

    replay_provider = RecordedProvider(replace(cfg_record, record_mode="replay"))
    replayed = replay_provider.generate(request)
    assert replayed.content == recorded.content
    assert replayed.model_name == recorded.model_name
    assert replayed.metadata["cassette_key"] == record_provider.cassette_key(request)


def test_health_does_not_expose_configured_api_key(tmp_path):
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import create_app
    from app.providers.mock import MockProvider

    secret = "sk-test-secret-value"
    cfg = replace(
        settings,
        database_path=tmp_path / "health.sqlite3",
        storage_dir=tmp_path / "uploads",
        provider="gemini",
        api_key=secret,
    )
    app = create_app(settings_override=cfg, provider_override=MockProvider())
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert secret not in response.text
    assert "api_key" not in response.text.lower()
