import os
import time
import uuid

os.environ.setdefault("DATABASE_URL", "postgresql://rag:rag@localhost:5439/rag")
os.environ.setdefault("RAG_BOOTSTRAP_TENANTS", "tenant_a:key-tenant-a,tenant_b:key-tenant-b")
os.environ.setdefault("EMBEDDING_MODEL", "local-hash-v1")
os.environ.setdefault("EMBEDDING_DIM", "384")
os.environ["OPENAI_API_KEY"] = ""
os.environ.setdefault("OBJECT_STORE_DIR", "./data/test-objects")
os.environ.setdefault("RAG_WORKER_INLINE", "true")

import pytest
from fastapi.testclient import TestClient

from app.main import app


TENANT_A = "tenant_a"
TENANT_B = "tenant_b"
KEY_A = "key-tenant-a"
KEY_B = "key-tenant-b"


def auth(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def wait_job(client: TestClient, key: str, job_id: str) -> dict:
    for _ in range(50):
        response = client.get(f"/v1/jobs/{job_id}", headers=auth(key))
        assert response.status_code == 200
        body = response.json()
        if body["state"] in {"succeeded", "failed"}:
            return body
        time.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


def test_health(client: TestClient):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_studio_cors_preflight(client: TestClient):
    response = client.options(
        "/v1/corpora",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code in {200, 204}
    assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"


def test_console_ui(client: TestClient):
    response = client.get("/console/")
    assert response.status_code == 200
    assert "RAG Console" in response.text
    script = client.get("/console/app.js")
    assert script.status_code == 200
    assert "state.sessionToken" in script.text
    assert "API keys are issued for service callers" in response.text
    assert "/v1/retrieve" in script.text
    assert "requireAdminSession()" in script.text
    assert ".then(() => connect())" in script.text
    assert "/documents" in script.text


def test_phase1_ingest_retrieve_and_isolation(client: TestClient):
    corpus_id = f"kb_{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/v1/corpora",
        headers=auth(KEY_A),
        json={"corpusId": corpus_id, "name": "Tenant A notes"},
    )
    assert created.status_code == 200, created.text

    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        json={
            "sourceUri": "doc://walnut-chair",
            "sourceVersion": "1",
            "contentType": "text/plain",
            "text": "Walnut lounge chair with a curved seat and brass feet.",
            "metadata": {"kind": "note", "objectId": "chair-1"},
            "tenantId": TENANT_B,
        },
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job

    corpus = client.get(f"/v1/corpora/{corpus_id}", headers=auth(KEY_A))
    assert corpus.status_code == 200
    corpus_hash = corpus.json()["corpusHash"]
    assert corpus_hash

    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "walnut lounge chair",
            "filters": {"kind": "note"},
            "topK": 5,
            "searchType": "hybrid",
        },
    )
    assert retrieve.status_code == 200, retrieve.text
    pack = retrieve.json()
    assert pack["corpusHash"] == corpus_hash
    assert pack["chunks"]
    hit = pack["chunks"][0]
    assert "Walnut lounge chair" in hit["text"]
    assert hit["citation"]["sourceUri"] == "doc://walnut-chair"
    assert hit["metadata"]["objectId"] == "chair-1"

    again = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(KEY_A),
        json={
            "sourceUri": "doc://walnut-chair",
            "sourceVersion": "1",
            "contentType": "text/plain",
            "text": "Walnut lounge chair with a curved seat and brass feet.",
            "metadata": {"kind": "note", "objectId": "chair-1"},
        },
    )
    assert again.status_code == 202
    assert again.json()["idempotent"] is True

    other = client.post(
        "/v1/retrieve",
        headers=auth(KEY_B),
        json={"corpusIds": [corpus_id], "query": "walnut lounge chair", "topK": 5},
    )
    assert other.status_code == 404

    stolen = client.get(f"/v1/corpora/{corpus_id}", headers=auth(KEY_B))
    assert stolen.status_code == 404


def test_reingest_refreshes_keyword_metadata(client: TestClient):
    corpus_id = f"kb_{uuid.uuid4().hex[:8]}"
    created = client.post(
        "/v1/corpora",
        headers=auth(KEY_A),
        json={"corpusId": corpus_id, "name": "Keyword notes"},
    )
    assert created.status_code == 200, created.text

    payload = {
        "sourceUri": "oms://keynote/kw-1",
        "sourceVersion": "1",
        "contentType": "text/plain",
        "text": "Albino SnowCrown with orange spots on the tail.",
        "metadata": {"kind": "keynote", "objectId": "kw-1"},
    }
    ingest = client.post(f"/v1/corpora/{corpus_id}/documents", headers=auth(KEY_A), json=payload)
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, KEY_A, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job

    payload["metadata"] = {
        "kind": "keynote",
        "objectId": "kw-1",
        "keywords": ["albino", "snowcrown"],
    }
    again = client.post(f"/v1/corpora/{corpus_id}/documents", headers=auth(KEY_A), json=payload)
    assert again.status_code == 202, again.text
    assert again.json()["idempotent"] is True

    docs = client.get(f"/v1/corpora/{corpus_id}/documents", headers=auth(KEY_A))
    assert docs.status_code == 200
    stored = docs.json()["documents"][0]["metadata"]
    assert stored["keywords"] == ["albino", "snowcrown"]

    matched = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "orange spots",
            "filters": {"kind": "keynote", "keywords": ["albino"]},
            "topK": 5,
        },
    )
    assert matched.status_code == 200, matched.text
    assert matched.json()["chunks"]
    assert matched.json()["chunks"][0]["metadata"]["keywords"] == ["albino", "snowcrown"]

    missed = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={
            "corpusIds": [corpus_id],
            "query": "orange spots",
            "filters": {"kind": "keynote", "keywords": ["transnow"]},
            "topK": 5,
        },
    )
    assert missed.status_code == 200, missed.text
    assert missed.json()["chunks"] == []


def test_openai_embeddings_require_api_key():
    from app.config import settings
    from app.embed import embed_texts

    previous = settings.openai_api_key
    settings.openai_api_key = ""
    try:
        embed_texts(["raising tank"], "text-embedding-3-small", 384)
        raise AssertionError("expected missing API key to fail")
    except RuntimeError as err:
        assert "OPENAI_API_KEY" in str(err)
    finally:
        settings.openai_api_key = previous
