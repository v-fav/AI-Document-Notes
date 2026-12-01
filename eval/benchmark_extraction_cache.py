from __future__ import annotations

import argparse
import json
import statistics
import time
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.ingestion.extract import extract_pages
from app.reliability.cache import PageExtractionCache


def timed_extract(path: Path, extension: str) -> tuple[object, float]:
    started = time.perf_counter()
    value = extract_pages(path, extension, settings)
    return value, (time.perf_counter() - started) * 1000


def main() -> None:
    parser = argparse.ArgumentParser(description="Порівняння extraction без кешу та з кешем на тому самому файлі")
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    path = args.file.resolve()
    if not path.is_file():
        raise SystemExit(f"Файл не знайдено: {path}")
    extension = path.suffix.lower()
    payload = path.read_bytes()

    uncached = [timed_extract(path, extension)[1] for _ in range(max(2, args.repeat))]
    cache = PageExtractionCache(ttl_seconds=900, max_entries=2)
    key = cache.make_key(payload, extension, max_pages=settings.max_pages, max_text_chars=settings.max_text_chars)
    extracted, cold_ms = timed_extract(path, extension)
    cache.set(key, extracted)
    started = time.perf_counter()
    cached_result = cache.get(key)
    warm_ms = (time.perf_counter() - started) * 1000
    if cached_result is None:
        raise RuntimeError("Кеш не повернув щойно записаний результат")

    uncached_median = statistics.median(uncached)
    report = {
        "file_sha256_key_prefix": key[:12],
        "uncached_runs": len(uncached),
        "uncached_median_ms": round(uncached_median, 2),
        "cache_cold_fill_ms": round(cold_ms, 2),
        "cache_warm_hit_ms": round(warm_ms, 2),
        "speedup_vs_uncached_median": round(uncached_median / max(warm_ms, 0.001), 2),
        "cache_stats": cache.stats(),
        "scope_note": "Вимірюється лише детерміноване вилучення тексту, не виклик Gemini; кеш генерації моделі навмисно не використовується.",
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
