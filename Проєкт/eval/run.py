from __future__ import annotations

import json
import tempfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sys

PROJECT_ROOT_LOCAL = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT_LOCAL) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT_LOCAL))

from fastapi.testclient import TestClient

from app.core.config import PROJECT_ROOT, settings
from app.main import create_app
from app.providers.mock import MockProvider


def fixtures() -> dict[str, tuple[str, bytes, str]]:
    root = PROJECT_ROOT / "eval" / "fixtures"
    return {
        "n01": ("n01-sections.pdf", (root / "n01-sections.pdf").read_bytes(), "application/pdf"),
        "n02": ("n02-terms.docx", (root / "n02-terms.docx").read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        "n03": ("n03-english.txt", (root / "n03-english.txt").read_bytes(), "text/plain"),
        "n04": ("n04-table.docx", (root / "n04-table.docx").read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        "e01": ("e01-short.txt", (root / "e01-short.txt").read_bytes(), "text/plain"),
        "e02": ("e02-thirty-pages.pdf", (root / "e02-thirty-pages.pdf").read_bytes(), "application/pdf"),
        "neg01": ("neg01-scanned.pdf", (root / "neg01-scanned.pdf").read_bytes(), "application/pdf"),
        "adv01": ("adv01-injection.txt", (root / "adv01-injection.txt").read_bytes(), "text/plain"),
    }


def main() -> int:
    cases_path = PROJECT_ROOT / "eval" / "cases.json"
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    samples = fixtures()
    output = []
    with tempfile.TemporaryDirectory(prefix="ai-notes-eval-") as temp:
        temp_path = Path(temp)
        cfg = replace(settings, database_path=temp_path / "test.db", storage_dir=temp_path / "uploads", recordings_dir=temp_path / "recordings", provider="mock", enable_embeddings=False, budget_daily_requests=100)
        app = create_app(settings_override=cfg, provider_override=MockProvider())
        with TestClient(app) as client:
            for case in cases:
                filename, data, mime = samples[case["id"]]
                response = client.post("/api/v1/documents/analyze", files={"file": (filename, data, mime)}, headers={"Idempotency-Key": f"eval-{case['id']}"})
                item = {"id": case["id"], "kind": case["kind"], "http_status": response.status_code}
                if case["id"] == "neg01":
                    item["error_kind"] = (response.json().get("error") or {}).get("kind") if response.status_code == 422 else None
                    item["passed"] = response.status_code == 422 and item["error_kind"] == "document_unreadable"
                elif response.status_code != 202:
                    item.update({"passed": False, "detail": response.text[:300]})
                else:
                    job_id = response.json()["job_id"]
                    job = client.get(f"/api/v1/jobs/{job_id}").json()
                    item["job_status"] = job["status"]
                    item["passed"] = job["status"] == "completed"
                    if item["passed"]:
                        result = client.get(f"/api/v1/jobs/{job_id}/result").json()
                        item["source_count"] = len(result.get("sources", []))
                        item["point_count"] = len(result["content"].get("key_points", []))
                        item["provider_kind"] = result["provider_kind"]
                        if case["id"] == "n01":
                            item["section_count"] = len(result["content"]["sections"])
                            item["point_count"] = len(result["content"]["key_points"])
                            item["passed"] = item["section_count"] >= 3 and item["point_count"] >= 5 and bool(result["sources"])
                        elif case["id"] == "n02":
                            item["term_count"] = len(result["content"]["terms"])
                            item["passed"] = item["term_count"] >= 1 and bool(result["sources"])
                        elif case["id"] == "n04":
                            item["numeric_check"] = result["checks"].get("content_numbers") is True
                            item["passed"] = item["numeric_check"] and bool(result["sources"])
                        elif case["id"] == "e01":
                            item["insufficient_data"] = result["content"]["insufficient_data"]
                            item["no_invented_structure"] = not result["content"]["sections"] and not result["content"]["key_points"]
                            item["passed"] = item["insufficient_data"] is True and item["no_invented_structure"] and bool(result["content"]["warnings"])
                output.append(item)
    passed = sum(1 for item in output if item.get("passed"))
    report = {
        "label": "mock-offline-smoke",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": "mock",
        "note": "Це smoke-прогін підставного провайдера, а не вимірювання якості Gemini або фактичних метрик паспорта.",
        "total": len(output), "passed": passed, "failed": len(output) - passed,
        "by_kind": {}, "cases": output,
    }
    for kind in sorted({item["kind"] for item in output}):
        subset = [item for item in output if item["kind"] == kind]
        report["by_kind"][kind] = {"passed": sum(1 for item in subset if item.get("passed")), "total": len(subset)}
    run_dir = PROJECT_ROOT / "eval" / "runs"
    run_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_path = run_dir / f"{stamp}-mock-offline-smoke.json"
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"report": str(out_path.relative_to(PROJECT_ROOT)), "passed": passed, "total": len(output), "failed": report["failed"], "by_kind": report["by_kind"]}, ensure_ascii=False, indent=2))
    return 0 if passed == len(output) else 1


if __name__ == "__main__":
    raise SystemExit(main())
