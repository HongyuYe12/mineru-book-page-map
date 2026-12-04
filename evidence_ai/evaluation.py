from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

import httpx

SYSTEMS = [
    ("vector", False, "仅向量检索"),
    ("bm25", False, "仅BM25"),
    ("hybrid", False, "混合检索"),
    ("hybrid", True, "混合检索+重排"),
]


def load_questions(path: Path) -> list[dict[str, Any]]:
    questions = []
    for line_no, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        item = json.loads(line)
        if not item.get("question") or "answerable" not in item:
            raise ValueError(f"Invalid question at line {line_no}")
        questions.append(item)
    if not questions:
        raise ValueError("Question set is empty")
    return questions


def relevant(citation: dict[str, Any], question: dict[str, Any]) -> bool:
    if citation["document"] != question.get("expected_document"):
        return False
    expected = set(question.get("expected_pages", []))
    actual = set(range(int(citation["page_from"]), int(citation["page_to"]) + 1))
    return bool(expected & actual)


def percentile95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))]


def evaluate(base_url: str, questions: list[dict[str, Any]]) -> dict[str, Any]:
    report: dict[str, Any] = {"question_count": len(questions), "systems": {}}
    with httpx.Client(base_url=base_url.rstrip("/"), timeout=180) as client:
        for mode, rerank, label in SYSTEMS:
            recall_hits = 0
            reciprocal_ranks: list[float] = []
            citation_scores: list[float] = []
            refusal_hits = 0
            latencies: list[float] = []
            for question in questions:
                payload = {
                    "query": question["question"],
                    "mode": mode,
                    "rerank": rerank,
                    "limit": 5,
                }
                started = time.perf_counter()
                search = client.post("/v1/search", json=payload)
                search.raise_for_status()
                search_body = search.json()
                latencies.append((time.perf_counter() - started) * 1000)
                if question["answerable"]:
                    ranks = [
                        index
                        for index, citation in enumerate(
                            search_body["results"], start=1
                        )
                        if relevant(citation, question)
                    ]
                    if ranks:
                        recall_hits += 1
                        reciprocal_ranks.append(1.0 / ranks[0])
                    else:
                        reciprocal_ranks.append(0.0)

                answer = client.post("/v1/answer", json={**payload, "max_citations": 5})
                answer.raise_for_status()
                answer_body = answer.json()
                expected_refusal = not question["answerable"]
                refusal_hits += int(bool(answer_body["refused"]) == expected_refusal)
                if question["answerable"]:
                    citations = answer_body["citations"]
                    citation_scores.append(
                        sum(relevant(citation, question) for citation in citations)
                        / len(citations)
                        if citations
                        else 0.0
                    )
            answerable_count = sum(bool(item["answerable"]) for item in questions)
            report["systems"][label] = {
                "recall_at_5": recall_hits / answerable_count
                if answerable_count
                else 0.0,
                "mrr": statistics.fmean(reciprocal_ranks) if reciprocal_ranks else 0.0,
                "citation_accuracy": statistics.fmean(citation_scores)
                if citation_scores
                else 0.0,
                "refusal_accuracy": refusal_hits / len(questions),
                "p95_latency_ms": percentile95(latencies),
            }
    return report


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Evaluate retrieval, citations, refusal, and latency"
    )
    parser.add_argument("questions", type=Path, help="JSONL evaluation set")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("-o", "--output", type=Path, default=Path("eval/results.json"))
    args = parser.parse_args()
    report = evaluate(args.base_url, load_questions(args.questions))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
