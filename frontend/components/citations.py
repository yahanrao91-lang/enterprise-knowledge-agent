# ruff: noqa: E501
"""知识来源与引用展示。"""

from __future__ import annotations

import html

import streamlit as st


def render_sources(sources: list[dict] | None, *, expanded: bool = False) -> None:
    if not sources:
        return
    with st.expander(f"知识来源 · {len(sources)} 条", expanded=expanded):
        for source in sources:
            citation = html.escape(str(source.get("citation", "")))
            title = html.escape(str(source.get("document_title", "")))
            filename = html.escape(str(source.get("filename", "")))
            chunk_index = source.get("chunk_index", 0)
            page = source.get("page_number")
            location = f"第 {page} 页 · " if page else ""
            content = str(source.get("content", "")).strip()
            st.markdown(
                f"""
                <div class="eka-source">
                  <div class="eka-source-code">{citation}</div>
                  <div style="font-weight:650; margin:.15rem 0;">{title}</div>
                  <div class="eka-muted">{filename} · {location}片段 {chunk_index}</div>
                  <div style="margin-top:.4rem; font-size:.88rem; white-space:pre-wrap;">{html.escape(content[:900])}</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
