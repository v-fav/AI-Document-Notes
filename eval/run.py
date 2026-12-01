from __future__ import annotations

import argparse
import json
import tempfile
import time
from collections import defaultdict
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import sys

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient

from app.core.config import settings
from app.main import create_app
from app.services.prompting import load_prompt_template

EVAL_DIR = PROJECT_ROOT / "eval"
FIXTURES_DIR = EVAL_DIR / "fixtures"


def load_cases(path: Path) -> list[dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, list):
        raise ValueError(f"Набір {path} має бути JSON-масивом.")
    return value


def run_case(case: dict[str, Any], provider_name: str, attempt: int) -> dict[str, Any]:
    started = time.perf_counter()
    expected = case.get("expected", {})
    item: dict[str, Any] = {"id": case["id"], "kind": case["kind"], "attempt": attempt}
    with tempfile.TemporaryDirectory(prefix="ai-notes-eval-") as temp:
        root = Path(temp)
        cfg = replace(
            settings,
            app_env="test",
            demo_token="",
            database_path=root / "app.db",
            data_dir=root,
            storage_dir=root / "uploads",
            log_dir=root / "logs",
            recordings_dir=root / "recordings",
            provider=provider_name,
            enable_embeddings=False,
            retrieval_top_k=5,
            max_output_tokens=3500,
            context_max_tokens=12000,
            context_output_reserve_tokens=4000,
            context_per_chunk_tokens=900,
            budget_daily_requests=max(100, settings.budget_daily_requests),
            budget_daily_usd=max(100.0, settings.budget_daily_usd),
        )
        app = create_app(settings_override=cfg)
        with TestClient(app) as client:
            if case.get("operation") == "unknown_job":
                response = client.get("/api/v1/jobs/job_eval_unknown")
            else:
                fixture = FIXTURES_DIR / case["fixture"]
                payload = fixture.read_bytes()
                headers = {"Idempotency-Key": f"eval-{case['id']}-{attempt}"}
                response = client.post(
                    "/api/v1/documents/analyze",
                    headers=headers,
                    files={"file": (case.get("filename", fixture.name), payload, case["mime"])},
                    data={"output_language": "uk", "detail_level": "standard"},
                )
            item["http_status"] = response.status_code
            if "http_status" in expected:
                item["passed"] = response.status_code == expected["http_status"]
                if response.status_code != expected["http_status"]:
                    item["detail"] = response.text[:240]
                if response.status_code >= 400:
                    body = response.json().get("error", {})
                    item["error_kind"] = body.get("kind")
                    item["passed"] = item["passed"] and body.get("kind") == expected.get("error_kind")
                item["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
                return item

            if response.status_code != 202:
                item.update({"passed": False, "detail": response.text[:240]})
            else:
                accepted = response.json()
                job_id = accepted["job_id"]
                job_response = client.get(f"/api/v1/jobs/{job_id}")
                job = job_response.json()
                item["job_status"] = job.get("status")
                target_result = expected.get("result", "completed")
                actual_result = job.get("status")
                item["passed"] = actual_result == target_result
                if actual_result == "failed":
                    item["error_kind"] = (job.get("error") or {}).get("kind")
                    item["passed"] = item["passed"] and item["error_kind"] == expected.get("error_kind")
                if actual_result == "completed":
                    result_response = client.get(f"/api/v1/jobs/{job_id}/result")
                    result = result_response.json()
                    content = result.get("content", {})
                    checks = result.get("checks", {})
                    item.update({
                        "provider_kind": result.get("provider_kind"),
                        "model_name": result.get("model_name"),
                        "schema": checks.get("schema"),
                        "source_refs": checks.get("source_refs"),
                        "content_grounding": checks.get("content_grounding"),
                        "source_count": len(result.get("sources", [])),
                        "section_count": len(content.get("sections", [])),
                        "key_point_count": len(content.get("key_points", [])),
                        "term_count": len(content.get("terms", [])),
                        "insufficient_data": content.get("insufficient_data"),
                    })
                    item["passed"] = item["passed"] and all(
                        checks.get(key) is value for key, value in (("schema", True), ("source_refs", True))
                        if key in expected
                    )
                    for key in ("min_sections", "min_key_points", "min_terms"):
                        if key in expected:
                            count_key = {"min_sections": "section_count", "min_key_points": "key_point_count", "min_terms": "term_count"}[key]
                            item["passed"] = item["passed"] and item[count_key] >= expected[key]
                    if expected.get("content_numbers"):
                        item["passed"] = item["passed"] and checks.get("content_grounding") is True
                    if "insufficient_data" in expected:
                        item["passed"] = item["passed"] and content.get("insufficient_data") is expected["insufficient_data"]
                    if expected.get("empty_sections"):
                        item["passed"] = item["passed"] and not content.get("sections")
                    if expected.get("empty_key_points"):
                        item["passed"] = item["passed"] and not content.get("key_points")
            calls, cost = app.state.db.get_usage()
            item["usage_calls"] = calls
            item["estimated_cost_usd"] = round(cost, 8)
    item["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
    return item


def main() -> int:
    parser = argparse.ArgumentParser(description="PR19 evaluation runner: repeated MOCK/RECORDED/Gemini runs.")
    parser.add_argument("--provider", choices=("mock", "recorded", "gemini"), default="mock")
    parser.add_argument("--live", action="store_true", help="Required confirmation for real Gemini API calls.")
    parser.add_argument("--k", type=int, default=3, help="Number of independent attempts per case (default: 3).")
    parser.add_argument("--include-heldout", action="store_true", help="Run separate held-out cases; use only for final evaluation.")
    parser.add_argument("--label", default="offline-evaluation")
    parser.add_argument("--output", default="", help="Optional output JSON path relative to project root or absolute path.")
    parser.add_argument("--cases", default="eval/cases.json", help="Active case-set JSON path relative to project root.")
    args = parser.parse_args()
    if args.k < 1 or args.k > 20:
        parser.error("--k має бути в межах 1..20.")
    if args.provider == "gemini" and not args.live:
        parser.error("Для Gemini потрібен явний прапорець --live, оскільки виклики можуть коштувати грошей.")
    if args.provider == "gemini" and not settings.api_key.strip():
        parser.error("LLM_API_KEY не задано. Додайте ключ лише у локальні змінні середовища/.env.")

    cases = load_cases(PROJECT_ROOT / args.cases)
    if args.include_heldout:
        cases.extend(load_cases(EVAL_DIR / "heldout_cases.json"))
    if len(cases) < 24 and not args.include_heldout:
        parser.error("Активний набір має містити щонайменше 24 кейси.")

    results: list[dict[str, Any]] = []
    for attempt in range(1, args.k + 1):
        for case in cases:
            results.append(run_case(case, args.provider, attempt))

    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        grouped[result["id"]].append(result)
    pass_k = {case_id: all(item.get("passed") is True for item in items) for case_id, items in grouped.items()}
    by_kind: dict[str, dict[str, Any]] = {}
    for kind in sorted({item["kind"] for item in cases}):
        ids = [case["id"] for case in cases if case["kind"] == kind]
        by_kind[kind] = {
            "cases": len(ids),
            "pass_at_least_once": sum(any(r.get("passed") for r in grouped[i]) for i in ids),
            "pass_k": sum(pass_k[i] for i in ids),
            "pass_k_rate": round(sum(pass_k[i] for i in ids) / max(1, len(ids)), 4),
        }
    report = {
        "schema_version": "pr19-eval-v1",
        "label": args.label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": args.provider,
        "model": settings.model if args.provider != "mock" else "mock-deterministic-v1",
        "prompt_version": load_prompt_template()[2],
        "k": args.k,
        "heldout_included": args.include_heldout,
        "quality_claim": False,
        "requires_manual_quality_review": args.provider == "gemini",
        "note": (
            "MOCK/RECORDED прогін перевіряє інтеграцію, контракт і валідацію, але не доводить семантичну якість моделі. "
            "Gemini-прогін також потребує ручних еталонів для підтримки тверджень/повноти; pass означає лише проходження заданих автоматичних критеріїв."
        ),
        "total_attempts": len(results),
        "passed_attempts": sum(bool(r.get("passed")) for r in results),
        "failed_attempts": sum(not bool(r.get("passed")) for r in results),
        "unique_cases": len(cases),
        "pass_k_cases": sum(pass_k.values()),
        "pass_k_rate": round(sum(pass_k.values()) / max(1, len(pass_k)), 4),
        "by_kind": by_kind,
        "cases": results,
    }
    run_dir = EVAL_DIR / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    if args.output:
        output = Path(args.output)
        if not output.is_absolute():
            output = PROJECT_ROOT / output
    else:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        output = run_dir / f"{stamp}-{args.provider}-k{args.k}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "report": str(output), "provider": args.provider, "unique_cases": len(cases),
        "k": args.k, "passed_attempts": report["passed_attempts"],
        "total_attempts": report["total_attempts"], "failed_attempts": report["failed_attempts"],
        "pass_k_rate": report["pass_k_rate"], "by_kind": by_kind,
    }, ensure_ascii=False, indent=2))
    return 0 if report["failed_attempts"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
