from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import httpx


def request_url(base: str, path: str) -> str:
    return urljoin(base.rstrip("/") + "/", path.lstrip("/"))


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Smoke-check deployed StudyNotes AI: health, version, access and optional real AI flow."
    )
    parser.add_argument("base_url", help="Base URL, e.g. https://your-service.onrender.com")
    parser.add_argument(
        "--file",
        help="Optional PDF/DOCX/TXT for an authenticated end-to-end AI check. "
             "Use only a public or synthetic document.",
    )
    parser.add_argument("--timeout", type=int, default=120, help="Maximum seconds to wait for an AI job.")
    args = parser.parse_args()

    token = os.getenv("DEMO_TOKEN", "").strip()
    headers = {"X-Demo-Token": token} if token else {}

    with httpx.Client(timeout=30.0, follow_redirects=True) as client:
        health_response = client.get(request_url(args.base_url, "/health"))
        health_response.raise_for_status()
        health = health_response.json()
        assert health.get("ready") is True, f"Service is not ready: {health}"
        print(f"[OK] health: ready={health.get('ready')} status={health.get('status')}")

        version_response = client.get(request_url(args.base_url, "/version"))
        version_response.raise_for_status()
        version = version_response.json()
        for field in ("app_version", "commit", "provider", "model", "prompt_version", "schema_version"):
            assert field in version, f"/version is missing {field}"
        print(
            "[OK] version: "
            f"commit={version.get('commit')} provider={version.get('provider')} "
            f"model={version.get('model')} prompt={version.get('prompt_version')}"
        )

        ui_response = client.get(request_url(args.base_url, "/api/ui-config"))
        ui_response.raise_for_status()
        ui_config = ui_response.json()
        assert ui_config.get("accepted_extensions") == [".pdf", ".docx", ".txt"]
        print("[OK] UI config and supported file formats")

        protected = client.get(request_url(args.base_url, "/api/v1/history"))
        if ui_config.get("requires_auth"):
            assert protected.status_code == 401, (
                "Protected API unexpectedly accepted a request without X-Demo-Token."
            )
            assert protected.json().get("error", {}).get("kind") == "auth_required"
            print("[OK] protected API rejects a request without access token")
            if not token:
                print("[INFO] Set DEMO_TOKEN in the environment to check authenticated API routes.")
                if args.file:
                    raise RuntimeError("--file requires DEMO_TOKEN when the deployment has authentication enabled.")
                return 0
        else:
            protected.raise_for_status()
            print("[WARN] API auth is not enabled; do not expose this instance publicly.")

        history = client.get(request_url(args.base_url, "/api/v1/history"), headers=headers)
        history.raise_for_status()
        print("[OK] authenticated history route")

        if not args.file:
            print("[INFO] AI scenario skipped. Pass --file with a safe test document to run it.")
            return 0

        file_path = Path(args.file)
        if not file_path.is_file():
            raise FileNotFoundError(file_path)
        mime = {
            ".pdf": "application/pdf",
            ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ".txt": "text/plain",
        }.get(file_path.suffix.lower())
        if not mime:
            raise ValueError("Supported smoke-test files: PDF, DOCX, TXT.")

        with file_path.open("rb") as stream:
            accepted = client.post(
                request_url(args.base_url, "/api/v1/documents/analyze"),
                headers={**headers, "Idempotency-Key": f"smoke-{time.time_ns()}"},
                files={"file": (file_path.name, stream, mime)},
                data={"output_language": "uk", "detail_level": "short"},
                timeout=60.0,
            )
        assert accepted.status_code == 202, f"Analyze returned {accepted.status_code}: {accepted.text}"
        job_id = accepted.json()["job_id"]
        print(f"[OK] AI job accepted: {job_id}")

        deadline = time.monotonic() + max(10, args.timeout)
        while time.monotonic() < deadline:
            job_response = client.get(
                request_url(args.base_url, f"/api/v1/jobs/{job_id}"), headers=headers
            )
            job_response.raise_for_status()
            job = job_response.json()
            if job.get("status") == "completed":
                result_response = client.get(
                    request_url(args.base_url, f"/api/v1/jobs/{job_id}/result"), headers=headers
                )
                result_response.raise_for_status()
                result = result_response.json()
                assert result.get("content"), "Completed job has no structured content."
                assert result.get("provider_kind") or job.get("provider_kind"), "Provider provenance is missing."
                print(
                    "[OK] AI scenario completed: "
                    f"provider={job.get('provider_kind')} model={job.get('model_name')}"
                )
                return 0
            if job.get("status") == "failed":
                raise RuntimeError(f"AI job failed: {job.get('error')}")
            time.sleep(2)

        raise TimeoutError(f"AI job {job_id} did not finish within {args.timeout} seconds.")

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"[FAIL] {type(exc).__name__}: {exc}", file=sys.stderr)
        raise SystemExit(1)
