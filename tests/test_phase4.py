import uuid

from fastapi.testclient import TestClient

from tests.test_phase1 import KEY_A, KEY_B, TENANT_A, auth, client, wait_job
from tests.test_phase2 import _png_bytes

ADMIN = {"Authorization": "Bearer key-rag-admin"}


def test_console_phase4_onboard_controls(client: TestClient):
    page = client.get("/console/")
    assert page.status_code == 200
    assert "Create tenant" in page.text
    assert "Issue API key" in page.text
    assert "Checking Xttribute admin session" in page.text
    script = client.get("/console/app.js")
    assert "requireAdminSession" in script.text
    assert "state.sessionToken" in script.text
    assert "key-xttribute" not in page.text
    assert "key-rag-admin" not in page.text
    assert 'id="api-key"' not in page.text
    assert 'id="admin-key"' not in page.text
    assert "data-tab=\"ontology\"" in page.text
    assert "Load Xttribute ontology" not in page.text
    assert "Create Fun corpus" not in page.text
    script = client.get("/console/app.js")
    assert "/v1/tenants" in script.text
    assert "showTab" in script.text


def test_admin_creates_tenant_and_isolation(client: TestClient):
    tenant_id = f"t{uuid.uuid4().hex[:8]}"
    api_key = f"key-{tenant_id}"
    created = client.post(
        "/v1/tenants",
        headers=ADMIN,
        json={
            "tenantId": tenant_id,
            "apiKey": api_key,
            "placement": {
                "mode": "saas_shared",
                "corpusStore": "postgres",
                "vectorStore": "pgvector",
                "objectStore": "local",
            },
        },
    )
    assert created.status_code == 200, created.text
    assert created.json()["tenantId"] == tenant_id
    assert created.json()["placement"]["vectorStore"] == "pgvector"

    denied = client.post(
        "/v1/tenants",
        headers=auth(KEY_A),
        json={"tenantId": f"t{uuid.uuid4().hex[:8]}", "apiKey": "key-other"},
    )
    assert denied.status_code == 401

    tenant = client.get("/v1/tenant", headers=auth(api_key))
    assert tenant.status_code == 200
    assert tenant.json()["tenantId"] == tenant_id

    stolen = client.get("/v1/corpora", headers=auth(KEY_B))
    assert stolen.status_code == 200
    listed = client.get("/v1/admin/tenants", headers=ADMIN)
    match = next(item for item in listed.json()["tenants"] if item["tenantId"] == tenant_id)
    assert match["apiKey"] == api_key
    tenant_view = client.get("/v1/tenant", headers=auth(api_key))
    assert "apiKey" not in tenant_view.json()


def test_xttribute_onboard_ontology_extract_and_retrieve(client: TestClient):
    tenant_id = f"x{uuid.uuid4().hex[:8]}"
    api_key = f"key-{tenant_id}"
    created = client.post(
        "/v1/tenants",
        headers=ADMIN,
        json={"tenantId": tenant_id, "apiKey": api_key},
    )
    assert created.status_code == 200, created.text

    ontology = {
        "kinds": [
            {"kind": "photo", "artifact": "unstructured", "mediaExtract": "image", "extractorRef": "xttribute-image-extract"},
            {"kind": "keynote", "artifact": "unstructured"},
            {"kind": "attribute", "artifact": "structured"},
        ],
        "metadataFields": ["funId", "xid", "kind", "objectId", "public", "keywords"],
        "scopeLevels": [
            {"level": "fun", "filterField": "funId"},
            {"level": "xttribute", "filterField": "xid"},
        ],
        "extractors": [],
    }
    saved = client.put("/v1/ontology", headers=auth(api_key), json=ontology)
    assert saved.status_code == 200, saved.text

    corpus_id = "fun_altumforest"
    corpus = client.post(
        "/v1/corpora",
        headers=auth(api_key),
        json={"corpusId": corpus_id, "name": "Fun altumforest"},
    )
    assert corpus.status_code == 200, corpus.text

    ingest = client.post(
        f"/v1/corpora/{corpus_id}/documents",
        headers=auth(api_key),
        files={"file": ("chair.png", _png_bytes(), "image/png")},
        data={
            "sourceUri": "oms://photo/chair-1",
            "metadata": '{"funId":"altumforest","xid":"xid-1","kind":"photo","objectId":"chair-1","public":true}',
        },
    )
    assert ingest.status_code == 202, ingest.text
    job = wait_job(client, api_key, ingest.json()["jobId"])
    assert job["state"] == "succeeded", job

    documents = client.get(f"/v1/corpora/{corpus_id}/documents", headers=auth(api_key))
    extract_text = documents.json()["documents"][0]["extractText"]
    assert extract_text
    assert "chair" in extract_text.lower()

    retrieve = client.post(
        "/v1/retrieve",
        headers=auth(api_key),
        json={
            "corpusIds": [corpus_id],
            "query": "chair",
            "filters": {"xid": "xid-1"},
            "searchType": "hybrid",
        },
    )
    assert retrieve.status_code == 200, retrieve.text
    assert retrieve.json()["chunks"]
    assert retrieve.json()["chunks"][0]["metadata"]["xid"] == "xid-1"

    other = client.post(
        "/v1/retrieve",
        headers=auth(KEY_A),
        json={"corpusIds": [corpus_id], "query": "chair"},
    )
    assert other.status_code == 404


def test_admin_identity_session_opens_console_tenant(client: TestClient, monkeypatch):
    from app import auth as auth_module
    from app.config import settings

    monkeypatch.setattr(settings, "rag_console_tenant_id", TENANT_A)
    monkeypatch.setattr(auth_module, "identity_admin", lambda token: token == "admin-session")

    ontology = client.get("/v1/ontology", headers=auth("admin-session"))
    assert ontology.status_code == 200, ontology.text
    assert ontology.json()["tenantId"] == TENANT_A

    listed = client.get("/v1/admin/tenants", headers=auth("admin-session"))
    assert listed.status_code == 200, listed.text
    assert any(item["tenantId"] == TENANT_A for item in listed.json()["tenants"])

    denied = client.get("/v1/ontology", headers=auth("member-session"))
    assert denied.status_code == 401

    key_call = client.get("/v1/ontology", headers=auth(KEY_A))
    assert key_call.status_code == 200
    assert key_call.json()["tenantId"] == TENANT_A
