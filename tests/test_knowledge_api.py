"""知识库 HTTP API 测试。"""

import pytest
from fastapi.testclient import TestClient
from reportlab.pdfgen import canvas

from enterprise_knowledge_agent.knowledge.exceptions import VectorStoreError
from tests.conftest import KnowledgeEnv

VPN_DOC = """# VPN 连接失败排查

## 检查网络
确认公司网络正常。

## 检查客户端
升级 VPN 客户端并检查账号状态。
""".encode()

PREFIX = "/api/v1/knowledge"


def _upload(
    client: TestClient,
    *,
    filename: str = "vpn.md",
    content: bytes = VPN_DOC,
    data: dict[str, str] | None = None,
):
    form = {
        "title": "VPN 排查",
        "category": "VPN",
        "department": "IT",
        **(data or {}),
    }
    return client.post(
        f"{PREFIX}/documents",
        files={"file": (filename, content, "text/markdown")},
        data=form,
    )


def _blank_pdf() -> bytes:
    import io

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.showPage()
    pdf.save()
    return buffer.getvalue()


def test_upload_and_query_flow(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    upload = _upload(client)

    assert upload.status_code == 201, upload.text
    body = upload.json()
    assert body["success"] is True
    document = body["data"]
    assert document["status"] == "READY"
    assert document["document_code"] == "KB-0001"
    assert body["meta"]["duplicate"] is False
    assert "storage_path" not in document

    listed = client.get(f"{PREFIX}/documents")
    assert listed.status_code == 200
    assert listed.json()["meta"] == {"total": 1, "limit": 50, "offset": 0}

    detail = client.get(f"{PREFIX}/documents/{document['id']}", params={"include_chunks": "true"})
    assert detail.status_code == 200
    assert len(detail.json()["data"]["chunks"]) == document["chunk_count"]
    assert detail.json()["data"]["chunks"][0]["chunk_uid"].startswith("doc-")

    status_response = client.get(f"{PREFIX}/documents/{document['id']}/status")
    assert status_response.status_code == 200
    assert status_response.json()["data"]["status"] == "READY"

    stats = client.get(f"{PREFIX}/stats")
    assert stats.status_code == 200
    assert stats.json()["data"]["total_documents"] == 1
    assert stats.json()["data"]["vector_count"] == document["chunk_count"]

    integrity = client.get(f"{PREFIX}/integrity")
    assert integrity.status_code == 200
    assert integrity.json()["data"]["healthy"] is True


def test_upload_duplicate_content(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    first = _upload(client).json()
    second = _upload(client, filename="copy.md").json()

    assert second["meta"]["duplicate"] is True
    assert second["data"]["id"] == first["data"]["id"]
    assert client.get(f"{PREFIX}/documents").json()["meta"]["total"] == 1


def test_upload_tags_and_filters(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    response = _upload(client, data={"tags": "VPN，网络, 远程办公"})
    tags = response.json()["data"]["tags"]

    filtered = client.get(f"{PREFIX}/documents", params={"category": "vpn", "department": "it"})
    empty = client.get(f"{PREFIX}/documents", params={"status": "FAILED"})

    assert tags == ["VPN", "网络", "远程办公"]
    assert filtered.json()["meta"]["total"] == 1
    assert empty.json()["meta"]["total"] == 0


def test_search_returns_ranks_and_citation(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    uploaded = _upload(client).json()["data"]

    response = client.post(
        f"{PREFIX}/search",
        json={"query": "VPN 连接失败", "top_k": 3, "category": "VPN"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["meta"]["status"] in {"ok", "low_confidence"}
    assert body["meta"]["semantic_available"] is True
    assert body["data"]
    first = body["data"][0]
    assert first["document_code"] == uploaded["document_code"]
    assert first["citation"].startswith(f"[{uploaded['document_code']}#chunk-")
    assert first["semantic_rank"] is not None
    assert first["fused_rank"] == 1


def test_search_clamps_top_k_and_validates_query(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    _upload(client)

    response = client.post(f"{PREFIX}/search", json={"query": "VPN", "top_k": 50})
    invalid = client.post(f"{PREFIX}/search", json={"query": "  "})

    assert response.status_code == 200
    assert response.json()["meta"]["top_k"] == 20
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "VALIDATION_ERROR"


def test_reindex_endpoint(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    document = _upload(client).json()["data"]

    response = client.post(f"{PREFIX}/documents/{document['id']}/reindex")

    assert response.status_code == 200
    assert response.json()["data"]["status"] == "READY"
    assert response.json()["data"]["chunk_count"] == document["chunk_count"]


def test_delete_endpoint(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    document = _upload(client).json()["data"]

    response = client.delete(f"{PREFIX}/documents/{document['id']}")

    assert response.status_code == 200
    result = response.json()["data"]
    assert result["file_deleted"] is True
    assert result["warnings"] == []
    assert client.get(f"{PREFIX}/documents/{document['id']}").status_code == 404
    assert client.get(f"{PREFIX}/documents").json()["meta"]["total"] == 0


def test_document_not_found_errors(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client

    assert client.get(f"{PREFIX}/documents/999").status_code == 404
    assert client.delete(f"{PREFIX}/documents/999").json()["error"]["code"] == (
        "DOCUMENT_NOT_FOUND"
    )
    assert client.post(f"{PREFIX}/documents/999/reindex").status_code == 404
    assert client.get(f"{PREFIX}/documents/999/status").status_code == 404


def test_upload_unsupported_type(knowledge_env: KnowledgeEnv) -> None:
    response = _upload(knowledge_env.client, filename="payload.exe", content=b"x")

    assert response.status_code == 415
    assert response.json()["error"]["code"] == "UNSUPPORTED_FILE_TYPE"


def test_upload_too_large(knowledge_env: KnowledgeEnv) -> None:
    response = _upload(knowledge_env.client, filename="big.txt", content=b"a" * 5000)

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "FILE_TOO_LARGE"


def test_upload_scanned_pdf_rejected(knowledge_env: KnowledgeEnv) -> None:
    client = knowledge_env.client
    response = _upload(client, filename="scan.pdf", content=_blank_pdf())

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "SCANNED_PDF_NOT_SUPPORTED"
    failed = client.get(f"{PREFIX}/documents", params={"status": "FAILED"}).json()
    assert failed["meta"]["total"] == 1
    assert failed["data"][0]["error_message"]


def test_upload_invalid_encoding(knowledge_env: KnowledgeEnv) -> None:
    response = _upload(knowledge_env.client, filename="broken.txt", content=b"\xff\xfe\x00\x81\xff")

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "DOCUMENT_ENCODING_ERROR"


def test_delete_consistency_error_envelope(
    knowledge_env: KnowledgeEnv, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = knowledge_env.client
    document = _upload(client).json()["data"]

    def _boom(document_id: int) -> None:
        raise VectorStoreError("chroma unavailable")

    monkeypatch.setattr(knowledge_env.vector_store, "delete_by_document", _boom)
    response = client.delete(f"{PREFIX}/documents/{document['id']}")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "KNOWLEDGE_INCONSISTENCY"
    assert client.get(f"{PREFIX}/documents/{document['id']}").status_code == 200


def test_pdf_upload_page_metadata(knowledge_env: KnowledgeEnv) -> None:
    import io

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer)
    pdf.drawString(100, 750, "VPN troubleshooting guide")
    pdf.showPage()
    pdf.save()

    response = _upload(
        knowledge_env.client,
        filename="guide.pdf",
        content=buffer.getvalue(),
    )

    assert response.status_code == 201, response.text
    document = response.json()["data"]
    detail = knowledge_env.client.get(
        f"{PREFIX}/documents/{document['id']}", params={"include_chunks": "true"}
    )
    assert detail.json()["data"]["chunks"][0]["page_number"] == 1
