from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
from app.observability import REQUEST_ID, log_event
from app.reliability.cache import PageExtractionCache
from app.reliability.gateway import ProviderGateway
from app.models import SummaryContent, SummaryEnvelope, SourceItem
from app.providers.base import LLMProvider, ProviderRequest
from app.providers.gemini import GeminiProvider
from app.providers.mock import MockProvider
from app.providers.recorded import RecordedProvider
from app.repositories.sqlite import Database
from app.retrieval.chunking import make_chunks
from app.retrieval.search import document_query, hybrid_search
from app.services.prompting import (
    SYSTEM_INSTRUCTION,
    PROMPT_LEAK_CANARY,
    assemble_prompt_context,
    estimate_tokens,
    extract_document_outline,
    output_schema,
)

logger = logging.getLogger("ai_document_notes")


def build_provider(settings: Settings) -> LLMProvider:
    if settings.provider == "mock":
        return MockProvider()
    if settings.provider == "gemini":
        return GeminiProvider(settings)
    if settings.provider == "recorded":
        return RecordedProvider(settings)
    raise AppError("configuration_error", "LLM_PROVIDER має бути mock, gemini або recorded.", 500, False)


def _number_tokens(text: str) -> set[str]:
    return {re.sub(r"[, ]", ".", item) for item in re.findall(r"\d+(?:[.,]\d+)*", text)}


def validate_content(content: SummaryContent, chunks: list[dict[str, Any]]) -> dict[str, bool]:
    """Three layers: Pydantic schema, domain/source rules, then cheap content checks."""
    available = {chunk["chunk_id"]: chunk["text"] for chunk in chunks}
    references: list[str] = []
    evidence_items: list[tuple[str, str, list[str]]] = []

    for index, section in enumerate(content.sections, start=1):
        references.extend(section.source_refs)
        evidence_items.append((f"у розділі №{index}", section.summary, section.source_refs))
    for index, point in enumerate(content.key_points, start=1):
        references.extend(point.source_refs)
        evidence_items.append((f"тезі №{index}", point.text, point.source_refs))
    for index, term in enumerate(content.terms, start=1):
        references.extend(term.source_refs)
        evidence_items.append((f"визначенні №{index}", term.definition, term.source_refs))

    unknown = sorted(set(references) - set(available))
    if unknown:
        preview = ", ".join(unknown[:5])
        raise AppError("invalid_output", f"Конспект містить посилання на невідомі source_refs: {preview}.", 502, False)

    # Domain rules: a complete summary needs key points; an incomplete one must say what is missing.
    if content.insufficient_data:
        if not content.missing and not content.warnings:
            raise AppError("invalid_output", "Для недостатніх даних потрібно заповнити missing або warnings.", 502, False)
    elif not content.key_points:
        raise AppError("invalid_output", "У конспекті немає ключових тез і не позначено нестачу даних.", 502, False)

    # Content grounding: every number in a factual statement must occur in its cited source.
    for label, text, refs in evidence_items:
        cited_text = " ".join(available[ref] for ref in refs)
        cited_numbers = _number_tokens(cited_text)
        unsupported = sorted(_number_tokens(text) - cited_numbers)
        if unsupported:
            number = unsupported[0]
            raise AppError(
                "invalid_output",
                f"У {label} число «{number}» відсутнє у фрагментах, на які є посилання.",
                502,
                False,
            )

    # The UI renders strings as text, but disallow active markup in generated fields too.
    generated_strings = [content.title, content.short_summary, *content.review_questions, *content.missing, *content.warnings]
    generated_strings.extend(section.heading for section in content.sections)
    generated_strings.extend(section.summary for section in content.sections)
    generated_strings.extend(point.text for point in content.key_points)
    generated_strings.extend(term.term for term in content.terms)
    generated_strings.extend(term.definition for term in content.terms)
    if any("<script" in value.lower() for value in generated_strings):
        raise AppError("invalid_output", "Результат містить неприпустимий HTML-код.", 502, False)
    if any(PROMPT_LEAK_CANARY in value for value in generated_strings):
        raise AppError("invalid_output", "Результат відтворює службову інструкцію замість конспекту.", 502, False)

    return {
        "schema": True,
        "business_rules": True,
        "source_refs": True,
        "content_grounding": True,
        "unsafe_markup": True,
    }



def normalize_model_output(raw: Any) -> Any:
    """Normalize common Gemini field-name variants and source references."""
    if not isinstance(raw, dict):
        return raw

    data = dict(raw)

    def normalize_source_refs(item: dict[str, Any]) -> dict[str, Any]:
        refs = item.get("source_refs")

        if isinstance(refs, list):
            unique_refs = []
            seen = set()

            for ref in refs:
                if isinstance(ref, str):
                    ref = ref.strip()

                    if ref and ref not in seen:
                        seen.add(ref)
                        unique_refs.append(ref)
                else:
                    unique_refs.append(ref)

            item["source_refs"] = unique_refs[:5]

        return item

    sections = data.get("sections")
    if isinstance(sections, list):
        normalized_sections = []

        for item in sections:
            if not isinstance(item, dict):
                normalized_sections.append(item)
                continue

            section = normalize_source_refs(dict(item))

            if "heading" not in section and isinstance(section.get("title"), str):
                section["heading"] = section["title"]

            if "summary" not in section and isinstance(section.get("explanation"), str):
                section["summary"] = section["explanation"]

            section.pop("title", None)
            section.pop("explanation", None)
            normalized_sections.append(section)

        data["sections"] = normalized_sections

    points = data.get("key_points")
    if isinstance(points, list):
        normalized_points = []

        for item in points:
            if not isinstance(item, dict):
                normalized_points.append(item)
                continue

            point = normalize_source_refs(dict(item))

            if "text" not in point and isinstance(point.get("point"), str):
                point["text"] = point["point"]

            point.pop("point", None)
            normalized_points.append(point)

        data["key_points"] = normalized_points

    terms = data.get("terms")
    if isinstance(terms, list):
        normalized_terms = []

        for item in terms:
            if isinstance(item, dict):
                normalized_terms.append(normalize_source_refs(dict(item)))
            else:
                normalized_terms.append(item)

        data["terms"] = normalized_terms

    questions = data.get("review_questions")
    if isinstance(questions, list):
        normalized_questions = []

        for item in questions:
            if isinstance(item, str):
                normalized_questions.append(item)
            elif isinstance(item, dict):
                question = item.get("question", item.get("text"))

                if isinstance(question, str):
                    normalized_questions.append(question)
                else:
                    normalized_questions.append(item)
            else:
                normalized_questions.append(item)

        data["review_questions"] = normalized_questions

    return data


def _schema_error_feedback(exc: ValidationError) -> str:
    """Compact schema diagnostics; never echo input/document text into logs or retry prompts."""
    issues: list[str] = []
    for item in exc.errors(include_input=False)[:8]:
        location = ".".join(str(part) for part in item.get("loc", ())) or "root"
        error_type = str(item.get("type", "validation_error"))
        issues.append(f"{location}: {error_type}")
    details = "; ".join(issues) or "невідома помилка схеми"
    return f"JSON не відповідає схемі конспекту: {details}."


class AnalysisService:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        provider: LLMProvider | None = None,
        gateway: ProviderGateway | None = None,
        extraction_cache: PageExtractionCache | None = None,
    ):
        self.db = db
        self.settings = settings
        self.provider = provider or build_provider(settings)
        self.gateway = gateway or ProviderGateway(self.provider, settings)
        self.extraction_cache = extraction_cache or PageExtractionCache(
            settings.extraction_cache_ttl_seconds, settings.extraction_cache_max_entries
        )

    def run(self, job_id: str, *, bypass_cache: bool = False) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        if self.db.is_cancel_requested(job_id):
            self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
            return
        self.db.update_job(job_id, status="processing", stage="Витягування тексту", progress=10)
        request_context_token = REQUEST_ID.set(job["request_id"])
        deadline = time.monotonic() + float(self.settings.total_timeout_seconds)
        active_stage = "extract"
        try:
            if not self.settings.ai_enabled:
                raise AppError("ai_disabled", "AI-функцію тимчасово вимкнено адміністратором.", 503, False)
            active_stage = "extract"
            stage_started = time.perf_counter()
            log_event(20, "analysis_stage_started", request_id=job["request_id"], job_id=job_id, stage=active_stage)
            pages, page_count = self._extract(Path(job["stored_path"]), job["extension"], bypass_cache=bypass_cache)
            log_event(20, "analysis_stage_completed", request_id=job["request_id"], job_id=job_id, stage=active_stage, status="ok", duration_ms=int((time.perf_counter() - stage_started) * 1000))
            full_text = "\n\n".join(item["text"] for item in pages if item["text"])
            self.db.update_document_stats(job["document_id"], page_count, len(full_text))
            chunks = make_chunks(pages, self.settings.chunk_size, self.settings.chunk_overlap)
            if not chunks:
                raise AppError("document_unreadable", "Не вдалося сформувати фрагменти з документа.", 422)
            # Chunk IDs are prefixed by document ID and are valid only for this document.
            for chunk in chunks:
                chunk["chunk_id"] = f"{job['document_id']}_{chunk['chunk_id']}"
            self.db.save_chunks(job["document_id"], chunks)
            if self.db.is_cancel_requested(job_id):
                self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
                return

            self.db.update_job(job_id, stage="Пошук релевантних фрагментів", progress=35)
            active_stage = "retrieval"
            stage_started = time.perf_counter()
            log_event(20, "analysis_stage_started", request_id=job["request_id"], job_id=job_id, stage=active_stage)
            query = document_query(full_text, chunks)
            retrieved, retrieval_manifest = hybrid_search(
                query,
                chunks,
                # The final summarizer needs a document-wide view, not only the
                # five highest-scoring passages. Page balancing happens downstream.
                top_k=len(chunks),
                enable_embeddings=self.settings.enable_embeddings,
                embedding_model=self.settings.embedding_model,
            )
            if not retrieved:
                raise AppError("document_unreadable", "Не вдалося знайти текстові фрагменти для аналізу.", 422)
            log_event(20, "analysis_stage_completed", request_id=job["request_id"], job_id=job_id, stage=active_stage, status="ok", duration_ms=int((time.perf_counter() - stage_started) * 1000), fallback=bool(retrieval_manifest.get("warning")))
            if self.db.is_cancel_requested(job_id):
                self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
                return

            self.db.update_job(job_id, stage="Формування конспекту", progress=55)
            active_stage = "context_and_generation"
            stage_started = time.perf_counter()
            log_event(20, "analysis_stage_started", request_id=job["request_id"], job_id=job_id, stage=active_stage)
            try:
                context = assemble_prompt_context(
                    retrieved,
                    job["original_name"],
                    job["detail_level"],
                    self.settings,
                    page_count=page_count,
                    char_count=len(full_text),
                    outline=extract_document_outline(pages),
                )
            except ValueError as exc:
                raise AppError("context_budget", str(exc), 422, False) from exc

            request = ProviderRequest(
                messages=[
                    {"role": "system", "content": SYSTEM_INSTRUCTION},
                    {"role": "user", "content": context.prompt},
                ],
                model=self.settings.model,
                temperature=float(context.metadata.get("temperature", self.settings.temperature)),
                max_output_tokens=int(context.metadata.get("max_tokens", self.settings.max_output_tokens)),
                response_schema=output_schema(),
                response_mode=self.settings.response_mode,
                request_id=job["request_id"],
                chunks=context.chunks,
                filename=job["original_name"],
                detail_level=job["detail_level"],
                prompt_version=context.version,
                schema_version="summary-v1",
            )
            provider_response = self._generate(
                request, context.manifest, retrieval_manifest, context.version, job["request_id"], attempt=1, deadline=deadline
            )

            # Invalid output is not a transient transport failure. PR18 therefore
            # does not send it through the provider retry loop; the UI can offer
            # an explicit user-initiated retry as a new job.
            try:
                raw = json.loads(provider_response.content)
                raw = normalize_model_output(raw)
                validated = SummaryContent.model_validate(raw)
                checks = validate_content(validated, context.chunks)
            except json.JSONDecodeError as exc:
                raise AppError(
                    "invalid_output",
                    f"Модель повернула некоректний JSON (рядок {exc.lineno}, позиція {exc.colno}).",
                    502,
                    False,
                ) from exc
            except ValidationError as exc:
                raise AppError("invalid_output", _schema_error_feedback(exc), 502, False) from exc
            except (ValueError, TypeError) as exc:
                raise AppError(
                    "invalid_output", f"Модель повернула неочікуваний формат даних ({type(exc).__name__}).", 502, False
                ) from exc
            except AppError as exc:
                if exc.kind == "invalid_output":
                    raise AppError(exc.kind, exc.message, 502, False) from exc
                raise

            if self.db.is_cancel_requested(job_id):
                self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
                return

            used_refs = sorted({
                ref
                for collection in (validated.sections, validated.key_points, validated.terms)
                for item in collection
                for ref in item.source_refs
            })
            source_map = {chunk["chunk_id"]: chunk for chunk in context.chunks}
            sources = [
                SourceItem(
                    source_ref=ref,
                    page=source_map[ref].get("page"),
                    excerpt=source_map[ref]["text"][:600],
                )
                for ref in used_refs if ref in source_map
            ]
            if retrieval_manifest.get("warning"):
                validated.warnings.append("Семантичний пошук недоступний; для цього запиту використано BM25.")
            if context.manifest.get("truncated_sources", 0):
                validated.warnings.append("Частину фрагментів скорочено відповідно до бюджету контексту.")

            envelope = SummaryEnvelope(
                document_id=job["document_id"],
                job_id=job_id,
                created_at=datetime.now(timezone.utc),
                version=1,
                edited=False,
                provider_kind=("degraded" if retrieval_manifest.get("warning") else provider_response.provider_kind),
                model_name=provider_response.model_name,
                prompt_version=context.version,
                checks=checks,
                sources=sources,
                content=validated,
            )
            # Only validated structured data reaches storage; raw provider text is never persisted.
            self.db.save_summary(job_id, envelope.model_dump(mode="json"), edited=False)
            log_event(20, "analysis_stage_completed", request_id=job["request_id"], job_id=job_id, stage="validation_and_storage", status="ok", duration_ms=int((time.perf_counter() - stage_started) * 1000), provider=provider_response.provider_kind, model=provider_response.model_name, fallback=bool(retrieval_manifest.get("warning")))
            calls, total_cost = self.db.get_usage()
            self.db.update_job(
                job_id,
                status="completed",
                stage="Завершено",
                progress=100,
                provider_kind=("degraded" if retrieval_manifest.get("warning") else provider_response.provider_kind),
                model_name=provider_response.model_name,
            )
            log_event(20, "analysis_completed", request_id=job["request_id"], job_id=job_id, provider=provider_response.provider_kind, model=provider_response.model_name, prompt_version=context.version, calls_today=calls, cost_usd=total_cost)
        except AppError as exc:
            error = {"kind": exc.kind, "message": exc.message, "retryable": exc.retryable, "request_id": job["request_id"]}
            if exc.retry_after:
                error["retry_after"] = exc.retry_after
            self.db.update_job(job_id, status="failed", stage="Помилка", progress=100, error_json=json.dumps(error, ensure_ascii=False))
            log_event(30, "analysis_stage_failed", request_id=job["request_id"], job_id=job_id, stage=active_stage, kind=exc.kind, status=exc.status_code, retry_after=exc.retry_after)
            log_event(30, "analysis_failed", request_id=job["request_id"], job_id=job_id, kind=exc.kind, status=exc.status_code, retry_after=exc.retry_after)
        except Exception:
            error = {
                "kind": "internal",
                "message": "Внутрішня помилка під час аналізу документа.",
                "retryable": False,
                "request_id": job["request_id"],
            }
            self.db.update_job(job_id, status="failed", stage="Помилка", progress=100, error_json=json.dumps(error, ensure_ascii=False))
            log_event(40, "analysis_stage_failed", request_id=job["request_id"], job_id=job_id, stage=active_stage, kind="internal", status=500)
            log_event(40, "analysis_internal_error", request_id=job["request_id"], job_id=job_id, kind="internal", exception_type="UnhandledException")
        finally:
            REQUEST_ID.reset(request_context_token)

    def _extract(self, path: Path, extension: str, *, bypass_cache: bool = False):
        from app.ingestion.extract import extract_pages
        try:
            file_bytes = path.read_bytes()
        except OSError as exc:
            raise AppError("storage_unavailable", "Не вдалося прочитати збережений файл. Завантажте документ повторно.", 503, True) from exc
        key = self.extraction_cache.make_key(
            file_bytes, extension,
            max_pages=self.settings.max_pages,
            max_text_chars=self.settings.max_text_chars,
        )
        if not bypass_cache:
            cached = self.extraction_cache.get(key)
            if cached is not None:
                log_event(20, "extraction_cache_hit", cached=True, cache_key_prefix=key[:12], **self.extraction_cache.stats())
                return cached
        result = extract_pages(path, extension, self.settings)
        self.extraction_cache.set(key, result)
        event = "extraction_cache_bypass" if bypass_cache else "extraction_cache_miss"
        log_event(20, event, cached=False, cache_key_prefix=key[:12], **self.extraction_cache.stats())
        return result

    def _generate(
        self,
        request: ProviderRequest,
        context_manifest: dict[str, Any],
        retrieval_manifest: dict[str, Any],
        prompt_version: str,
        request_id: str,
        *,
        attempt: int,
        deadline: float,
    ):
        # Reserve/count every actual provider attempt, including transport retries.
        # Invalid model output is not retried automatically in PR18.
        response = self.gateway.generate(
            request,
            deadline=deadline,
            before_attempt=lambda: self.db.reserve_usage_call(
                self.settings.budget_daily_requests, self.settings.budget_daily_usd,
            ) is not None,
        )
        calls, total_cost = self.db.add_usage_cost(response.cost_usd)
        request_manifest = {
            **context_manifest,
            "attempt": attempt,
            "request_message_estimated_tokens": estimate_tokens(
                json.dumps(request.messages, ensure_ascii=False)
                + json.dumps(request.response_schema, ensure_ascii=False)
            ),
            "retrieval": retrieval_manifest,
        }
        self.db.log_provider_call({
            "request_id": request_id,
            "provider_kind": response.provider_kind,
            "model_name": response.model_name,
            "prompt_version": prompt_version,
            "context_manifest": request_manifest,
            "input_tokens": response.input_tokens,
            "output_tokens": response.output_tokens,
            "latency_ms": response.latency_ms,
            "cost_usd": response.cost_usd,
        })
        logger.info(
            "provider_call request_id=%s provider=%s prompt_version=%s attempt=%s calls_today=%s cost_today=%.6f",
            request_id, response.provider_kind, prompt_version, attempt, calls, total_cost,
        )
        return response
