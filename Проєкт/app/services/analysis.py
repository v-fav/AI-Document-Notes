from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import AppError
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
    assemble_prompt_context,
    estimate_tokens,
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
        raise AppError("invalid_output", f"Конспект містить посилання на невідомі source_refs: {preview}.", 502, True)

    # Domain rules: a complete summary needs key points; an incomplete one must say what is missing.
    if content.insufficient_data:
        if not content.missing and not content.warnings:
            raise AppError("invalid_output", "Для недостатніх даних потрібно заповнити missing або warnings.", 502, True)
    elif not content.key_points:
        raise AppError("invalid_output", "У конспекті немає ключових тез і не позначено нестачу даних.", 502, True)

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
                True,
            )

    # The UI renders strings as text, but disallow active markup in generated fields too.
    generated_strings = [content.title, content.short_summary, *content.review_questions, *content.missing, *content.warnings]
    generated_strings.extend(section.heading for section in content.sections)
    generated_strings.extend(section.summary for section in content.sections)
    generated_strings.extend(point.text for point in content.key_points)
    generated_strings.extend(term.term for term in content.terms)
    generated_strings.extend(term.definition for term in content.terms)
    if any("<script" in value.lower() for value in generated_strings):
        raise AppError("invalid_output", "Результат містить неприпустимий HTML-код.", 502, True)

    return {
        "schema": True,
        "business_rules": True,
        "source_refs": True,
        "content_grounding": True,
        "unsafe_markup": True,
    }


def normalize_model_output(raw: Any) -> Any:
    """Normalize a small set of common Gemini field-name variants before strict validation.

    This is a compatibility layer, not a relaxation of the schema: after normalization,
    Pydantic still rejects missing required fields, unknown properties and invalid values.
    """
    if not isinstance(raw, dict):
        return raw

    data = dict(raw)

    sections = data.get("sections")
    if isinstance(sections, list):
        normalized_sections = []
        for item in sections:
            if not isinstance(item, dict):
                normalized_sections.append(item)
                continue
            section = dict(item)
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
            point = dict(item)
            if "text" not in point and isinstance(point.get("point"), str):
                point["text"] = point["point"]
            point.pop("point", None)
            normalized_points.append(point)
        data["key_points"] = normalized_points

    questions = data.get("review_questions")
    if isinstance(questions, list):
        normalized_questions = []
        for item in questions:
            if isinstance(item, str):
                normalized_questions.append(item)
            elif isinstance(item, dict):
                # Accept common object wrappers, but do not invent a question.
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
    def __init__(self, db: Database, settings: Settings, provider: LLMProvider | None = None):
        self.db = db
        self.settings = settings
        self.provider = provider or build_provider(settings)

    def run(self, job_id: str) -> None:
        job = self.db.get_job(job_id)
        if not job:
            return
        if self.db.is_cancel_requested(job_id):
            self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
            return
        self.db.update_job(job_id, status="processing", stage="Витягування тексту", progress=10)
        try:
            pages, page_count = self._extract(Path(job["stored_path"]), job["extension"])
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
            query = document_query(full_text, chunks)
            retrieved, retrieval_manifest = hybrid_search(
                query,
                chunks,
                top_k=self.settings.retrieval_top_k,
                enable_embeddings=self.settings.enable_embeddings,
                embedding_model=self.settings.embedding_model,
            )
            if not retrieved:
                raise AppError("document_unreadable", "Не вдалося знайти текстові фрагменти для аналізу.", 422)
            if self.db.is_cancel_requested(job_id):
                self.db.update_job(job_id, status="cancelled", stage="cancelled", progress=100)
                return

            self.db.update_job(job_id, stage="Формування конспекту", progress=55)
            try:
                context = assemble_prompt_context(
                    retrieved,
                    job["original_name"],
                    job["detail_level"],
                    self.settings,
                    page_count=page_count,
                    char_count=len(full_text),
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
            )
            provider_response = self._generate(
                request, context.manifest, retrieval_manifest, context.version, job["request_id"], attempt=1
            )

            validation_error: AppError | None = None
            validated: SummaryContent | None = None
            checks: dict[str, bool] = {}
            # Exactly one orchestration retry is allowed after a schema/rule/content validation failure.
            for attempt in range(2):
                try:
                    raw = json.loads(provider_response.content)
                    raw = normalize_model_output(raw)
                    validated = SummaryContent.model_validate(raw)
                    checks = validate_content(validated, context.chunks)
                    validation_error = None
                    break
                except json.JSONDecodeError as exc:
                    validation_error = AppError(
                        "invalid_output",
                        f"Модель повернула некоректний JSON (рядок {exc.lineno}, позиція {exc.colno}).",
                        502,
                        True,
                    )
                except ValidationError as exc:
                    validation_error = AppError("invalid_output", _schema_error_feedback(exc), 502, True)
                except (ValueError, TypeError) as exc:
                    validation_error = AppError(
                        "invalid_output", f"Модель повернула неочікуваний формат даних ({type(exc).__name__}).", 502, True
                    )
                except AppError as exc:
                    validation_error = exc

                logger.warning(
                    "summary_validation_failed request_id=%s attempt=%s reason=%s",
                    job["request_id"], attempt + 1, validation_error.message,
                )
                if attempt == 0:
                    self.db.update_job(job_id, stage="Повторна перевірка результату", progress=75)
                    request.messages.append({
                        "role": "user",
                        "content": (
                            "Попередня відповідь не пройшла перевірку. Конкретна причина: "
                            + validation_error.message
                            + " Виправ саме цю помилку та поверни повний JSON за тією самою схемою. "
                            "Використовуй лише наведені джерела й точні source_refs."
                        ),
                    })
                    provider_response = self._generate(
                        request, context.manifest, retrieval_manifest, context.version,
                        job["request_id"], attempt=2,
                    )

            if validation_error or validated is None:
                logger.warning(
                    "summary_validation_exhausted request_id=%s last_reason=%s",
                    job["request_id"], validation_error.message if validation_error else "empty_validated_result",
                )
                raise AppError(
                    "invalid_output",
                    "Не вдалося отримати конспект, що проходить перевірку. Спробуйте повторити аналіз або перевірте документ.",
                    502,
                    False,
                )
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
                provider_kind=provider_response.provider_kind,
                model_name=provider_response.model_name,
                prompt_version=context.version,
                checks=checks,
                sources=sources,
                content=validated,
            )
            # Only validated structured data reaches storage; raw provider text is never persisted.
            self.db.save_summary(job_id, envelope.model_dump(mode="json"), edited=False)
            calls, total_cost = self.db.get_usage()
            self.db.update_job(
                job_id,
                status="completed",
                stage="Завершено",
                progress=100,
                provider_kind=provider_response.provider_kind,
                model_name=provider_response.model_name,
            )
            logger.info(
                "analysis_completed request_id=%s job_id=%s provider=%s prompt_version=%s calls_today=%s cost_today=%.6f",
                job["request_id"], job_id, provider_response.provider_kind, context.version, calls, total_cost,
            )
        except AppError as exc:
            error = {"kind": exc.kind, "message": exc.message, "retryable": exc.retryable, "request_id": job["request_id"]}
            if exc.retry_after:
                error["retry_after"] = exc.retry_after
            self.db.update_job(job_id, status="failed", stage="Помилка", progress=100, error_json=json.dumps(error, ensure_ascii=False))
            logger.warning("analysis_failed request_id=%s job_id=%s kind=%s", job["request_id"], job_id, exc.kind)
        except Exception:
            error = {
                "kind": "internal_error",
                "message": "Внутрішня помилка під час аналізу документа.",
                "retryable": False,
                "request_id": job["request_id"],
            }
            self.db.update_job(job_id, status="failed", stage="Помилка", progress=100, error_json=json.dumps(error, ensure_ascii=False))
            logger.exception("analysis_internal_error request_id=%s job_id=%s", job["request_id"], job_id)

    def _extract(self, path: Path, extension: str):
        from app.ingestion.extract import extract_pages
        return extract_pages(path, extension, self.settings)

    def _generate(
        self,
        request: ProviderRequest,
        context_manifest: dict[str, Any],
        retrieval_manifest: dict[str, Any],
        prompt_version: str,
        request_id: str,
        *,
        attempt: int,
    ):
        # Reserve/count every model call before network I/O, including a validation retry.
        reservation = self.db.reserve_usage_call(
            self.settings.budget_daily_requests, self.settings.budget_daily_usd,
        )
        if reservation is None:
            raise AppError("budget", "Досягнуто денного ліміту запитів або витрат на генерацію.", 429, False)
        response = self.provider.generate(request)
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
