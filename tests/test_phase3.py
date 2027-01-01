import uuid
from pathlib import Path

from fastapi.testclient import TestClient

from app.query import NO_FACT_ANSWER
from rag_sdk import RagClient
from tests.test_phase1 import KEY_A, KEY_B, auth, client, wait_job
from tests.test_phase2 import _pdf_bytes


def _corpus(client: TestClient) -> str:
    corpus_id = f"kb_{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/v1/corpora",
        headers=auth(KEY_A),
        json={"corpusId": corpus_id, "name": "Phase 3"},
    )
    assert created.status_code == 200, created.text
    return corpus_id


def _ingest_text(client: TestClient, corpus_id: str, text: str, source_uri: str = "doc://walnut-chair") -> None:
    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        json={
            "sourceUri": source_uri,
            "text": text,
            "metadata": {"kind": "note", "objectId": "chair-1"},
        },
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job


def test_console_phase3_controls(client: TestClient):
    page = client.get("/console/")
    assert page.status_code == 200
    assert "Query" in page.text
    assert "Bindings / profiles" in page.text
    script = client.get("/console/app.js")
    assert "/v1/query" in script.text
    assert "/v1/bindings" in script.text
    assert "lexical" in client.get("/console/").text


def test_lexical_and_exact_search(client: TestClient):
    corpus_id = _corpus(client)
    _ingest_text(client, corpus_id, "Walnut lounge chair with a curved seat and brass feet.")

    lexical = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "walnut lounge chair", "searchType": "lexical"},
    )
    assert lexical.status_code == 200, lexical.text
    assert lexical.json()["searchType"] == "lexical"
    assert lexical.json()["chunks"]
    assert "Walnut lounge chair" in lexical.json()["chunks"][0]["text"]

    exact = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "curved seat", "searchType": "exact"},
    )
    assert exact.status_code == 200, exact.text
    assert exact.json()["chunks"]
    assert "curved seat" in exact.json()["chunks"][0]["text"]

    missed = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "titanium bicycle", "searchType": "exact"},
    )
    assert missed.json()["chunks"] == []


def test_query_returns_answer_and_citations(client: TestClient):
    corpus_id = _corpus(client)
    _ingest_text(client, corpus_id, "Walnut lounge chair with a curved seat and brass feet.")

    result = client.post(
        "/v1/query",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "What chair is described?",
            "filters": {"kind": "note"},
            "searchType": "hybrid",
        },
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["citations"]
    assert "Walnut lounge chair" in body["answer"]
    assert body["citations"][0]["sourceUri"] == "doc://walnut-chair"
    assert body["corpusHash"]

    empty = client.post(
        "/v1/query",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "titanium bicycle",
            "searchType": "exact",
        },
    )
    assert empty.status_code == 200
    assert empty.json()["answer"] == NO_FACT_ANSWER
    assert empty.json()["citations"] == []

    stolen = client.post(
        "/v1/query",
        headers=auth(KEY_B),
        json={"corpusIds": [corpus_id], "query": "walnut"},
    )
    assert stolen.status_code == 404


def test_binding_supplies_corpora_filters_and_instructions(client: TestClient):
    corpus_id = _corpus(client)
    _ingest_text(client, corpus_id, "Walnut lounge chair with a curved seat and brass feet.")
    binding_id = f"bind_{uuid.uuid4().hex[:8]}"
    saved = client.put(
        f"/v1/bindings/{binding_id}",
        headers=auth(KEY_A),
        json={
            "bindingId": binding_id,
            "name": "Notes",
            "corpusIds": [corpus_id],
            "filters": {"kind": "note"},
            "topK": 4,
            "searchType": "lexical",
            "instructions": "Answer from the cited notes only.",
        },
    )
    assert saved.status_code == 200, saved.text
    listed = client.get("/v1/bindings", headers=auth(KEY_A))
    assert any(item["bindingId"] == binding_id for item in listed.json()["bindings"])

    result = client.post(
        "/v1/query",
        headers=auth(KEY_A),
        json={"bindingId": binding_id, "query": "walnut lounge chair"},
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["bindingId"] == binding_id
    assert body["searchType"] == "lexical"
    assert "Answer from the cited notes only." in body["answer"]
    assert body["citations"]

    other = client.get(f"/v1/bindings/{binding_id}", headers=auth(KEY_B))
    assert other.status_code == 404


def test_python_sdk_ingests_file_and_queries(client: TestClient):
    corpus_id = f"sdk_{uuid.uuid4().hex[:8]}"
    pdf_path = Path("/tmp") / f"{corpus_id}.pdf"
    pdf_path.write_bytes(_pdf_bytes("Walnut lounge chair"))
    sdk = RagClient("http://test", KEY_A, client=client)
    sdk.create_corpus(corpus_id, "SDK sample")
    accepted = sdk.ingest_file(
        corpus_id,
        pdf_path,
        source_uri="file://walnut-chair.pdf",
        metadata={"kind": "note"},
        content_type="application/pdf",
    )
    job = sdk.wait_job(accepted["jobId"])
    assert job["state"] == "succeeded", job
    answer = sdk.query(
        "What chair is described?",
        corpus_ids=[corpus_id],
        filters={"kind": "note"},
    )
    assert answer["citations"]
    assert "Walnut lounge chair" in answer["answer"]
    pack = sdk.retrieve("walnut lounge chair", corpus_ids=[corpus_id], search_type="lexical")
    assert pack["chunks"]
    pdf_path.unlink(missing_ok=True)


def test_js_sdk_exports_query_and_ingest():
    source = Path("sdk/js/rag-sdk.mjs").read_text(encoding="utf-8")
    assert "async ingest(" in source
    assert "async waitJob(" in source
    assert "async retrieve(" in source
    assert "async query(" in source
    assert "async deleteDocument(" in source
