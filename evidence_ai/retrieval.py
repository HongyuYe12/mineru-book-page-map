from __future__ import annotations

import hashlib
import json
import math
import time
import uuid
from dataclasses import asdict, dataclass
from functools import lru_cache

import numpy as np
from qdrant_client import QdrantClient
from qdrant_client import models as qmodels
from rank_bm25 import BM25Okapi
from redis import Redis
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import Settings, get_settings
from .models import Chunk, Document, DocumentStatus
from .text import lexical_coverage, search_tokens


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    document: str
    section: str | None
    page_from: int
    page_to: int
    text: str
    score: float
    bm25_score: float = 0.0
    vector_score: float = 0.0
    rerank_score: float | None = None


class ModelProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._embedding = None
        self._reranker = None

    @property
    def embedding(self):
        if self._embedding is None:
            from sentence_transformers import SentenceTransformer

            self._embedding = SentenceTransformer(
                self.settings.embedding_model,
                device=self.settings.embedding_device,
            )
        return self._embedding

    @property
    def reranker(self):
        if self._reranker is None:
            from sentence_transformers import CrossEncoder

            self._reranker = CrossEncoder(
                self.settings.reranker_model,
                device=self.settings.embedding_device,
            )
        return self._reranker

    def encode_passages(self, texts: list[str]) -> np.ndarray:
        values = [f"passage: {text}" for text in texts]
        return np.asarray(self.embedding.encode(values, normalize_embeddings=True))

    def encode_query(self, query: str) -> np.ndarray:
        return np.asarray(
            self.embedding.encode([f"query: {query}"], normalize_embeddings=True)
        )[0]

    def rerank(self, query: str, texts: list[str]) -> list[float]:
        values = self.reranker.predict([(query, text) for text in texts])
        return [float(value) for value in values]


@lru_cache
def get_models() -> ModelProvider:
    return ModelProvider(get_settings())


def sigmoid(value: float) -> float:
    if value >= 0:
        factor = math.exp(-value)
        return 1 / (1 + factor)
    factor = math.exp(value)
    return factor / (1 + factor)


def reciprocal_rank_fusion(rankings: list[list[str]], k: int = 60) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for rank, item_id in enumerate(ranking, start=1):
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank)
    return scores


class SearchEngine:
    def __init__(
        self,
        session: Session,
        settings: Settings | None = None,
        qdrant: QdrantClient | None = None,
        redis: Redis | None = None,
        models: ModelProvider | None = None,
    ):
        self.session = session
        self.settings = settings or get_settings()
        self.qdrant = qdrant or QdrantClient(url=self.settings.qdrant_url)
        self.redis = redis or Redis.from_url(
            self.settings.redis_url, decode_responses=True
        )
        self.models = models or get_models()

    def ensure_collection(self, vector_size: int) -> None:
        if not self.qdrant.collection_exists(self.settings.qdrant_collection):
            self.qdrant.create_collection(
                collection_name=self.settings.qdrant_collection,
                vectors_config=qmodels.VectorParams(
                    size=vector_size, distance=qmodels.Distance.COSINE
                ),
            )

    def index_chunks(self, chunks: list[Chunk], document: Document) -> None:
        if not chunks:
            return
        vectors = self.models.encode_passages([chunk.text for chunk in chunks])
        self.ensure_collection(int(vectors.shape[1]))
        points = [
            qmodels.PointStruct(
                id=str(chunk.id),
                vector=vector.tolist(),
                payload={
                    "document_id": str(document.id),
                    "document": document.title or document.filename,
                    "section": chunk.section,
                    "page_from": chunk.page_from,
                    "page_to": chunk.page_to,
                },
            )
            for chunk, vector in zip(chunks, vectors, strict=True)
        ]
        self.qdrant.upsert(
            collection_name=self.settings.qdrant_collection, points=points, wait=True
        )
        self.redis.incr("index:version")

    def _corpus(self, document_ids: list[uuid.UUID]) -> list[tuple[Chunk, Document]]:
        statement = (
            select(Chunk, Document)
            .join(Document, Chunk.document_id == Document.id)
            .where(Document.status == DocumentStatus.ready)
            .order_by(Document.id, Chunk.ordinal)
        )
        if document_ids:
            statement = statement.where(Document.id.in_(document_ids))
        return list(self.session.execute(statement).all())

    def _bm25(
        self, query: str, corpus: list[tuple[Chunk, Document]], limit: int
    ) -> list[RetrievedChunk]:
        if not corpus:
            return []
        tokenized = [search_tokens(chunk.text) for chunk, _ in corpus]
        engine = BM25Okapi(tokenized)
        scores = engine.get_scores(search_tokens(query))
        order = np.argsort(scores)[::-1][:limit]
        results: list[RetrievedChunk] = []
        for index in order:
            score = float(scores[int(index)])
            if score <= 0:
                continue
            chunk, document = corpus[int(index)]
            results.append(self._result(chunk, document, score=score, bm25_score=score))
        return results

    def _vector(
        self, query: str, document_ids: list[uuid.UUID], limit: int
    ) -> list[RetrievedChunk]:
        if not self.qdrant.collection_exists(self.settings.qdrant_collection):
            return []
        vector = self.models.encode_query(query).tolist()
        query_filter = None
        if document_ids:
            query_filter = qmodels.Filter(
                must=[
                    qmodels.FieldCondition(
                        key="document_id",
                        match=qmodels.MatchAny(
                            any=[str(item) for item in document_ids]
                        ),
                    )
                ]
            )
        response = self.qdrant.query_points(
            collection_name=self.settings.qdrant_collection,
            query=vector,
            query_filter=query_filter,
            limit=limit,
            with_payload=True,
        )
        point_ids = [uuid.UUID(str(point.id)) for point in response.points]
        if not point_ids:
            return []
        rows = self.session.execute(
            select(Chunk, Document).join(Document).where(Chunk.id.in_(point_ids))
        ).all()
        by_id = {str(chunk.id): (chunk, document) for chunk, document in rows}
        results: list[RetrievedChunk] = []
        for point in response.points:
            pair = by_id.get(str(point.id))
            if pair:
                results.append(
                    self._result(
                        *pair, score=float(point.score), vector_score=float(point.score)
                    )
                )
        return results

    @staticmethod
    def _result(
        chunk: Chunk,
        document: Document,
        score: float,
        bm25_score: float = 0.0,
        vector_score: float = 0.0,
    ) -> RetrievedChunk:
        return RetrievedChunk(
            chunk_id=str(chunk.id),
            document_id=str(document.id),
            document=document.title or document.filename,
            section=chunk.section,
            page_from=chunk.page_from,
            page_to=chunk.page_to,
            text=chunk.text,
            score=score,
            bm25_score=bm25_score,
            vector_score=vector_score,
        )

    def _cache_key(
        self,
        query: str,
        document_ids: list[uuid.UUID],
        mode: str,
        rerank: bool,
        limit: int,
    ) -> str:
        version = self.redis.get("index:version") or "0"
        payload = json.dumps(
            [
                query,
                sorted(str(item) for item in document_ids),
                mode,
                rerank,
                limit,
                version,
            ],
            ensure_ascii=False,
        )
        return "search:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def search(
        self,
        query: str,
        document_ids: list[uuid.UUID],
        mode: str = "hybrid",
        rerank: bool = True,
        limit: int = 8,
    ) -> tuple[list[RetrievedChunk], float]:
        started = time.perf_counter()
        cache_key = self._cache_key(query, document_ids, mode, rerank, limit)
        cached = self.redis.get(cache_key)
        if cached:
            results = [RetrievedChunk(**item) for item in json.loads(cached)]
            return results, (time.perf_counter() - started) * 1000

        candidate_limit = max(limit, self.settings.retrieval_limit)
        corpus = self._corpus(document_ids)
        bm25 = (
            self._bm25(query, corpus, candidate_limit)
            if mode in {"bm25", "hybrid"}
            else []
        )
        vector = (
            self._vector(query, document_ids, candidate_limit)
            if mode in {"vector", "hybrid"}
            else []
        )
        if mode == "bm25":
            candidates = bm25
        elif mode == "vector":
            candidates = vector
        else:
            fused = reciprocal_rank_fusion(
                [[item.chunk_id for item in bm25], [item.chunk_id for item in vector]]
            )
            merged = {item.chunk_id: item for item in [*bm25, *vector]}
            for item in bm25:
                merged[item.chunk_id].bm25_score = item.bm25_score
            for item in vector:
                merged[item.chunk_id].vector_score = item.vector_score
            candidates = sorted(
                merged.values(), key=lambda item: fused[item.chunk_id], reverse=True
            )
            max_score = max(fused.values(), default=1.0)
            for item in candidates:
                item.score = fused[item.chunk_id] / max_score

        rerank_count = max(limit, self.settings.rerank_limit)
        if rerank and candidates:
            shortlist = candidates[:rerank_count]
            raw_scores = self.models.rerank(query, [item.text for item in shortlist])
            for item, raw_score in zip(shortlist, raw_scores, strict=True):
                item.rerank_score = raw_score
                item.score = sigmoid(raw_score)
            candidates = sorted(shortlist, key=lambda item: item.score, reverse=True)
        results = candidates[:limit]
        self.redis.setex(
            cache_key,
            600,
            json.dumps([asdict(item) for item in results], ensure_ascii=False),
        )
        return results, (time.perf_counter() - started) * 1000


def should_refuse(
    query: str, results: list[RetrievedChunk], threshold: float
) -> tuple[bool, str | None, float]:
    if not results:
        return True, "没有检索到可支持答案的论文原文。", 0.0
    top = results[0]
    coverage = lexical_coverage(query, top.text)
    confidence = max(0.0, min(1.0, 0.8 * top.score + 0.2 * coverage))
    if top.score < threshold and coverage < 0.35:
        return (
            True,
            "检索证据与问题的相关性不足，无法从已收录论文中可靠回答。",
            confidence,
        )
    return False, None, confidence
