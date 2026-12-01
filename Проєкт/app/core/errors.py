from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

# Closed operational error catalogue used by the API, tests and docs/reliability.md.
ERROR_CONTRACTS: dict[str, dict[str, Any]] = {
    # Request / input validation
    "validation_error": {"status": 422, "retryable": False, "retry_after": "not-applicable"},
    "auth_required": {"status": 401, "retryable": False, "retry_after": "not-applicable"},
    "unsupported_format": {"status": 415, "retryable": False, "retry_after": "not-applicable"},
    "invalid_file": {"status": 415, "retryable": False, "retry_after": "not-applicable"},
    "file_too_large": {"status": 413, "retryable": False, "retry_after": "not-applicable"},
    "page_limit": {"status": 413, "retryable": False, "retry_after": "not-applicable"},
    "text_limit": {"status": 413, "retryable": False, "retry_after": "not-applicable"},
    "empty_file": {"status": 422, "retryable": False, "retry_after": "not-applicable"},
    "document_unreadable": {"status": 422, "retryable": False, "retry_after": "not-applicable"},
    "context_budget": {"status": 422, "retryable": False, "retry_after": "not-applicable"},
    # Jobs, results and confirmation flow
    "not_found": {"status": 404, "retryable": False, "retry_after": "not-applicable"},
    "result_not_found": {"status": 404, "retryable": False, "retry_after": "not-applicable"},
    "result_not_ready": {"status": 409, "retryable": True, "retry_after": "not-applicable"},
    "job_in_progress": {"status": 409, "retryable": False, "retry_after": "not-applicable"},
    "not_retryable": {"status": 409, "retryable": False, "retry_after": "not-applicable"},
    "confirmation_required": {"status": 409, "retryable": False, "retry_after": "not-applicable"},
    "action_not_pending": {"status": 409, "retryable": False, "retry_after": "not-applicable"},
    "action_already_confirmed": {"status": 409, "retryable": False, "retry_after": "not-applicable"},
    # Reliability / provider contract
    "timeout": {"status": 504, "retryable": True, "retry_after": "optional"},
    "unavailable": {"status": 503, "retryable": True, "retry_after": "optional"},
    "provider_unavailable": {"status": 503, "retryable": True, "retry_after": "optional"},
    "provider_busy": {"status": 503, "retryable": True, "retry_after": "required"},
    "rate_limit": {"status": 429, "retryable": True, "retry_after": "required"},
    "client_rate_limit": {"status": 429, "retryable": False, "retry_after": "required"},
    "budget": {"status": 429, "retryable": False, "retry_after": "not-applicable"},
    "auth": {"status": 503, "retryable": False, "retry_after": "not-applicable"},
    "bad_request": {"status": 502, "retryable": False, "retry_after": "not-applicable"},
    "provider_error": {"status": 502, "retryable": False, "retry_after": "not-applicable"},
    "invalid_output": {"status": 502, "retryable": False, "retry_after": "not-applicable"},
    "ai_disabled": {"status": 503, "retryable": False, "retry_after": "not-applicable"},
    "configuration_error": {"status": 500, "retryable": False, "retry_after": "not-applicable"},
    "storage_unavailable": {"status": 503, "retryable": True, "retry_after": "optional"},
    "recorded_not_found": {"status": 503, "retryable": False, "retry_after": "not-applicable"},
    "recording_invalid": {"status": 500, "retryable": False, "retry_after": "not-applicable"},
    "worker_interrupted": {"status": 503, "retryable": True, "retry_after": "not-applicable"},
    "internal": {"status": 500, "retryable": False, "retry_after": "not-applicable"},
}


@dataclass
class AppError(Exception):
    kind: str
    message: str
    status_code: int = 400
    retryable: bool = False
    fields: dict[str, str] = field(default_factory=dict)
    retry_after: int | None = None

    def __str__(self) -> str:
        return self.message


def error_payload(error: AppError, request_id: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "error": {
            "kind": error.kind,
            "message": error.message,
            "retryable": error.retryable,
            "request_id": request_id,
        }
    }
    if error.fields:
        body["error"]["fields"] = error.fields
    if error.retry_after is not None:
        body["error"]["retry_after"] = error.retry_after
    return body
