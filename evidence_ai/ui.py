from __future__ import annotations

import os

import httpx
import streamlit as st

API_URL = os.getenv("EVIDENCE_API_URL", "http://api:8000").rstrip("/")

st.set_page_config(
    page_title="Visual AI Paper Assistant", page_icon="📄", layout="wide"
)
st.title("Evidence-Grounded Visual AI Paper Assistant")
st.caption("面向 CV、深度估计和视觉 AI 论文；所有回答均返回 PDF 物理页码和原文证据。")


def request(method: str, path: str, **kwargs):
    try:
        response = httpx.request(method, API_URL + path, timeout=120, **kwargs)
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        st.error(f"服务请求失败：{exc}")
        return None


with st.sidebar:
    st.header("论文库")
    uploads = st.file_uploader("批量上传 PDF", type=["pdf"], accept_multiple_files=True)
    if st.button("开始解析", disabled=not uploads, use_container_width=True):
        files = [
            ("files", (item.name, item.getvalue(), "application/pdf"))
            for item in uploads
        ]
        result = request("POST", "/v1/documents", files=files)
        if result:
            st.success(f"已提交 {len(result)} 篇论文。解析状态可在下方查看。")

    documents = request("GET", "/v1/documents") or []
    ready = [item for item in documents if item["status"] == "ready"]
    for item in documents:
        icon = {"ready": "✅", "failed": "❌", "processing": "⏳", "queued": "🕓"}.get(
            item["status"], "•"
        )
        st.caption(f"{icon} {item.get('title') or item['filename']} · {item['status']}")

    selected_names = st.multiselect(
        "限定论文（不选则搜索全部）",
        options=[item["id"] for item in ready],
        format_func=lambda value: next(
            (
                item.get("title") or item["filename"]
                for item in ready
                if item["id"] == value
            ),
            value,
        ),
    )

st.subheader("论文问答")
question = st.text_area(
    "问题", placeholder="例如：该方法如何处理尺度歧义？消融实验说明了什么？"
)
left, middle, right = st.columns(3)
with left:
    mode = st.selectbox(
        "检索方式",
        ["hybrid", "bm25", "vector"],
        format_func={"hybrid": "混合检索", "bm25": "BM25", "vector": "向量检索"}.get,
    )
with middle:
    rerank = st.checkbox("Cross-Encoder 重排", value=True)
with right:
    limit = st.slider("候选证据", 3, 12, 8)

if st.button("查找证据并回答", type="primary", disabled=not question.strip()):
    payload = {
        "query": question,
        "document_ids": selected_names,
        "mode": mode,
        "rerank": rerank,
        "limit": limit,
        "max_citations": 5,
    }
    result = request("POST", "/v1/answer", json=payload)
    if result:
        st.session_state["last_answer"] = result

result = st.session_state.get("last_answer")
if result:
    if result["refused"]:
        st.warning(result["answer"] + " " + (result.get("refusal_reason") or ""))
    else:
        st.markdown(result["answer"])
    summary = (
        f"置信度 {result['confidence']:.2f} · {result['retrieval_mode']} · "
        f"{result['elapsed_ms']:.0f} ms"
    )
    st.caption(summary)
    for index, citation in enumerate(result["citations"], start=1):
        page = (
            citation["page_from"]
            if citation["page_from"] == citation["page_to"]
            else f"{citation['page_from']}–{citation['page_to']}"
        )
        with st.expander(f"S{index} · {citation['document']} · PDF 第 {page} 页"):
            st.caption(citation.get("section") or "未识别章节")
            st.write(citation["quote"])
    feedback_col, comment_col = st.columns([1, 3])
    with feedback_col:
        useful = st.radio("这次回答有帮助吗？", ["是", "否"], horizontal=True)
    with comment_col:
        comment = st.text_input("反馈说明（可选）")
    if st.button("提交反馈"):
        saved = request(
            "POST",
            "/v1/feedback",
            json={
                "question": result["question"],
                "answer": result["answer"],
                "useful": useful == "是",
                "comment": comment or None,
                "retrieval_trace": {
                    "mode": result["retrieval_mode"],
                    "citations": result["citations"],
                },
            },
        )
        if saved:
            st.success("反馈已记录。")
