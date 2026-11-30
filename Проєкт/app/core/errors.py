from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
