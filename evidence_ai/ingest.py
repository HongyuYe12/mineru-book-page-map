from __future__ import annotations

import json
import re
import traceback
import uuid
from pathlib import Path

from qdrant_client import QdrantClient
from qdrant_client import models as qmodels
from redis import Redis
from sqlalchemy import delete

import mineru_book

from .chunking import chunk_markdown
from .config import get_settings
from .database import SessionLocal, create_schema
from .models import Chunk, Document, DocumentStatus, IngestJob, JobStatus
from .retrieval import SearchEngine

QUEUE_NAME = "ingest:queue"


def enqueue(job_id: uuid.UUID) -> None:
    settings = get_settings()
    Redis.from_url(settings.redis_url, decode_responses=True).lpush(
        QUEUE_NAME, str(job_id)
    )


def _title(markdown: str, fallback: str) -> str:
    match = re.search(r"^#\s+(.+?)\s*$", markdown, re.MULTILINE)
    return match.group(1).strip() if match else fallback


def _update_job(job_id: uuid.UUID, *, stage: str, progress: float) -> None:
    with SessionLocal() as session:
        job = session.get(IngestJob, job_id)
        if job:
            job.stage = stage
            job.progress = progress
            job.status = JobStatus.running
            session.commit()


def process_job(job_id: uuid.UUID) -> None:
    settings = get_settings()
    with SessionLocal() as session:
        job = session.get(IngestJob, job_id)
        if not job:
            return
        document = session.get(Document, job.document_id)
        if not document:
            return
        job.status = JobStatus.running
        job.stage = "ocr"
        job.progress = 0.05
        document.status = DocumentStatus.processing
        document.error = None
        session.commit()
        source_path = Path(document.source_path)
        document_id = document.id

    try:
        output_dir = settings.data_dir / "processed" / str(document_id)
        output_dir.mkdir(parents=True, exist_ok=True)
        mineru_root = output_dir / "mineru_raw"
        mineru_root.mkdir(parents=True, exist_ok=True)
        log = mineru_book.run_mineru(
            source_path,
            mineru_root,
            settings.mineru_command,
            settings.mineru_backend,
        )
        _update_job(job_id, stage="page_mapping", progress=0.55)
        report = mineru_book.write_outputs(
            source_path,
            output_dir,
            mineru_root,
            log=log,
            command=settings.mineru_command,
            backend=settings.mineru_backend,
        )
        index, _ = mineru_book.load_index(output_dir)
        markdown_path = Path(index["markdown"])
        markdown = markdown_path.read_text(encoding="utf-8", errors="replace")
        drafts = chunk_markdown(markdown)
        if not drafts:
            raise RuntimeError("MinerU produced no page-mapped text chunks")
        _update_job(job_id, stage="indexing", progress=0.75)

        qdrant = QdrantClient(url=settings.qdrant_url)
        if qdrant.collection_exists(settings.qdrant_collection):
            qdrant.delete(
                collection_name=settings.qdrant_collection,
                points_selector=qmodels.FilterSelector(
                    filter=qmodels.Filter(
                        must=[
                            qmodels.FieldCondition(
                                key="document_id",
                                match=qmodels.MatchValue(value=str(document_id)),
                            )
                        ]
                    )
                ),
                wait=True,
            )

        with SessionLocal() as session:
            document = session.get(Document, document_id)
            job = session.get(IngestJob, job_id)
            assert document is not None and job is not None
            session.execute(delete(Chunk).where(Chunk.document_id == document_id))
            chunks = [
                Chunk(
                    document_id=document_id,
                    ordinal=draft.ordinal,
                    section=draft.section,
                    page_from=draft.page_from,
                    page_to=draft.page_to,
                    text=draft.text,
                    token_count=draft.token_count,
                    content_hash=draft.content_hash,
                    metadata_json={"markdown": str(markdown_path)},
                )
                for draft in drafts
            ]
            session.add_all(chunks)
            session.flush()
            SearchEngine(session, settings=settings, qdrant=qdrant).index_chunks(
                chunks, document
            )
            document.title = _title(markdown, source_path.stem)
            document.page_count = int(index["page_count"])
            document.status = DocumentStatus.ready
            job.status = JobStatus.succeeded
            job.stage = "complete"
            job.progress = 1.0
            session.commit()
        print(
            json.dumps(
                {"job_id": str(job_id), "verification": report}, ensure_ascii=False
            ),
            flush=True,
        )
    except Exception as exc:
        with SessionLocal() as session:
            job = session.get(IngestJob, job_id)
            if job:
                job.status = JobStatus.failed
                job.stage = "failed"
                job.error = str(exc)
                document = session.get(Document, job.document_id)
                if document:
                    document.status = DocumentStatus.failed
                    document.error = str(exc)
                session.commit()
        traceback.print_exc()


def run_worker() -> None:
    create_schema()
    settings = get_settings()
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    print("Evidence worker ready", flush=True)
    while True:
        item = redis.brpop(QUEUE_NAME, timeout=10)
        if item:
            _, raw_job_id = item
            process_job(uuid.UUID(raw_job_id))


if __name__ == "__main__":
    run_worker()
