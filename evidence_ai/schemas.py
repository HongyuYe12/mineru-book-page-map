from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .models import DocumentStatus, JobStatus


class DocumentRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    filename: str
    title: str | None
    status: DocumentStatus
    page_count: int | None
    error: str | None
    created_at: datetime


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    document_id: uuid.UUID
    status: JobStatus
    stage: str
    progress: float
    error: str | None
    updated_at: datetime


class UploadResult(BaseModel):
    document: DocumentRead
    job: JobRead | None
    duplicate: bool = False


class SearchRequest(BaseModel):
    query: str = Field(min_length=2, max_length=1000)
    document_ids: list[uuid.UUID] = Field(default_factory=list)
    mode: Literal["bm25", "vector", "hybrid"] = "hybrid"
    rerank: bool = True
    limit: int = Field(default=8, ge=1, le=30)


class Citation(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document: str
    section: str | None
    page_from: int
    page_to: int
    quote: str
    score: float


class SearchResponse(BaseModel):
    query: str
    mode: str
    elapsed_ms: float
    results: list[Citation]


class AnswerRequest(SearchRequest):
    max_citations: int = Field(default=5, ge=1, le=10)


class AnswerResponse(BaseModel):
    question: str
    answer: str
    citations: list[Citation]
    confidence: float = Field(ge=0, le=1)
    refused: bool
    refusal_reason: str | None = None
    elapsed_ms: float
    retrieval_mode: str


class FeedbackCreate(BaseModel):
    question: str
    answer: str
    useful: bool
    comment: str | None = None
    retrieval_trace: dict = Field(default_factory=dict)


class FeedbackRead(BaseModel):
    id: uuid.UUID
