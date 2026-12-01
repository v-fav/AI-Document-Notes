from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator


class Database:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.init_db()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self.path, timeout=20, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        try:
            yield con
            con.commit()
        finally:
            con.close()

    def init_db(self) -> None:
        with self.connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    document_id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    extension TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    page_count INTEGER,
                    char_count INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
                    status TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    progress INTEGER NOT NULL DEFAULT 0,
                    request_id TEXT NOT NULL,
                    detail_level TEXT NOT NULL DEFAULT 'standard',
                    provider_kind TEXT,
                    model_name TEXT,
                    error_json TEXT,
                    cancel_requested INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_jobs_document ON jobs(document_id);
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL REFERENCES documents(document_id) ON DELETE CASCADE,
                    text TEXT NOT NULL,
                    page INTEGER,
                    start_char INTEGER NOT NULL,
                    end_char INTEGER NOT NULL,
                    embedding_json TEXT
                );
                CREATE TABLE IF NOT EXISTS summary_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE,
                    version INTEGER NOT NULL,
                    payload_json TEXT NOT NULL,
                    edited INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    UNIQUE(job_id, version)
                );
                CREATE TABLE IF NOT EXISTS idempotency (
                    idempotency_key TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL REFERENCES jobs(job_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS pending_actions (
                    action_id TEXT PRIMARY KEY,
                    action_type TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS budget_usage (
                    usage_date TEXT PRIMARY KEY,
                    calls INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS provider_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    provider_kind TEXT NOT NULL,
                    model_name TEXT NOT NULL,
                    prompt_version TEXT NOT NULL,
                    context_manifest_json TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    latency_ms INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )

    def create_document(self, data: dict[str, Any]) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO documents
                (document_id, original_name, stored_path, extension, size_bytes, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (data["document_id"], data["original_name"], data["stored_path"], data["extension"], data["size_bytes"], data["created_at"]),
            )

    def update_document_stats(self, document_id: str, page_count: int | None, char_count: int) -> None:
        with self.connect() as con:
            con.execute("UPDATE documents SET page_count=?, char_count=? WHERE document_id=?", (page_count, char_count, document_id))

    def get_document(self, document_id: str) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute("SELECT * FROM documents WHERE document_id=?", (document_id,)).fetchone()
            return dict(row) if row else None

    def create_job(self, data: dict[str, Any], idempotency_key: str | None = None) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO jobs
                (job_id, document_id, status, stage, progress, request_id, detail_level, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (data["job_id"], data["document_id"], data.get("status", "queued"), data.get("stage", "queued"), data.get("progress", 0), data["request_id"], data.get("detail_level", "standard"), data["created_at"], data["updated_at"]),
            )
            if idempotency_key:
                con.execute("INSERT INTO idempotency(idempotency_key, job_id) VALUES (?, ?)", (idempotency_key, data["job_id"]))

    def get_job_by_idempotency(self, key: str) -> str | None:
        with self.connect() as con:
            row = con.execute("SELECT job_id FROM idempotency WHERE idempotency_key=?", (key,)).fetchone()
            return str(row["job_id"]) if row else None

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as con:
            row = con.execute(
                """SELECT j.*, d.original_name, d.stored_path, d.extension, d.size_bytes, d.page_count, d.char_count
                FROM jobs j JOIN documents d ON d.document_id=j.document_id WHERE j.job_id=?""",
                (job_id,),
            ).fetchone()
            if not row:
                return None
            result = dict(row)
            if result.get("error_json"):
                result["error"] = json.loads(result.pop("error_json"))
            else:
                result.pop("error_json", None)
            return result

    def update_job(self, job_id: str, **fields: Any) -> None:
        allowed = {"status", "stage", "progress", "provider_kind", "model_name", "error_json", "cancel_requested", "updated_at"}
        updates = [(key, value) for key, value in fields.items() if key in allowed]
        if not updates:
            return
        updates.append(("updated_at", datetime.now(timezone.utc).isoformat()))
        set_sql = ", ".join(f"{key}=?" for key, _ in updates)
        with self.connect() as con:
            con.execute(f"UPDATE jobs SET {set_sql} WHERE job_id=?", [v for _, v in updates] + [job_id])

    def save_chunks(self, document_id: str, chunks: list[dict[str, Any]]) -> None:
        with self.connect() as con:
            con.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
            con.executemany(
                """INSERT INTO chunks(chunk_id, document_id, text, page, start_char, end_char)
                VALUES (?, ?, ?, ?, ?, ?)""",
                [(c["chunk_id"], document_id, c["text"], c.get("page"), c["start_char"], c["end_char"]) for c in chunks],
            )

    def get_chunks(self, document_id: str) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT * FROM chunks WHERE document_id=? ORDER BY start_char", (document_id,)).fetchall()
            return [dict(row) for row in rows]

    def save_summary(self, job_id: str, payload: dict[str, Any], edited: bool = False) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            row = con.execute("SELECT COALESCE(MAX(version), 0) AS v FROM summary_versions WHERE job_id=?", (job_id,)).fetchone()
            version = int(row["v"]) + 1
            con.execute(
                "INSERT INTO summary_versions(job_id, version, payload_json, edited, created_at) VALUES (?, ?, ?, ?, ?)",
                (job_id, version, json.dumps(payload, ensure_ascii=False), 1 if edited else 0, now),
            )
            con.execute("UPDATE jobs SET updated_at=? WHERE job_id=?", (now, job_id))
        return version

    def get_summary(self, job_id: str, version: int | None = None) -> dict[str, Any] | None:
        with self.connect() as con:
            if version is None:
                row = con.execute("SELECT * FROM summary_versions WHERE job_id=? ORDER BY version DESC LIMIT 1", (job_id,)).fetchone()
            else:
                row = con.execute("SELECT * FROM summary_versions WHERE job_id=? AND version=?", (job_id, version)).fetchone()
            if not row:
                return None
            payload = json.loads(row["payload_json"])
            payload["version"] = row["version"]
            payload["edited"] = bool(row["edited"])
            return payload

    def list_summary_versions(self, job_id: str) -> list[dict[str, Any]]:
        with self.connect() as con:
            rows = con.execute("SELECT version, edited, created_at FROM summary_versions WHERE job_id=? ORDER BY version", (job_id,)).fetchall()
            return [{**dict(row), "edited": bool(row["edited"])} for row in rows]

    def get_summary_version(self, job_id: str, version: int) -> dict[str, Any] | None:
        return self.get_summary(job_id, version)

    def list_recent_jobs(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return a compact, safe-to-display activity history (never stored file paths)."""
        limit = max(1, min(int(limit), 50))
        with self.connect() as con:
            rows = con.execute(
                """SELECT j.job_id, j.document_id, d.original_name, j.status, j.stage, j.progress,
                          j.provider_kind, j.model_name, j.request_id, j.created_at, j.updated_at,
                          (SELECT MAX(sv.version) FROM summary_versions sv WHERE sv.job_id=j.job_id) AS latest_version,
                          (SELECT sv.edited FROM summary_versions sv WHERE sv.job_id=j.job_id ORDER BY sv.version DESC LIMIT 1) AS latest_edited,
                          (SELECT sv.payload_json FROM summary_versions sv WHERE sv.job_id=j.job_id ORDER BY sv.version DESC LIMIT 1) AS latest_payload
                   FROM jobs j JOIN documents d ON d.document_id=j.document_id
                   ORDER BY j.updated_at DESC, j.created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)

            raw_payload = item.pop("latest_payload", None)
            payload = json.loads(raw_payload) if raw_payload else None

            item["has_result"] = payload is not None
            item["summary_title"] = (payload or {}).get("content", {}).get("title")
            item["latest_edited"] = bool(item.get("latest_edited"))

            items.append(item)
        return items

    def create_pending_delete(self, action_id: str, document_id: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            document = con.execute(
                "SELECT original_name FROM documents WHERE document_id=?", (document_id,),
            ).fetchone()
            if not document:
                return None
            jobs_count = int(con.execute(
                "SELECT COUNT(*) FROM jobs WHERE document_id=?", (document_id,),
            ).fetchone()[0])
            versions_count = int(con.execute(
                """SELECT COUNT(*) FROM summary_versions sv
                   JOIN jobs j ON j.job_id=sv.job_id WHERE j.document_id=?""",
                (document_id,),
            ).fetchone()[0])
            con.execute(
                """INSERT INTO pending_actions
                   (action_id, action_type, document_id, status, created_at, updated_at)
                   VALUES (?, 'delete_document', ?, 'awaiting_confirmation', ?, ?)""",
                (action_id, document_id, now, now),
            )
        return {
            "action_id": action_id,
            "document_id": document_id,
            "status": "awaiting_confirmation",
            "document_name": str(document["original_name"]),
            "jobs_count": jobs_count,
            "versions_count": versions_count,
            "message": "Підтвердіть видалення документа, усіх завдань і збережених версій.",
        }

    def cancel_pending_action(self, action_id: str) -> dict[str, Any] | None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            row = con.execute("SELECT * FROM pending_actions WHERE action_id=?", (action_id,)).fetchone()
            if not row:
                return None
            if row["status"] == "awaiting_confirmation":
                con.execute(
                    "UPDATE pending_actions SET status='cancelled', updated_at=? WHERE action_id=?",
                    (now, action_id),
                )
            return {"action_id": action_id, "status": "cancelled" if row["status"] != "confirmed" else "confirmed"}

    def confirm_delete_action(self, action_id: str) -> tuple[dict[str, Any] | None, list[str], bool]:
        """Atomically consume a pending delete confirmation; repeated confirms are idempotent."""
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as con:
            action = con.execute("SELECT * FROM pending_actions WHERE action_id=?", (action_id,)).fetchone()
            if not action:
                return None, [], False
            if action["status"] == "confirmed":
                return json.loads(action["result_json"] or "{}"), [], True
            if action["status"] != "awaiting_confirmation":
                return {"action_id": action_id, "status": action["status"]}, [], False

            created_at = datetime.fromisoformat(action["created_at"])
            if datetime.now(timezone.utc) - created_at > timedelta(minutes=10):
                con.execute(
                    "UPDATE pending_actions SET status='expired', updated_at=? WHERE action_id=?",
                    (now, action_id),
                )
                return {"action_id": action_id, "status": "expired"}, [], False

            document_id = str(action["document_id"])
            rows = con.execute("SELECT stored_path FROM documents WHERE document_id=?", (document_id,)).fetchall()
            paths = [str(row["stored_path"]) for row in rows]
            result = {
                "action_id": action_id,
                "document_id": document_id,
                "status": "confirmed",
                "deleted": bool(rows),
            }
            # The action record is deliberately not linked by a foreign key: it must
            # remain available so a repeated confirmation returns the same result.
            con.execute(
                """UPDATE pending_actions SET status='confirmed', result_json=?, updated_at=?
                   WHERE action_id=? AND status='awaiting_confirmation'""",
                (json.dumps(result, ensure_ascii=False), now, action_id),
            )
            con.execute("DELETE FROM documents WHERE document_id=?", (document_id,))
        return result, paths, False

    def reserve_usage_call(self, max_calls: int, max_cost_usd: float) -> tuple[int, float] | None:
        """Atomically reserve one model call before it is sent to a provider."""
        date = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as con:
            con.execute("INSERT OR IGNORE INTO budget_usage(usage_date, calls, cost_usd) VALUES (?, 0, 0)", (date,))
            row = con.execute("SELECT calls, cost_usd FROM budget_usage WHERE usage_date=?", (date,)).fetchone()
            calls, cost = int(row["calls"]), float(row["cost_usd"])
            if (max_calls > 0 and calls >= max_calls) or (max_cost_usd > 0 and cost >= max_cost_usd):
                return None
            calls += 1
            con.execute("UPDATE budget_usage SET calls=? WHERE usage_date=?", (calls, date))
            return calls, cost

    def add_usage_cost(self, cost_usd: float) -> tuple[int, float]:
        date = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as con:
            con.execute("INSERT OR IGNORE INTO budget_usage(usage_date, calls, cost_usd) VALUES (?, 0, 0)", (date,))
            con.execute("UPDATE budget_usage SET cost_usd=cost_usd+? WHERE usage_date=?", (float(cost_usd), date))
            row = con.execute("SELECT calls, cost_usd FROM budget_usage WHERE usage_date=?", (date,)).fetchone()
            return int(row["calls"]), float(row["cost_usd"])

    def get_usage(self) -> tuple[int, float]:
        date = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as con:
            row = con.execute("SELECT calls, cost_usd FROM budget_usage WHERE usage_date=?", (date,)).fetchone()
            return (int(row["calls"]), float(row["cost_usd"])) if row else (0, 0.0)

    def log_provider_call(self, data: dict[str, Any]) -> None:
        with self.connect() as con:
            con.execute(
                """INSERT INTO provider_logs
                (request_id, provider_kind, model_name, prompt_version, context_manifest_json,
                 input_tokens, output_tokens, latency_ms, cost_usd, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (data["request_id"], data["provider_kind"], data["model_name"], data["prompt_version"], json.dumps(data["context_manifest"], ensure_ascii=False), data.get("input_tokens", 0), data.get("output_tokens", 0), data.get("latency_ms", 0), data.get("cost_usd", 0), datetime.now(timezone.utc).isoformat()),
            )

    def cancel_job(self, job_id: str) -> bool:
        with self.connect() as con:
            row = con.execute("SELECT status FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            if not row:
                return False
            if row["status"] in {"queued", "processing"}:
                con.execute("UPDATE jobs SET cancel_requested=1, updated_at=? WHERE job_id=?", (datetime.now(timezone.utc).isoformat(), job_id))
                return True
            return False

    def is_cancel_requested(self, job_id: str) -> bool:
        with self.connect() as con:
            row = con.execute("SELECT cancel_requested FROM jobs WHERE job_id=?", (job_id,)).fetchone()
            return bool(row["cancel_requested"]) if row else True

    def delete_document(self, document_id: str) -> list[str] | None:
        with self.connect() as con:
            row = con.execute("SELECT stored_path FROM documents WHERE document_id=?", (document_id,)).fetchone()
            if not row:
                return None
            paths = [str(row["stored_path"])]
            con.execute("DELETE FROM documents WHERE document_id=?", (document_id,))
            return paths

    def recover_interrupted_jobs(self) -> int:
        with self.connect() as con:
            rows = con.execute("SELECT job_id, request_id FROM jobs WHERE status IN ('queued','processing')").fetchall()
            ids = [row["job_id"] for row in rows]
            for row in rows:
                con.execute(
                    "UPDATE jobs SET status='failed', stage='failed', error_json=?, updated_at=? WHERE job_id=?",
                    (json.dumps({
                        "kind": "worker_interrupted",
                        "message": "Обробку було перервано після перезапуску сервера.",
                        "retryable": True,
                        "request_id": row["request_id"],
                    }, ensure_ascii=False), datetime.now(timezone.utc).isoformat(), row["job_id"]),
                )
            return len(ids)
