# ruff: noqa: E501
"""知识库管理页（仅管理员）：上传、删除、检索与一致性检查。"""

from __future__ import annotations

import streamlit as st
from frontend.api_client import ApiError
from frontend.state import ensure_admin, flash, get_client
from frontend.theme import badge, page_header

ensure_admin()
client = get_client()

_CATEGORIES = ["VPN", "账号权限", "邮箱", "网络", "电脑硬件", "软件安装", "IT 政策", "其他"]

page_header(
    "知识库管理",
    "上传与维护知识文档，预览混合检索效果，并检查 SQLite 与向量索引的一致性。",
    eyebrow="Knowledge Operations",
)

try:
    stats = client.knowledge_stats()
except ApiError as exc:
    stats = None
    st.warning(exc.message)

if stats:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("文档总数", stats.get("total_documents", 0))
    c2.metric("文本块", stats.get("total_chunks", 0))
    c3.metric("向量数", stats.get("vector_count") if stats.get("vector_count") is not None else "—")
    c4.metric("就绪文档", stats.get("ready_documents", 0))
    st.caption(
        f"Embedding：{stats.get('embedding_model', '-')} · "
        f"维度 {stats.get('embedding_dimension', '-')} · "
        f"集合 {stats.get('collection', '-')}"
    )

tab_upload, tab_documents, tab_search, tab_integrity = st.tabs(
    ["上传文档", "文档列表", "检索预览", "一致性检查"]
)

with tab_upload:
    st.markdown("支持 TXT / Markdown / DOCX / PDF。相同内容的文档不会重复索引。")
    with st.form("upload-document-form", clear_on_submit=True):
        uploaded = st.file_uploader("选择文件", type=["txt", "md", "markdown", "docx", "pdf"])
        title = st.text_input("标题（可选）", max_chars=300)
        c1, c2 = st.columns(2)
        category = c1.selectbox("分类", _CATEGORIES)
        department = c2.text_input("适用部门（可选）", max_chars=100)
        tags = st.text_input("标签（逗号分隔，可选）", max_chars=200)
        submitted = st.form_submit_button("上传并索引", type="primary")

    if submitted:
        if uploaded is None:
            st.error("请选择要上传的文件。")
        else:
            try:
                document = client.upload_document(
                    uploaded.name,
                    uploaded.getvalue(),
                    content_type=uploaded.type or "application/octet-stream",
                    title=title.strip() or None,
                    category=category,
                    department=department.strip() or None,
                    tags=tags.strip() or None,
                )
            except ApiError as exc:
                st.error(exc.message)
            else:
                flash(
                    "success",
                    f"文档 {document.get('document_code', '')} 已处理："
                    f"{document.get('status', '')}，{document.get('chunk_count', 0)} 个文本块。",
                )
                st.rerun()

with tab_documents:
    try:
        listing = client.list_documents(limit=100, offset=0)
    except ApiError as exc:
        st.error(exc.message)
        listing = {"items": [], "meta": {}}

    documents = listing["items"]
    if not documents:
        st.info("知识库还没有文档。")
    else:
        st.caption(f"共 {listing['meta'].get('total', len(documents))} 个文档")
        st.dataframe(
            [
                {
                    "编号": doc.get("document_code"),
                    "标题": doc.get("title"),
                    "分类": doc.get("category"),
                    "状态": doc.get("status"),
                    "文本块": doc.get("chunk_count"),
                    "文件名": doc.get("original_filename"),
                    "更新时间": str(doc.get("updated_at", ""))[:19].replace("T", " "),
                }
                for doc in documents
            ],
            use_container_width=True,
            hide_index=True,
        )

        st.divider()
        st.markdown('<div class="eka-section-title">删除文档</div>', unsafe_allow_html=True)
        selected = st.selectbox(
            "选择文档",
            documents,
            format_func=lambda doc: f"{doc['document_code']} · {doc['title']}",
        )
        confirmed = st.checkbox("我确认删除该文档及其全部文本块与向量")
        if st.button("删除文档", type="primary", disabled=not confirmed):
            try:
                result = client.delete_document(int(selected["id"]))
            except ApiError as exc:
                st.error(exc.message)
            else:
                flash(
                    "success",
                    f"已删除 {result.get('document_code', '')}，"
                    f"清理 {result.get('chunks_deleted', 0)} 个文本块。",
                )
                st.rerun()

with tab_search:
    st.markdown("调用与 Agent 相同的混合检索（向量 + BM25 + RRF）。")
    query = st.text_input("检索问题", placeholder="例如：VPN 连接失败怎么排查")
    top_k = st.slider("返回条数", 1, 10, 5)
    if st.button("检索", type="primary") and query.strip():
        try:
            results = client.search_knowledge(query.strip(), top_k=top_k)
        except ApiError as exc:
            st.error(exc.message)
        else:
            rows = results.get("items")
            meta = results.get("meta") or {}
            if meta:
                tone = "success" if meta.get("status") == "ok" else "warning"
                st.markdown(badge(str(meta.get("status", "")), tone), unsafe_allow_html=True)
                if meta.get("note"):
                    st.caption(meta["note"])
            if not rows:
                st.info("没有检索到相关内容。")
            for item in rows or []:
                st.markdown(f"**{item.get('citation', '')}** · {item.get('document_title', '')}")
                st.caption(
                    f"{item.get('filename', '')} · 融合排名 {item.get('fused_rank')} · "
                    f"语义排名 {item.get('semantic_rank', '—')} · 关键词排名 {item.get('keyword_rank', '—')}"
                )
                st.markdown(item.get("content", "")[:600])
                st.divider()

with tab_integrity:
    st.markdown("检查 SQLite 文档/文本块与 Chroma 向量是否一致。")
    if st.button("运行一致性检查"):
        try:
            report = client.knowledge_integrity()
        except ApiError as exc:
            st.error(exc.message)
        else:
            healthy = bool(report.get("healthy"))
            if healthy:
                st.success("索引一致：SQLite 与向量库记录匹配。")
            else:
                st.warning("发现不一致，请查看下方计数并按需重建索引。")
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("文档", report.get("document_count", 0))
            c2.metric("文本块", report.get("chunk_count", 0))
            c3.metric("向量", report.get("vector_count", 0))
            c4.metric("缺失向量", report.get("missing_vector_count", 0))
            if report.get("orphan_vector_count"):
                st.caption(f"孤立向量：{report['orphan_vector_count']}")
            if report.get("failed_document_ids"):
                st.caption(f"失败文档 ID：{report['failed_document_ids']}")
