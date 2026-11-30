from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SummarySection(StrictModel):
    heading: str = Field(min_length=1, max_length=180)
    summary: str = Field(min_length=1, max_length=1500)
    source_refs: list[str] = Field(min_length=1, max_length=5)


class KeyPoint(StrictModel):
    text: str = Field(min_length=1, max_length=700)
    source_refs: list[str] = Field(min_length=1, max_length=5)


class TermDefinition(StrictModel):
    term: str = Field(min_length=1, max_length=120)
    definition: str = Field(min_length=1, max_length=700)
    source_refs: list[str] = Field(min_length=1, max_length=5)


class SourceItem(StrictModel):
    source_ref: str = Field(min_length=1, max_length=80)
    page: int | None = Field(default=None, ge=1)
    excerpt: str = Field(min_length=1, max_length=1200)


class SummaryContent(StrictModel):
    title: str = Field(min_length=1, max_length=180)
    short_summary: str = Field(min_length=1, max_length=3000)
    sections: list[SummarySection] = Field(max_length=12)
    key_points: list[KeyPoint] = Field(max_length=30)
    terms: list[TermDefinition] = Field(max_length=20)
    review_questions: list[str] = Field(max_length=15)
    insufficient_data: bool
    missing: list[str] = Field(max_length=12)
    warnings: list[str] = Field(max_length=12)

    @field_validator("review_questions")
    @classmethod
    def clean_questions(cls, value: list[str]) -> list[str]:
        return [item.strip()[:400] for item in value if item and item.strip()]


class SummaryEnvelope(StrictModel):
    document_id: str
    job_id: str
    created_at: datetime
    version: int = 1
    edited: bool = False
    provider_kind: Literal["main", "fallback", "cache", "degraded", "mock", "recorded"]
    model_name: str
    prompt_version: str
    checks: dict[str, bool]
    sources: list[SourceItem]
    content: SummaryContent


class AnalyzeAccepted(StrictModel):
    document_id: str
    job_id: str
    status: str
    request_id: str
    created_at: datetime


class HistoryItem(StrictModel):
    job_id: str
    document_id: str
    original_name: str
    status: Literal["queued", "processing", "completed", "failed", "cancelled"]
    stage: str
    progress: int = Field(ge=0, le=100)
    provider_kind: str | None = None
    model_name: str | None = None
    request_id: str
    created_at: datetime
    updated_at: datetime
    has_result: bool = False
    latest_version: int | None = None
    latest_edited: bool = False
    summary_title: str | None = None


class DeleteConfirmation(StrictModel):
    action_id: str
    document_id: str
    status: Literal["awaiting_confirmation"]
    document_name: str
    jobs_count: int
    versions_count: int
    message: str


class JobStatus(StrictModel):
    document_id: str
    job_id: str
    original_name: str
    status: Literal["queued", "processing", "completed", "failed", "cancelled"]
    stage: str
    progress: int = Field(ge=0, le=100)
    request_id: str
    provider_kind: str | None = None
    model_name: str | None = None
    error: dict | None = None
    created_at: datetime
    updated_at: datetime


class EditSummaryRequest(StrictModel):
    title: str = Field(min_length=1, max_length=180)
    short_summary: str = Field(min_length=1, max_length=3000)
    sections: list[SummarySection] = Field(max_length=12)
    key_points: list[KeyPoint] = Field(max_length=30)
    terms: list[TermDefinition] = Field(max_length=20)
    review_questions: list[str] = Field(max_length=15)
    insufficient_data: bool
    missing: list[str] = Field(max_length=12)
    warnings: list[str] = Field(max_length=12)


class RetryRequest(StrictModel):
    detail_level: Literal["short", "standard", "detailed"] = "standard"
