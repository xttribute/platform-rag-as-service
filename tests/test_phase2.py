import io
import uuid

from docx import Document as DocxDocument
from fastapi.testclient import TestClient

from tests.test_phase1 import KEY_A, KEY_B, auth, client, wait_job


def _corpus(client: TestClient) -> str:
    corpus_id = f"kb_{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/v1/corpora",
        headers=auth(KEY_A),
        json={"corpusId": corpus_id, "name": "Phase 2"},
    )
    assert created.status_code == 200, created.text
    return corpus_id


def _pdf_bytes(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 144] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >> stream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.1\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def _docx_bytes(text: str) -> bytes:
    document = DocxDocument()
    document.add_paragraph(text)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _png_bytes() -> bytes:
    return (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x00\x03\x00\x01\x00\x05\xfe\xd4\xef\x00\x00\x00\x00IEND\xaeB`\x82"
    )


def test_pdf_ingest_retrieve_and_download(client: TestClient):
    corpus_id = _corpus(client)
    pdf = _pdf_bytes("Walnut lounge chair")
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        files={"file": ("walnut-chair.pdf", pdf, "application/pdf")},
        data={
            "sourceUri": "file://walnut-chair.pdf",
            "sourceVersion": "1",
            "metadata": '{"kind":"note","objectId":"pdf-1"}',
        },
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job

    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "walnut lounge chair",
            "filters": {"kind": "note"},
            "searchType": "hybrid",
        },
    )
    assert retrieve.status_code == 200, retrieve.text
    assert any("Walnut lounge chair" in hit["text"] for hit in retrieve.json()["chunks"])

    document_id = ingest.json()["documentId"]
    download = client.get(
        f"/v1/corpora/{corpus_id}/documents/{document_id}/content?raw=true",
        headers=auth(KEY_A),
    )
    assert download.status_code == 200
    assert download.content.startswith(b"%PDF")


def test_docx_ingest_retrieve(client: TestClient):
    corpus_id = _corpus(client)
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        files={
            "file": (
                "notes.docx",
                _docx_bytes("Cedar writing desk with brass pulls."),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"sourceUri": "file://notes.docx", "metadata": '{"kind":"note"}'},
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job
    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "cedar writing desk", "searchType": "lexical"},
    )
    assert retrieve.status_code == 200
    assert any("Cedar writing desk" in hit["text"] for hit in retrieve.json()["chunks"])


def test_image_default_extractor_retrieve(client: TestClient):
    client.put("/v1/extractors", headers=auth(KEY_A), json={"extractors": []})
    corpus_id = _corpus(client)
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        files={"file": ("walnut-lounge-chair.png", _png_bytes(), "image/png")},
        data={"sourceUri": "file://walnut-lounge-chair.png", "metadata": '{"kind":"photo"}'},
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job
    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "walnut lounge chair", "searchType": "lexical"},
    )
    assert retrieve.status_code == 200, retrieve.text
    assert any("walnut lounge chair" in hit["text"].lower() for hit in retrieve.json()["chunks"])


def test_stub_extractor_retrieve(client: TestClient):
    corpus_id = _corpus(client)
    saved = client.put(
        "/v1/extractors",
        headers=auth(KEY_A),
        json={"extractors": [{"mediaType": "image", "url": "stub://Oak dining table with tapered legs"}]},
    )
    assert saved.status_code == 200, saved.text
    try:
        ingest = client.post(
            f"/v1/corpora/{corpus_id}/documents",
            headers=auth(KEY_A),
            files={"file": ("photo.png", _png_bytes(), "image/png")},
            data={"sourceUri": "file://photo.png", "metadata": '{"kind":"photo"}'},
        )
        job = wait_job(client, KEY_A, ingest.json()["jobId"])
        assert job["state"] == "succeeded", job
        retrieve = client.post(
            "/v1/retrieve",
            headers=auth(KEY_A),
            json={"corpusIds": [corpus_id], "query": "oak dining table", "searchType": "lexical"},
        )
        assert any("Oak dining table" in hit["text"] for hit in retrieve.json()["chunks"])
    finally:
        client.put("/v1/extractors", headers=auth(KEY_A), json={"extractors": []})


def test_console_phase2_controls(client: TestClient):
    html = client.get("/console/")
    assert "Ingest file or structured JSON" in html.text
    script = client.get("/console/app.js")
    assert "/v1/extractors" in script.text
    assert "refreshDocuments" in script.text


def test_structured_extract_without_vector(client: TestClient):
    corpus_id = _corpus(client)
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        json={
            "sourceUri": "oms://attribute/chair-1",
            "contentType": "application/json",
            "structured": {"material": "walnut", "finish": "oil"},
            "metadata": {"kind": "attribute", "objectId": "chair-1"},
            "artifactClass": "structured",
        },
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job
    document_id = ingest.json()["documentId"]
    extract = client.get(
        f"/v1/corpora/{corpus_id}/extracts/{document_id}",
        headers=auth(KEY_A),
    )
    assert extract.status_code == 200, extract.text
    assert extract.json()["body"]["material"] == "walnut"

    listed = client.get(f"/v1/corpora/{corpus_id}/documents", headers=auth(KEY_A))
    assert listed.json()["documents"][0]["artifactClass"] == "structured"

    lexical = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "walnut",
            "filters": {"kind": "attribute"},
            "searchType": "exact",
        },
    )
    assert lexical.status_code == 200
    assert lexical.json()["chunks"]

    stolen = client.get(
        f"/v1/corpora/{corpus_id}/extracts/{document_id}",
        headers=auth(KEY_B),
    )
    assert stolen.status_code == 404


def test_delete_purges_document(client: TestClient):
    corpus_id = _corpus(client)
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        json={
            "sourceUri": "doc://delete-me",
            "text": "Temporary walnut sample",
            "metadata": {"kind": "note"},
        },
    )
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job
    document_id = ingest.json()["documentId"]
    deleted = client.delete(
        f"/v1/corpora/{corpus_id}/documents/{document_id}",
        headers=auth(KEY_A),
    )
    assert deleted.status_code == 200
    missing = client.get(
        f"/v1/corpora/{corpus_id}/documents/{document_id}/content",
        headers=auth(KEY_A),
    )
    assert missing.status_code == 404
    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "Temporary walnut sample", "searchType": "exact"},
    )
    assert retrieve.json()["chunks"] == []
