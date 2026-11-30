from __future__ import annotations

import json
from io import BytesIO
from pathlib import Path

from docx import Document

from app.core.errors import AppError
from app.providers.base import ProviderResponse


def test_full_happy_path_and_edit_history(app_client, sample_text):
    response = app_client.post(
        "/api/v1/documents/analyze",
        headers={"Idempotency-Key": "e2e-one"},
        files={"file": ("sample.txt", sample_text, "text/plain")},
        data={"output_language": "uk", "detail_level": "standard"},
    )
    assert response.status_code == 202
    accepted = response.json()
    job_id = accepted["job_id"]

    job = app_client.get(f"/api/v1/jobs/{job_id}")
    assert job.status_code == 200
    assert job.json()["status"] == "completed"

    result_response = app_client.get(f"/api/v1/jobs/{job_id}/result")
    assert result_response.status_code == 200
    result = result_response.json()
    assert result["provider_kind"] == "mock"
    assert result["content"]["key_points"]
    assert result["sources"]
    assert all(point["source_refs"] for point in result["content"]["key_points"])
    assert result["checks"]["schema"] is True

    body = result["content"]
    body["title"] = "Відредагований конспект"
    body["short_summary"] = "Короткий перевірений опис навчального матеріалу після редагування."
    edit = app_client.patch(f"/api/v1/jobs/{job_id}/result", json=body)
    assert edit.status_code == 200
    edited = edit.json()
    assert edited["edited"] is True
    assert edited["version"] == 2
    assert edited["content"]["title"] == "Відредагований конспект"
    versions = app_client.get(f"/api/v1/jobs/{job_id}/versions").json()["versions"]
    assert len(versions) == 2
    assert versions[0]["edited"] is False
    assert versions[1]["edited"] is True


def test_idempotency_key_does_not_create_duplicate_job(app_client, sample_text):
    headers = {"Idempotency-Key": "same-submission"}
    first = app_client.post("/api/v1/documents/analyze", headers=headers, files={"file": ("sample.txt", sample_text, "text/plain")})
    second = app_client.post("/api/v1/documents/analyze", headers=headers, files={"file": ("sample.txt", sample_text, "text/plain")})
    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]


def test_file_validation_is_controlled(app_client):
    response = app_client.post("/api/v1/documents/analyze", files={"file": ("bad.exe", b"no", "application/octet-stream")})
    assert response.status_code == 415
    assert response.json()["error"]["kind"] == "unsupported_format"
    assert response.json()["error"]["request_id"]


def test_scanned_pdf_is_rejected_before_job_or_model_call(app_client):
    from io import BytesIO
    from pypdf import PdfWriter

    class NeverCallProvider:
        def generate(self, request):
            raise AssertionError("The provider must not be called for a scanned PDF.")

    app_client.app.state.provider = NeverCallProvider()
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=300, height=300)
    writer.write(stream)
    response = app_client.post("/api/v1/documents/analyze", files={"file": ("scan.pdf", stream.getvalue(), "application/pdf")})
    assert response.status_code == 422
    assert response.json()["error"]["kind"] == "document_unreadable"
    assert response.json()["error"]["request_id"]


class FailingProvider:
    def generate(self, request):
        raise AppError("unavailable", "Постачальник тимчасово недоступний.", 503, True)


def test_full_path_with_provider_failure(app_client, sample_text):
    app_client.app.state.provider = FailingProvider()
    response = app_client.post("/api/v1/documents/analyze", files={"file": ("sample.txt", sample_text, "text/plain")})
    job_id = response.json()["job_id"]
    job = app_client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "failed"
    assert job["error"]["kind"] == "unavailable"
    assert job["error"]["retryable"] is True
    assert job["request_id"] == job["error"]["request_id"]


def test_health_does_not_reveal_secret(app_client):
    response = app_client.get("/health")
    assert response.status_code == 200
    body = json.dumps(response.json())
    assert "LLM_API_KEY" not in body
    assert "sk-" not in body


def test_docx_upload_and_delete_removes_document(app_client):
    document = Document()
    document.add_heading("Навчальний документ", level=1)
    document.add_paragraph(
        "Цей документ містить достатньо тексту для перевірки імпорту формату DOCX. "
        "Система витягує абзаци та таблиці, створює фрагменти й формує конспект. "
        "Посилання на джерела дають змогу перевірити ключові твердження за першоджерелом."
    )
    stream = BytesIO()
    document.save(stream)
    response = app_client.post(
        "/api/v1/documents/analyze",
        files={"file": ("material.docx", stream.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert response.status_code == 202
    accepted = response.json()
    job = app_client.get(f"/api/v1/jobs/{accepted['job_id']}").json()
    assert job["status"] == "completed"
    assert job["original_name"] == "material.docx"
    assert app_client.get(f"/api/v1/jobs/{accepted['job_id']}/result").status_code == 200

    stored_path = Path(app_client.app.state.db.get_job(accepted["job_id"])["stored_path"])
    assert stored_path.exists()
    delete = app_client.delete(f"/api/v1/documents/{accepted['document_id']}")
    assert delete.status_code == 204
    assert delete.content == b""
    assert not stored_path.exists()
    assert app_client.get(f"/api/v1/jobs/{accepted['job_id']}").status_code == 404


def test_very_short_text_returns_insufficient_data_warning(app_client):
    response = app_client.post(
        "/api/v1/documents/analyze",
        files={"file": ("short.txt", "Короткий текст.".encode("utf-8"), "text/plain")},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    job = app_client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "completed"
    result = app_client.get(f"/api/v1/jobs/{job_id}/result").json()
    assert result["content"]["insufficient_data"] is True
    assert result["content"]["sections"] == []
    assert result["content"]["key_points"] == []
    assert any("Недостатньо" in warning for warning in result["content"]["warnings"])


def test_text_layer_pdf_import(app_client):
    fixture = Path(__file__).resolve().parents[1] / "eval" / "fixtures" / "n01-sections.pdf"
    response = app_client.post(
        "/api/v1/documents/analyze",
        files={"file": (fixture.name, fixture.read_bytes(), "application/pdf")},
    )
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    job = app_client.get(f"/api/v1/jobs/{job_id}").json()
    assert job["status"] == "completed"
    result = app_client.get(f"/api/v1/jobs/{job_id}/result").json()
    assert result["sources"]
    assert all(source["page"] is not None for source in result["sources"])


def test_pdf_over_page_limit_is_rejected_before_job_creation(app_client):
    from io import BytesIO
    from pypdf import PdfWriter

    stream = BytesIO()
    writer = PdfWriter()
    for _ in range(31):
        writer.add_blank_page(width=300, height=300)
    writer.write(stream)
    response = app_client.post(
        "/api/v1/documents/analyze",
        files={"file": ("too-many-pages.pdf", stream.getvalue(), "application/pdf")},
    )
    assert response.status_code == 413
    assert response.json()["error"]["kind"] == "page_limit"


def test_retry_attempt_consumes_separate_budget_call(tmp_path):
    from dataclasses import replace
    from fastapi.testclient import TestClient

    from app.core.config import settings
    from app.main import create_app
    from app.providers.base import ProviderResponse
    from app.providers.mock import MockProvider

    class InvalidFirstProvider:
        def __init__(self):
            self.calls = 0
            self.mock = MockProvider()

        def generate(self, request):
            self.calls += 1
            if self.calls == 1:
                return ProviderResponse(
                    content="{}", model_name="test-model", provider_kind="test",
                    input_tokens=10, output_tokens=1, latency_ms=1, cost_usd=0.0,
                )
            return self.mock.generate(request)

    provider = InvalidFirstProvider()
    cfg = replace(
        settings,
        database_path=tmp_path / "budget.db",
        storage_dir=tmp_path / "uploads",
        recordings_dir=tmp_path / "recordings",
        provider="mock",
        enable_embeddings=False,
        budget_daily_requests=1,
        budget_daily_usd=100.0,
    )
    app = create_app(settings_override=cfg, provider_override=provider)
    with TestClient(app) as client:
        text = ("Матеріал для перевірки бюджету. " * 80).encode("utf-8")
        accepted = client.post("/api/v1/documents/analyze", files={"file": ("budget.txt", text, "text/plain")})
        assert accepted.status_code == 202
        job = client.get(f"/api/v1/jobs/{accepted.json()['job_id']}").json()
        assert job["status"] == "failed"
        assert job["error"]["kind"] == "budget"
        assert provider.calls == 1
        assert app.state.db.get_usage()[0] == 1
