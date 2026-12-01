from __future__ import annotations

import json
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, Header, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader

from app.core.config import PROJECT_ROOT, Settings, settings as default_settings
from app.core.errors import AppError, error_payload
from app.observability import REQUEST_ID, configure_logging, log_event
from app.reliability.cache import PageExtractionCache
from app.reliability.gateway import ProviderGateway, SlidingWindowRateLimiter
from app.models import (
    AnalyzeAccepted,
    DeleteConfirmation,
    EditSummaryRequest,
    HistoryItem,
    JobStatus,
    RetryRequest,
    SummaryContent,
    SummaryEnvelope,
)
from app.providers.base import LLMProvider
from app.repositories.sqlite import Database
from app.services.analysis import AnalysisService, build_provider, validate_content
from app.services.prompting import load_prompt_template

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("ai_document_notes")


def create_app(settings_override: Settings | None = None, provider_override: LLMProvider | None = None, db_override: Database | None = None) -> FastAPI:
    cfg = settings_override or default_settings
    cfg.ensure_directories()
    cfg.validate()
    configure_logging(cfg.log_dir, production=cfg.is_production)
    db = db_override or Database(cfg.database_path)
    db.recover_interrupted_jobs()
    provider = provider_override or build_provider(cfg)
    provider_gateway = ProviderGateway(provider, cfg)
    extraction_cache = PageExtractionCache(cfg.extraction_cache_ttl_seconds, cfg.extraction_cache_max_entries)
    rate_limiter = SlidingWindowRateLimiter(cfg.client_rate_limit_requests, cfg.client_rate_limit_window_seconds)

    app = FastAPI(
        title="AI Document Notes",
        version="1.0.0",
        description="Вебзастосунок для аналізу документів і створення конспектів із посиланнями на джерела.",
        docs_url=None if cfg.is_production else "/docs",
        redoc_url=None if cfg.is_production else "/redoc",
        openapi_url=None if cfg.is_production else "/openapi.json",
    )
    if cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cfg.cors_origins,
            allow_credentials=False,
            allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Content-Type", "Idempotency-Key", "X-Request-ID", "X-Demo-Token"],
        )

    demo_token_header = APIKeyHeader(name="X-Demo-Token", auto_error=False, scheme_name="DemoToken")

    async def require_demo_access(token: str | None = Depends(demo_token_header)) -> None:
        # Development remains frictionless when no token is configured. Production
        # startup validation makes DEMO_TOKEN mandatory before the server accepts traffic.
        if not cfg.auth_enabled:
            return
        if not token or not secrets.compare_digest(token, cfg.demo_token):
            raise AppError(
                "auth_required",
                "Потрібен код доступу до демонстраційної версії. Додайте X-Demo-Token.",
                401,
                False,
            )
    app.state.settings = cfg
    app.state.db = db
    app.state.provider = provider
    app.state.provider_gateway = provider_gateway
    app.state.extraction_cache = extraction_cache
    app.state.rate_limiter = rate_limiter

    @app.middleware("http")
    async def add_request_id(request: Request, call_next):
        supplied = request.headers.get("X-Request-ID", "")
        request_id = supplied if re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", supplied) else f"req_{uuid.uuid4().hex[:16]}"
        request.state.request_id = request_id
        token = REQUEST_ID.set(request_id)
        try:
            response = await call_next(request)
            response.headers["X-Request-ID"] = request_id
            return response
        finally:
            REQUEST_ID.reset(token)

    @app.exception_handler(AppError)
    async def app_error_handler(request: Request, exc: AppError):
        request_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:16]}")
        log_event(30 if exc.status_code < 500 else 40, "request_failed", request_id=request_id, kind=exc.kind, status=exc.status_code, retry_after=exc.retry_after)
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        return JSONResponse(error_payload(exc, request_id), status_code=exc.status_code, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        request_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:16]}")
        fields: dict[str, str] = {}
        for issue in exc.errors():
            location = issue.get("loc", ())
            field = str(location[-1]) if location else "form"
            fields[field] = "Перевірте значення цього поля."
        payload = {"error": {"kind": "validation_error", "message": "Перевірте введені дані.", "retryable": False, "request_id": request_id, "fields": fields}}
        log_event(30, "request_validation_failed", request_id=request_id, kind="validation_error", status=422)
        return JSONResponse(payload, status_code=422)

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception):
        request_id = getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:16]}")
        log_event(40, "unexpected_request_error", request_id=request_id, kind="internal", status=500, exception_type=type(exc).__name__)
        payload = {"error": {"kind": "internal", "message": "Сталася внутрішня помилка. Передайте підтримці ідентифікатор запиту.", "retryable": False, "request_id": request_id}}
        return JSONResponse(payload, status_code=500)

    def service() -> AnalysisService:
        # Keep the shared gateway aligned when tests or runtime wiring replace
        # app.state.provider after application creation.
        app.state.provider_gateway.provider = app.state.provider
        return AnalysisService(
            app.state.db, cfg, app.state.provider,
            gateway=app.state.provider_gateway,
            extraction_cache=app.state.extraction_cache,
        )

    def _new_ids(request_id: str | None = None) -> tuple[str, str, str]:
        now = datetime.now(timezone.utc).isoformat()
        return f"doc_{uuid.uuid4().hex[:14]}", f"job_{uuid.uuid4().hex[:14]}", request_id or f"req_{uuid.uuid4().hex[:16]}"

    def _accepted(job: dict[str, Any]) -> AnalyzeAccepted:
        return AnalyzeAccepted(
            document_id=job["document_id"], job_id=job["job_id"], status=job["status"],
            request_id=job["request_id"], created_at=datetime.fromisoformat(job["created_at"]),
        )

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(PROJECT_ROOT / "web" / "index.html")

    app.mount("/assets", StaticFiles(directory=PROJECT_ROOT / "web"), name="assets")

    @app.get("/health")
    async def health():
        calls, cost = db.get_usage()
        try:
            with db.connect() as con:
                con.execute("SELECT 1").fetchone()
            database_ok = True
        except Exception:
            database_ok = False
        provider_health = provider_gateway.health()
        app_status = "ok" if database_ok and provider_health["breaker"] != "open" else "degraded"
        _, _, prompt_version = load_prompt_template()
        health_payload = {
            "status": app_status,
            "ready": database_ok,
            "version": app.version,
            "commit": cfg.app_commit,
            "prompt_version": prompt_version,
            "provider": cfg.provider,
            "model": cfg.model if cfg.provider in {"gemini", "recorded"} else getattr(provider, "model_name", "mock-deterministic-v1"),
            "provider_health": provider_health,
            "ai_enabled": cfg.ai_enabled,
            "database": "ok" if database_ok else "unavailable",
            "retrieval": "hybrid_bm25_e5_optional",
            "embeddings_enabled": cfg.enable_embeddings,
            "budget": {"calls_today": calls, "daily_request_limit": cfg.budget_daily_requests, "estimated_cost_usd": round(cost, 6)},
            "extraction_cache": extraction_cache.stats(),
        }
        return JSONResponse(health_payload, status_code=200 if database_ok else 503)

    @app.get("/api/ui-config")
    async def ui_config():
        return {
            "max_upload_mb": cfg.max_upload_mb,
            "max_upload_bytes": cfg.max_upload_bytes,
            "max_pages": cfg.max_pages,
            "max_text_chars": cfg.max_text_chars,
            "accepted_extensions": [".pdf", ".docx", ".txt"],
            "max_files": 1,
            "output_language": "uk",
            "detail_levels": ["short", "standard", "detailed"],
            "detail_level_labels": {"short": "Короткий", "standard": "Стандартний", "detailed": "Детальний"},
            "requires_auth": cfg.auth_enabled,
        }

    @app.get("/version")
    async def version_info():
        _, _, prompt_version = load_prompt_template()
        return {
            "app_version": app.version,
            "commit": cfg.app_commit,
            "provider": cfg.provider,
            "model": cfg.model,
            "prompt_version": prompt_version,
            "schema_version": "summary-v1",
        }

    @app.get("/api/v1/history", response_model=list[HistoryItem], dependencies=[Depends(require_demo_access)])
    async def get_history(limit: int = Query(default=20, ge=1, le=50)):
        """Recent documents/jobs, so saved work can be found after returning to the app."""
        return db.list_recent_jobs(limit)

    @app.post("/api/v1/documents/analyze", response_model=AnalyzeAccepted, status_code=202, dependencies=[Depends(require_demo_access)])
    async def analyze_document(
        background_tasks: BackgroundTasks,
        request: Request,
        file: UploadFile = File(...),
        output_language: str = Form("uk"),
        detail_level: str = Form("standard"),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ):
        request_id = request.state.request_id
        if not cfg.ai_enabled:
            raise AppError("ai_disabled", "AI-функцію тимчасово вимкнено. Спробуйте пізніше.", 503, False)
        client_key = request.client.host if request.client else "unknown"
        rate_limiter.check(client_key)
        if output_language != "uk":
            raise AppError("validation_error", "Мова конспекту першої версії — українська.", 422, False, {"output_language": "Оберіть українську мову."})
        if detail_level not in {"short", "standard", "detailed"}:
            raise AppError("validation_error", "Невідомий рівень деталізації.", 422, False, {"detail_level": "Оберіть короткий, стандартний або детальний варіант."})
        if idempotency_key:
            existing_job_id = db.get_job_by_idempotency(idempotency_key)
            if existing_job_id:
                existing = db.get_job(existing_job_id)
                if existing:
                    return _accepted(existing)

        original_name = Path(file.filename or "document").name
        extension = Path(original_name).suffix.lower()
        if extension not in {".pdf", ".docx", ".txt"}:
            raise AppError("unsupported_format", "Підтримуються лише файли PDF, DOCX і TXT.", 415, False, {"file": "Оберіть PDF, DOCX або TXT."})
        data = await file.read(cfg.max_upload_bytes + 1)
        if len(data) > cfg.max_upload_bytes:
            raise AppError("file_too_large", f"Файл перевищує ліміт {cfg.max_upload_mb} МБ.", 413, False, {"file": "Зменште розмір файла."})
        if not data:
            raise AppError("empty_file", "Файл порожній.", 422, False, {"file": "Оберіть непорожній файл."})
        if extension == ".pdf" and not data.startswith(b"%PDF"):
            raise AppError("invalid_file", "Файл має розширення PDF, але його сигнатура не відповідає PDF.", 415, False, {"file": "Перевірте вибраний файл."})
        if extension == ".docx" and not data.startswith(b"PK"):
            raise AppError("invalid_file", "Файл не схожий на документ DOCX.", 415, False, {"file": "Перевірте вибраний файл."})
        if extension == ".txt":
            try:
                data.decode("utf-8-sig")
            except UnicodeDecodeError as exc:
                raise AppError("document_unreadable", "TXT має бути збережений у кодуванні UTF-8.", 422, False, {"file": "Перезбережіть файл у UTF-8."}) from exc

        document_id, job_id, _ = _new_ids(request_id)
        stored_path = cfg.storage_dir / f"{document_id}{extension}"
        try:
            stored_path.write_bytes(data)
        except OSError as exc:
            raise AppError("storage_unavailable", "Не вдалося зберегти файл. Перевірте доступне місце та права на теку storage.", 503, True) from exc
        # Validate the actual document content before queuing any AI work.
        # This makes scanned/empty PDFs fail with an immediate HTTP 422.
        try:
            from app.ingestion.extract import extract_pages
            extract_pages(stored_path, extension, cfg)
        except AppError:
            stored_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            stored_path.unlink(missing_ok=True)
            # A malformed DOCX/PDF must be a controlled input error, not an internal 500.
            raise AppError(
                "document_unreadable",
                "Файл пошкоджений або не містить коректного документа.",
                422,
                False,
                {"file": "Перевірте цілісність файла або експортуйте документ повторно."},
            ) from exc
        now = datetime.now(timezone.utc).isoformat()
        try:
            db.create_document({
                "document_id": document_id, "original_name": original_name, "stored_path": str(stored_path),
                "extension": extension, "size_bytes": len(data), "created_at": now,
            })
            db.create_job({
                "job_id": job_id, "document_id": document_id, "status": "queued", "stage": "У черзі",
                "progress": 0, "request_id": request_id, "detail_level": detail_level, "created_at": now, "updated_at": now,
            }, idempotency_key=idempotency_key)
        except Exception:
            stored_path.unlink(missing_ok=True)
            raise
        background_tasks.add_task(service().run, job_id, bypass_cache=False)
        log_event(20, "analysis_job_accepted", request_id=request_id, job_id=job_id, stage="queued", status="accepted")
        return AnalyzeAccepted(document_id=document_id, job_id=job_id, status="queued", request_id=request_id, created_at=datetime.fromisoformat(now))

    @app.get("/api/v1/jobs/{job_id}", response_model=JobStatus, dependencies=[Depends(require_demo_access)])
    async def get_job(job_id: str):
        job = db.get_job(job_id)
        if not job:
            raise AppError("not_found", "Завдання не знайдено.", 404)
        return JobStatus(
            document_id=job["document_id"], job_id=job_id, original_name=job["original_name"], status=job["status"], stage=job["stage"],
            progress=job["progress"], request_id=job["request_id"], provider_kind=job.get("provider_kind"),
            model_name=job.get("model_name"), error=job.get("error"),
            created_at=datetime.fromisoformat(job["created_at"]), updated_at=datetime.fromisoformat(job["updated_at"]),
        )

    @app.get("/api/v1/jobs/{job_id}/result", dependencies=[Depends(require_demo_access)])
    async def get_result(job_id: str, version: int | None = Query(default=None, ge=1)):
        job = db.get_job(job_id)
        if not job:
            raise AppError("not_found", "Завдання не знайдено.", 404)
        if job["status"] != "completed":
            raise AppError("result_not_ready", "Конспект ще не готовий.", 409, True)
        result = db.get_summary(job_id, version=version)
        if not result:
            raise AppError("result_not_found", "Збережений конспект не знайдено.", 404)
        return result

    @app.get("/api/v1/jobs/{job_id}/versions", dependencies=[Depends(require_demo_access)])
    async def get_versions(job_id: str):
        if not db.get_job(job_id):
            raise AppError("not_found", "Завдання не знайдено.", 404)
        return {"versions": db.list_summary_versions(job_id)}

    @app.patch("/api/v1/jobs/{job_id}/result", dependencies=[Depends(require_demo_access)])
    async def edit_result(job_id: str, body: EditSummaryRequest):
        job = db.get_job(job_id)
        if not job:
            raise AppError("not_found", "Завдання не знайдено.", 404)
        if job["status"] != "completed":
            raise AppError("result_not_ready", "Редагувати можна лише готовий конспект.", 409, True)
        current = db.get_summary(job_id)
        if not current:
            raise AppError("result_not_found", "Збережений конспект не знайдено.", 404)
        content = SummaryContent.model_validate(body.model_dump())
        selected_chunks = db.get_chunks(job["document_id"])
        checks = validate_content(content, selected_chunks)
        new_payload = dict(current)
        new_payload["content"] = content.model_dump(mode="json")
        new_payload["checks"] = checks
        new_payload["edited"] = True
        new_payload["version"] = int(current.get("version", 1)) + 1
        version = db.save_summary(job_id, new_payload, edited=True)
        new_payload["version"] = version
        return new_payload

    @app.post("/api/v1/jobs/{job_id}/retry", status_code=202, dependencies=[Depends(require_demo_access)])
    async def retry_job(job_id: str, background_tasks: BackgroundTasks, request: Request, body: RetryRequest | None = None):
        if not cfg.ai_enabled:
            raise AppError("ai_disabled", "AI-функцію тимчасово вимкнено. Спробуйте пізніше.", 503, False)
        client_key = request.client.host if request.client else "unknown"
        rate_limiter.check(client_key)
        original = db.get_job(job_id)
        if not original:
            raise AppError("not_found", "Завдання не знайдено.", 404)
        if original["status"] == "failed":
            error = original.get("error") or {}
            if not error.get("retryable", False):
                raise AppError("not_retryable", "Цей тип помилки не можна безпечно повторити.", 409, False)
        elif original["status"] not in {"completed", "cancelled"}:
            raise AppError("job_in_progress", "Завдання ще виконується. Дочекайтеся завершення або скасуйте його.", 409, False)
        request_id = request.state.request_id
        new_job_id = f"job_{uuid.uuid4().hex[:14]}"
        now = datetime.now(timezone.utc).isoformat()
        db.create_job({
            "job_id": new_job_id, "document_id": original["document_id"], "status": "queued", "stage": "У черзі",
            "progress": 0, "request_id": request_id, "detail_level": (body.detail_level if body else original["detail_level"]),
            "created_at": now, "updated_at": now,
        })
        background_tasks.add_task(service().run, new_job_id, bypass_cache=True)
        log_event(20, "analysis_retry_accepted", request_id=request_id, job_id=new_job_id, stage="queued", status="accepted", cached=False)
        return AnalyzeAccepted(document_id=original["document_id"], job_id=new_job_id, status="queued", request_id=request_id, created_at=datetime.fromisoformat(now))

    @app.delete("/api/v1/jobs/{job_id}", status_code=202, dependencies=[Depends(require_demo_access)])
    async def cancel_job(job_id: str):
        job = db.get_job(job_id)
        if not job:
            raise AppError("not_found", "Завдання не знайдено.", 404)
        if job["status"] in {"queued", "processing"}:
            db.cancel_job(job_id)
            return {"job_id": job_id, "status": "cancelling", "message": "Запит на скасування прийнято."}
        return JSONResponse({"job_id": job_id, "status": job["status"]}, status_code=202)

    @app.post(
        "/api/v1/documents/{document_id}/delete-confirmation",
        response_model=DeleteConfirmation,
        status_code=201,
        dependencies=[Depends(require_demo_access)],
    )
    async def prepare_document_deletion(document_id: str):
        action_id = f"act_{uuid.uuid4().hex[:20]}"
        pending = db.create_pending_delete(action_id, document_id)
        if pending is None:
            raise AppError("not_found", "Документ не знайдено.", 404)
        return pending

    @app.post("/api/v1/actions/{action_id}/confirm", dependencies=[Depends(require_demo_access)])
    async def confirm_action(action_id: str):
        result, paths, already_confirmed = db.confirm_delete_action(action_id)
        if result is None:
            raise AppError("not_found", "Запит на підтвердження не знайдено.", 404)
        if result.get("status") != "confirmed":
            raise AppError("action_not_pending", "Цю дію вже скасовано або вона не очікує підтвердження.", 409, False)
        for stored in paths:
            Path(stored).unlink(missing_ok=True)
        return {**result, "already_confirmed": already_confirmed}

    @app.post("/api/v1/actions/{action_id}/cancel", dependencies=[Depends(require_demo_access)])
    async def cancel_action(action_id: str):
        result = db.cancel_pending_action(action_id)
        if result is None:
            raise AppError("not_found", "Запит на підтвердження не знайдено.", 404)
        if result["status"] == "confirmed":
            raise AppError("action_already_confirmed", "Дію вже підтверджено; скасувати її неможливо.", 409, False)
        return result

    @app.delete("/api/v1/documents/{document_id}", dependencies=[Depends(require_demo_access)])
    async def delete_document(document_id: str):
        # Keep the old route explicit rather than silently allowing a confirmation bypass.
        if not db.get_document(document_id):
            raise AppError("not_found", "Документ не знайдено.", 404)
        raise AppError(
            "confirmation_required",
            "Перед видаленням сервер має створити запит на підтвердження. Використайте POST /delete-confirmation, потім POST /actions/{action_id}/confirm.",
            409,
            False,
        )

    return app


app = create_app()
