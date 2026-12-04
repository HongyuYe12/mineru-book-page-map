from __future__ import annotations

import re


def search_tokens(text: str) -> list[str]:
    text = text.lower()
    words = re.findall(r"[a-z0-9]+(?:[-_.][a-z0-9]+)*", text)
    cjk_runs = re.findall(r"[\u3400-\u9fff]+", text)
    for run in cjk_runs:
        words.extend(
            run
            if len(run) == 1
            else (run[index : index + 2] for index in range(len(run) - 1))
        )
    return words


def lexical_coverage(query: str, text: str) -> float:
    terms = set(search_tokens(query))
    if not terms:
        return 0.0
    document_terms = set(search_tokens(text))
    return len(terms & document_terms) / len(terms)
