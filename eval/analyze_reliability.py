from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    # Nearest-rank percentile, also used for the documented PR15 p95 estimate.
    index = max(0, math.ceil(q * len(ordered)) - 1)
    return round(ordered[index], 2)


def read_events(path: Path) -> list[dict]:
    events = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict):
            events.append(item)
    return events


def analyze(events: list[dict]) -> dict:
    stage_durations: dict[str, list[float]] = defaultdict(list)
    provider_attempt_failures: Counter[str] = Counter()
    terminal_job_failures: Counter[str] = Counter()
    request_retry_scheduled: set[str] = set()
    request_success_after_retry: set[str] = set()
    retries_seen: set[str] = set()
    costs_by_day: dict[str, float] = defaultdict(float)
    attempts_by_request: Counter[str] = Counter()
    cache_hits = cache_misses = 0

    for event in events:
        name = event.get("event")
        request_id = str(event.get("request_id") or "")
        duration = event.get("duration_ms")
        if isinstance(duration, (int, float)):
            if name == "analysis_stage_completed":
                stage_durations[str(event.get("stage", "unknown"))].append(float(duration))
            elif name in {"provider_attempt_succeeded", "provider_attempt_failed"}:
                stage_durations["provider_attempt"].append(float(duration))
        if name == "provider_attempt_started":
            attempts_by_request[request_id] += 1
        if name == "provider_attempt_failed":
            provider_attempt_failures[str(event.get("kind", "unknown"))] += 1
        if name == "analysis_failed":
            terminal_job_failures[str(event.get("kind", "unknown"))] += 1
        if name == "provider_retry_scheduled":
            request_retry_scheduled.add(request_id)
            retries_seen.add(request_id)
        if name == "provider_attempt_succeeded" and request_id in retries_seen:
            request_success_after_retry.add(request_id)
        if name == "extraction_cache_hit":
            cache_hits += 1
        if name == "extraction_cache_miss":
            cache_misses += 1
        if name == "provider_attempt_succeeded":
            try:
                day = datetime.fromisoformat(str(event["timestamp"]).replace("Z", "+00:00")).date().isoformat()
                costs_by_day[day] += float(event.get("cost_usd") or 0.0)
            except (KeyError, TypeError, ValueError):
                pass

    retries_rescued = len(request_retry_scheduled & request_success_after_retry)
    cache_total = cache_hits + cache_misses
    return {
        "events": len(events),
        "duration_ms_by_stage": {
            stage: {"count": len(values), "p50": percentile(values, 0.50), "p95": percentile(values, 0.95)}
            for stage, values in sorted(stage_durations.items())
        },
        "provider_attempt_failures_by_kind": dict(sorted(provider_attempt_failures.items())),
        "terminal_job_failures_by_kind": dict(sorted(terminal_job_failures.items())),
        "retries_scheduled": len(request_retry_scheduled),
        "requests_with_success_after_retry": retries_rescued,
        "max_provider_attempts_for_one_request": max(attempts_by_request.values(), default=0),
        "extraction_cache": {
            "hits": cache_hits,
            "misses": cache_misses,
            "hit_rate": round(cache_hits / cache_total, 4) if cache_total else None,
        },
        "known_cost_usd_by_day": {day: round(value, 8) for day, value in sorted(costs_by_day.items())},
        "cost_note": "Сума враховує лише успішні виклики, для яких провайдер повернув вартість; нуль не означає безкоштовний тариф.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Аналіз JSONL-журналу ПР18")
    parser.add_argument("--log", type=Path, default=Path("logs/app.jsonl"))
    parser.add_argument("--output", type=Path, help="Необов'язковий шлях для JSON-звіту")
    args = parser.parse_args()
    if not args.log.exists():
        raise SystemExit(f"Файл журналу не знайдено: {args.log}")
    report = analyze(read_events(args.log))
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    print(rendered)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
