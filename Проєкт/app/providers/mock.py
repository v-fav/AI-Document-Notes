from __future__ import annotations

import json
import re
import time
from pathlib import Path

from app.providers.base import ProviderRequest, ProviderResponse


class MockProvider:
    """Deterministic provider for tests and offline demonstrations; not a real AI model."""

    def generate(self, request: ProviderRequest) -> ProviderResponse:
        started = time.perf_counter()
        chunks = request.chunks[:5]
        sources = [
            {"source_ref": c["chunk_id"], "page": c.get("page"), "excerpt": c["text"][:420]}
            for c in chunks
        ]
        sections = []
        key_points = []
        enough_source_material = len(chunks) >= 2
        if enough_source_material:
            for index, chunk in enumerate(chunks[:5], start=1):
                snippet = re.sub(r"\s+", " ", chunk["text"]).strip()[:350]
                if not snippet:
                    continue
                sections.append({
                    "heading": f"Основний фрагмент {index}",
                    "summary": snippet,
                    "source_refs": [chunk["chunk_id"]],
                })
                key_points.append({"text": snippet[:260], "source_refs": [chunk["chunk_id"]]})
        term_pairs = []
        joined = "\n".join(c["text"] for c in chunks)
        for match in re.finditer(r"(?m)([А-ЯІЇЄҐA-Z][\wА-Яа-яІіЇїЄєҐґ -]{1,50})\s+[—–:-]\s+([^\n.]{15,180})", joined):
            term = match.group(1).strip()
            definition = match.group(2).strip()
            source = next((c["chunk_id"] for c in chunks if term.lower() in c["text"].lower()), chunks[0]["chunk_id"])
            term_pairs.append({"term": term[:120], "definition": definition[:650], "source_refs": [source]})
            if len(term_pairs) == 8:
                break
        questions = [
            "Яка головна тема документа?",
            "Які ключові положення або етапи описано в матеріалі?",
            "Які терміни та визначення варто запам’ятати?",
        ] if chunks else []
        content = {
            "title": Path(request.filename).stem.replace("_", " ")[:180] or "Навчальний конспект",
            "short_summary": (
                "Документ містить замало інформації для побудови повного конспекту. Додайте розгорнутіший матеріал і перевірте його за першоджерелом."
                if not enough_source_material else
                "Демонстраційний результат підставного провайдера. Це не відповідь реальної мовної моделі. "
                "Наведені нижче фрагменти показують, як застосунок пов’язує тези з джерелами."
            ),
            "sections": sections,
            "key_points": key_points,
            "terms": term_pairs,
            "review_questions": questions,
            "insufficient_data": not enough_source_material,
            "missing": ["Для повного конспекту потрібно додати більше змістовного тексту."] if not enough_source_material else [],
            "warnings": (["Недостатньо джерельного матеріалу для повного конспекту."] if not enough_source_material else []) + ["Використано MOCK-провайдер: текст фрагментів наведено для демонстрації повного сценарію, а не як результат Gemini."],
        }
        raw = json.dumps(content, ensure_ascii=False)
        elapsed = int((time.perf_counter() - started) * 1000)
        return ProviderResponse(
            content=raw,
            model_name="mock-deterministic-v1",
            provider_kind="mock",
            input_tokens=max(1, sum(len(m["content"]) for m in request.messages) // 4),
            output_tokens=max(1, len(raw) // 4),
            latency_ms=elapsed,
            cost_usd=0.0,
            metadata={"demo_only": True},
        )
