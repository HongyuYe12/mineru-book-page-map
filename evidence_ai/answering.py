from __future__ import annotations

import json
import re
from dataclasses import dataclass

import httpx

from .config import Settings
from .retrieval import RetrievedChunk


@dataclass
class GeneratedAnswer:
    text: str
    cited_indexes: list[int]


SYSTEM_PROMPT = """你是视觉 AI 论文证据助手。只允许根据提供的论文原文作答。
规则：
1. 每个事实后必须使用 [S1]、[S2] 形式引用来源。
2. 不得编造实验数字、方法细节、页码或论文内容。
3. 证据不足时明确说无法从已收录论文中确认。
4. 输出 JSON：{"answer":"...", "cited_indexes":[1,2]}。
"""


def _source_text(results: list[RetrievedChunk]) -> str:
    parts = []
    for index, item in enumerate(results, start=1):
        pages = (
            str(item.page_from)
            if item.page_from == item.page_to
            else f"{item.page_from}-{item.page_to}"
        )
        parts.append(
            f"[S{index}] {item.document}; "
            f"section={item.section or 'unknown'}; PDF pages={pages}\n{item.text}"
        )
    return "\n\n".join(parts)


def _extractive_answer(results: list[RetrievedChunk]) -> GeneratedAnswer:
    selected = results[:3]
    lines = ["当前未配置生成模型。以下是检索到的最相关原文："]
    for index, item in enumerate(selected, start=1):
        excerpt = " ".join(item.text.split())[:500]
        lines.append(f"[S{index}] {excerpt}")
    return GeneratedAnswer(
        text="\n\n".join(lines), cited_indexes=list(range(1, len(selected) + 1))
    )


def generate_answer(
    question: str, results: list[RetrievedChunk], settings: Settings
) -> GeneratedAnswer:
    if not settings.llm_base_url or not settings.llm_model:
        return _extractive_answer(results)
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json"}
    if settings.llm_api_key:
        headers["Authorization"] = f"Bearer {settings.llm_api_key}"
    payload = {
        "model": settings.llm_model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"问题：{question}\n\n论文证据：\n{_source_text(results)}",
            },
        ],
    }
    with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
        response = client.post(url, headers=headers, json=payload)
        response.raise_for_status()
    raw = response.json()["choices"][0]["message"]["content"]
    parsed = json.loads(raw)
    answer = str(parsed["answer"])
    mentioned = {int(index) for index in re.findall(r"\[S(\d+)]", answer)}
    cited = sorted(index for index in mentioned if 1 <= index <= len(results))
    if mentioned != set(cited):
        raise RuntimeError("The answer model referenced a source that was not supplied")
    if not cited:
        raise RuntimeError("The answer model returned no valid source citations")
    return GeneratedAnswer(text=answer, cited_indexes=cited)
