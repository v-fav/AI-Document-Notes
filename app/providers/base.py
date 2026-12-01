from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ProviderRequest:
    messages: list[dict[str, str]]
    model: str
    temperature: float
    max_output_tokens: int
    response_schema: dict[str, Any]
    response_mode: str
    request_id: str
    chunks: list[dict[str, Any]]
    filename: str
    detail_level: str
    timeout_seconds: float | None = None
    prompt_version: str | None = None
    schema_version: str = "summary-v1"


@dataclass
class ProviderResponse:
    content: str
    model_name: str
    provider_kind: str
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    cost_usd: float = 0.0
    provider_request_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    def generate(self, request: ProviderRequest) -> ProviderResponse:
        ...
