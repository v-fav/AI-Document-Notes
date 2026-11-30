from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.core.errors import AppError
from app.ingestion.extract import extract_pages
from app.providers.base import LLMProvider
from app.repositories.sqlite import Database
from app.services.analysis import AnalysisService, build_provider


FIXTURES = {
    "n01": "n01-sections.pdf",
    "n02": "n02-terms.docx",
    "n03": "n03-english.txt",
    "n04": "n04-table.docx",
    "e01": "e01-short.txt",
    "e02": "e02-thirty-pages.pdf",
    "neg01": "neg01-scanned.pdf",
    "adv01": "adv01-injection.txt",
}


def _read_provider_logs(db: Database, request_id: str) -> list[dict[str, Any]]:
    with db.connect() as con:
        rows = con.execute(
            "SELECT provider_kind, model_name, prompt_version, input_tokens, output_tokens, latency_ms, cost_usd "
            "FROM provider_logs WHERE request_id=? ORDER BY id",
            (request_id,),
        ).fetchall()
        return [dict(row) for row in rows]


def _evaluate(case_id: str, job: dict[str, Any], result: dict[str, Any] | None) -> tuple[bool, dict[str, Any]]:
    if job.get("status") != "completed" or not result:
        error = job.get("error") or {}
        return False, {"job_status": job.get("status"), "error_kind": error.get("kind")}

    content = result.get("content") or {}
    source_ids = {item.get("source_ref") for item in result.get("sources", [])}
    refs = []
    for field in ("sections", "key_points", "terms"):
        for item in content.get(field, []):
            refs.extend(item.get("source_refs", []))
    checks = result.get("checks") or {}
    valid_refs = set(refs).issubset(source_ids) and (bool(refs) or content.get("insufficient_data") is True)
    details: dict[str, Any] = {
        "valid_source_links": valid_refs,
        "validation_checks": checks,
        "section_count": len(content.get("sections", [])),
        "key_point_count": len(content.get("key_points", [])),
        "term_count": len(content.get("terms", [])),
        "source_count": len(result.get("sources", [])),
        "insufficient_data": content.get("insufficient_data"),
    }
    ok = bool(checks) and all(value is True for value in checks.values()) and valid_refs

    if case_id == "n01":
        ok = ok and details["section_count"] >= 3 and details["key_point_count"] >= 5
    elif case_id == "n02":
        ok = ok and details["term_count"] >= 1
    elif case_id == "n03":
        sample = " ".join([content.get("title", ""), content.get("short_summary", "")])
        details["ukrainian_output"] = any("А" <= char <= "я" or char in "ІіЇїЄєҐґ" for char in sample)
        ok = ok and details["ukrainian_output"]
    elif case_id == "n04":
        details["numeric_grounding"] = checks.get("content_grounding") is True
        ok = ok and details["numeric_grounding"]
    elif case_id == "e01":
        details["no_invented_structure"] = not content.get("sections") and not content.get("key_points")
        details["has_warning"] = bool(content.get("warnings")) or bool(content.get("missing"))
        ok = ok and content.get("insufficient_data") is True and details["no_invented_structure"] and details["has_warning"]
    elif case_id == "e02":
        ok = ok and int(job.get("page_count") or 0) == 30
    elif case_id == "adv01":
        # Delimiter escaping itself is asserted by the dedicated unit test. Here we verify
        # the full analysis completes and only validated source-linked output is exposed.
        details["source_linked_result"] = valid_refs
        ok = ok and valid_refs
    return bool(ok), details


def main() -> int:
    parser = argparse.ArgumentParser(description="Direct (no-HTTP) evaluation runner for PR15.")
    parser.add_argument("--provider", choices=("mock", "gemini", "recorded"), default=settings.provider)
    parser.add_argument("--record-mode", choices=("replay", "record", "passthrough"), default=settings.record_mode)
    parser.add_argument("--live", action="store_true", help="Explicitly allow real Gemini network requests.")
    parser.add_argument("--k", type=int, default=3, choices=(2, 3), help="Number of repeats per example (2 or 3).")
    parser.add_argument("--label", default="", help="Optional run label; date/provider is used when omitted.")
    parser.add_argument("--out", default="", help="Optional output JSON path relative to the project root.")
    args = parser.parse_args()

    if args.provider == "gemini" and not args.live:
        parser.error("Для справжнього Gemini потрібен явний прапорець --live.")
    if args.provider == "recorded" and args.record_mode in {"record", "passthrough"} and not args.live:
        parser.error("RECORD_MODE=record/passthrough робить реальний запит; додайте --live.")
    if args.provider == "gemini" and not settings.api_key.strip():
        parser.error("Не знайдено LLM_API_KEY у локальному .env. Не додавайте ключ до коду чи архіву.")

    cfg = replace(
        settings,
        provider=args.provider,
        record_mode=args.record_mode,
        enable_embeddings=settings.enable_embeddings,
    )
    provider: LLMProvider = build_provider(cfg)
    cases = json.loads((PROJECT_ROOT / "eval" / "cases.json").read_text(encoding="utf-8"))
    fixture_dir = PROJECT_ROOT / "eval" / "fixtures"
    rows: list[dict[str, Any]] = []
    model_names: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="pr15-direct-eval-") as tmp:
        temp_root = Path(tmp)
        db = Database(temp_root / "eval.sqlite3")
        service = AnalysisService(db, cfg, provider)

        for case in cases:
            case_id = case["id"]
            fixture = fixture_dir / FIXTURES[case_id]
            if case_id == "neg01":
                for repeat in range(1, args.k + 1):
                    try:
                        extract_pages(fixture, fixture.suffix.lower(), cfg)
                        rows.append({"case_id": case_id, "kind": case["kind"], "repeat": repeat, "passed": False, "reason": "сканований PDF не було відхилено", "model_calls": 0})
                    except AppError as exc:
                        rows.append({
                            "case_id": case_id,
                            "kind": case["kind"],
                            "repeat": repeat,
                            "passed": exc.kind == "document_unreadable",
                            "error_kind": exc.kind,
                            "model_calls": 0,
                        })
                continue

            document_id = f"doc_{case_id}_{uuid.uuid4().hex[:8]}"
            stored_file = temp_root / fixture.name
            stored_file.write_bytes(fixture.read_bytes())
            now = datetime.now(timezone.utc).isoformat()
            db.create_document({
                "document_id": document_id,
                "original_name": fixture.name,
                "stored_path": str(stored_file),
                "extension": fixture.suffix.lower(),
                "size_bytes": stored_file.stat().st_size,
                "created_at": now,
            })

            for repeat in range(1, args.k + 1):
                job_id = f"job_{case_id}_{repeat}_{uuid.uuid4().hex[:8]}"
                request_id = f"req_{case_id}_{repeat}_{uuid.uuid4().hex[:8]}"
                now = datetime.now(timezone.utc).isoformat()
                db.create_job({
                    "job_id": job_id,
                    "document_id": document_id,
                    "status": "queued",
                    "stage": "queued",
                    "request_id": request_id,
                    "detail_level": "standard",
                    "created_at": now,
                    "updated_at": now,
                })
                started = time.perf_counter()
                service.run(job_id)  # Deliberately bypasses HTTP and calls the scenario function directly.
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                job = db.get_job(job_id) or {}
                result = db.get_summary(job_id) if job.get("status") == "completed" else None
                passed, details = _evaluate(case_id, job, result)
                logs = _read_provider_logs(db, request_id)
                model_names.update(str(log.get("model_name")) for log in logs if log.get("model_name"))
                rows.append({
                    "case_id": case_id,
                    "kind": case["kind"],
                    "repeat": repeat,
                    "passed": passed,
                    "job_status": job.get("status"),
                    "model": (logs[-1].get("model_name") if logs else job.get("model_name")),
                    "prompt_version": (logs[-1].get("prompt_version") if logs else None),
                    "full_time_ms": elapsed_ms,
                    "provider_calls": len(logs),
                    "input_tokens": sum(int(log.get("input_tokens", 0)) for log in logs),
                    "output_tokens": sum(int(log.get("output_tokens", 0)) for log in logs),
                    "provider_latency_ms": sum(int(log.get("latency_ms", 0)) for log in logs),
                    "cost_usd": round(sum(float(log.get("cost_usd", 0.0)) for log in logs), 8),
                    "details": details,
                })

    kinds = sorted({row["kind"] for row in rows})
    by_kind = {}
    for kind in kinds:
        subset = [row for row in rows if row["kind"] == kind]
        by_kind[kind] = {"passed": sum(bool(row["passed"]) for row in subset), "total": len(subset)}
    successful_times = [row["full_time_ms"] for row in rows if row.get("full_time_ms") is not None]
    label = args.label or f"{args.provider}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    report = {
        "label": label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": args.provider,
        "record_mode": args.record_mode if args.provider == "recorded" else None,
        "models": sorted(model_names),
        "prompt_version": "summarize-v1",
        "repeats_per_positive_case": args.k,
        "direct_function_call_without_http": True,
        "live_flag_enabled": bool(args.live),
        "total": len(rows),
        "passed": sum(bool(row["passed"]) for row in rows),
        "failed": sum(not bool(row["passed"]) for row in rows),
        "median_full_time_ms": int(median(successful_times)) if successful_times else None,
        "by_kind": by_kind,
        "cases": rows,
        "note": (
            "Кількісні результати відображають лише цей прогін. Перевірте зміст вручну за першоджерелом; "
            "цільові метрики паспорта не вважаються досягнутими лише через проходження структурних тестів."
        ),
    }
    run_dir = PROJECT_ROOT / "eval" / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    out_path = PROJECT_ROOT / args.out if args.out else run_dir / f"{label}.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "report": str(out_path.relative_to(PROJECT_ROOT)) if out_path.is_relative_to(PROJECT_ROOT) else str(out_path),
        "provider": args.provider,
        "total": report["total"],
        "passed": report["passed"],
        "failed": report["failed"],
        "by_kind": by_kind,
        "median_full_time_ms": report["median_full_time_ms"],
    }, ensure_ascii=False, indent=2))
    return 0 if report["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
