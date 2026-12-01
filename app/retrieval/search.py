from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from app.observability import log_event

STOPWORDS = {
    "або", "але", "для", "його", "яка", "який", "які", "цього", "також", "може", "можуть",
    "після", "перед", "через", "коли", "якщо", "тому", "було", "бути", "вони", "вона", "воно",
    "цей", "ця", "ці", "від", "до", "при", "над", "під", "між", "that", "this", "with", "from",
    "have", "has", "are", "was", "were", "and", "the", "for", "into", "than", "then", "their",
}


def tokenize(text: str) -> list[str]:
    return [token.lower() for token in re.findall(r"[\wА-Яа-яІіЇїЄєҐґ'-]+", text, flags=re.UNICODE) if len(token) > 1 and token.lower() not in STOPWORDS]


def document_query(text: str, chunks: list[dict[str, Any]]) -> str:
    headings = re.findall(r"(?m)^\s*(?:\d+(?:\.\d+)*[.)]?\s+)?([A-ZА-ЯІЇЄҐ][^\n]{2,110})\s*$", text)
    terms = Counter(tokenize(text))
    frequent = [word for word, _ in terms.most_common(24)]
    return " ".join((headings[:8] + frequent)[:40]) or "основні положення документа визначення висновки"


def bm25_scores(query: str, chunks: list[dict[str, Any]]) -> list[tuple[int, float]]:
    query_terms = tokenize(query)
    docs = [tokenize(chunk["text"]) for chunk in chunks]
    if not docs:
        return []
    avgdl = sum(map(len, docs)) / max(len(docs), 1)
    n = len(docs)
    df: Counter[str] = Counter()
    for doc in docs:
        df.update(set(doc))
    scores: list[tuple[int, float]] = []
    k1, b = 1.5, 0.75
    for index, doc in enumerate(docs):
        counts = Counter(doc)
        score = 0.0
        dl = len(doc)
        for term in query_terms:
            freq = counts.get(term, 0)
            if not freq:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1 - b + b * dl / max(avgdl, 1))
            score += idf * (freq * (k1 + 1)) / denom
        scores.append((index, score))
    return sorted(scores, key=lambda item: item[1], reverse=True)


def _semantic_scores(query: str, chunks: list[dict[str, Any]], model_name: str) -> list[tuple[int, float]] | None:
    try:
        from sentence_transformers import SentenceTransformer
        import numpy as np

        model = SentenceTransformer(model_name, model_kwargs={"local_files_only": True})
        query_vec = model.encode([f"query: {query}"], normalize_embeddings=True)[0]
        passage_vecs = model.encode([f"passage: {c['text']}" for c in chunks], normalize_embeddings=True)
        sims = np.dot(passage_vecs, query_vec)
        return sorted([(i, float(value)) for i, value in enumerate(sims)], key=lambda x: x[1], reverse=True)
    except Exception as exc:
        # The optional embedding model may be absent or unavailable. This is a
        # controlled degradation to lexical BM25, never an ungrounded model answer.
        log_event(30, "embedding_component_unavailable", stage="retrieval", dependency="local_embeddings", kind="embedding_unavailable", fallback=True, exception_type=type(exc).__name__)
        return None


def hybrid_search(query: str, chunks: list[dict[str, Any]], top_k: int = 5, enable_embeddings: bool = False, embedding_model: str = "intfloat/multilingual-e5-small") -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not chunks:
        return [], {"method": "bm25", "semantic_enabled": False, "warning": "empty_chunks"}
    lexical = bm25_scores(query, chunks)
    semantic = _semantic_scores(query, chunks, embedding_model) if enable_embeddings else None
    ranks: dict[int, float] = {}
    for rank, (idx, _) in enumerate(lexical, start=1):
        ranks[idx] = ranks.get(idx, 0.0) + 0.55 / (60 + rank)
    if semantic:
        for rank, (idx, _) in enumerate(semantic, start=1):
            ranks[idx] = ranks.get(idx, 0.0) + 0.45 / (60 + rank)
    ranked = sorted(ranks.items(), key=lambda item: item[1], reverse=True)
    selected = [chunks[idx] for idx, _ in ranked[:top_k]]
    manifest = {
        "method": "hybrid_bm25_e5" if semantic else "bm25",
        "semantic_enabled": bool(semantic),
        "embedding_model": embedding_model if semantic else None,
        "lexical_candidates": min(len(lexical), top_k),
        "semantic_candidates": min(len(semantic), top_k) if semantic else 0,
        "top_k": len(selected),
    }
    if enable_embeddings and not semantic:
        manifest["warning"] = "embeddings_unavailable_or_failed; BM25 used for this request"
    return selected, manifest
