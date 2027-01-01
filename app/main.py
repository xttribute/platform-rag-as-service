import json
from contextlib import asynccontextmanager
from typing import Any

from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import UploadFile
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from psycopg.types.json import Json

from app.auth import require_admin, require_tenant
from app.bootstrap import bootstrap
from app.config import settings
from app.db import connect, ensure_tenant, get_tenant, list_tenants, tenant_schema, update_placement, upsert_credential
from app.hashing import sha256_text
from app.ids import validate_corpus_id, validate_tenant_id
from app.ingest import accept_document, resolve_payload
from app.object_store import object_store
from app.bindings import delete_binding, get_binding, list_bindings, resolve_consume, upsert_binding
from app.query import query_answer
from app.retrieve import retrieve_pack
from app.schemas import (
    BindingBody,
    CorpusCreate,
    DocumentIngest,
    ExtractorsBody,
    OntologyBody,
    PlacementBody,
    QueryRequest,
    RetrieveRequest,
    TenantCreate,
)
from app.worker import drain_queued, process_job, reseal_corpus

@asynccontextmanager
async def lifespan(_: FastAPI):
    bootstrap()
    if settings.rag_worker_inline:
        for pair in settings.rag_bootstrap_tenants.split(","):
            tenant_id = pair.split(":", 1)[0].strip()
            if tenant_id:
                drain_queued(tenant_id)
    yield


app = FastAPI(title="RAG as a Service", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[origin.strip() for origin in settings.rag_cors_origins.split(",") if origin.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
CONSOLE_DIR = Path(__file__).parent / "console"
app.mount("/console", StaticFiles(directory=CONSOLE_DIR, html=True), name="console")
app.mount("/rag/console", StaticFiles(directory=CONSOLE_DIR, html=True), name="console_rag")


@app.middleware("http")
async def strip_rag_prefix(request, call_next):
    path = request.scope.get("path") or ""
    if path == "/rag" or path.startswith("/rag/"):
        request.scope["path"] = path[4:] or "/"
    return await call_next(request)


@app.middleware("http")
async def console_no_cache(request, call_next):
    response = await call_next(request)
    path = request.url.path
    if path in {"/console", "/rag/console"} or path.startswith("/console/") or path.startswith("/rag/console/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/")
def root() -> RedirectResponse:
    return RedirectResponse(url="/console/")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/console")
def console_redirect() -> RedirectResponse:
    return RedirectResponse(url="/console/")


DEFAULT_PLACEMENT = {
    "mode": "saas_shared",
    "corpusStore": "postgres",
    "vectorStore": "pgvector",
    "objectStore": "local",
}
ALLOWED_PLACEMENT = {
    "mode": {"saas_shared", "byok", "oss"},
    "corpusStore": {"postgres"},
    "vectorStore": {"pgvector"},
    "objectStore": {"local", "gcs"},
}


def _tenant_payload(row: dict[str, Any]) -> dict[str, Any]:
    placement = dict(row.get("placement") or DEFAULT_PLACEMENT)
    return {
        "tenantId": row["tenant_id"],
        "status": row["status"],
        "schemaName": row["schema_name"],
        "placement": placement,
        "objectStoreRuntime": "local",
    }


def _validate_placement(body: PlacementBody) -> dict[str, Any]:
    payload = body.model_dump()
    for field, allowed in ALLOWED_PLACEMENT.items():
        if payload[field] not in allowed:
            raise HTTPException(status_code=400, detail=f"unsupported {field}")
    return payload


@app.get("/v1/admin/tenants")
def admin_list_tenants(_: str = Depends(require_admin)) -> dict[str, Any]:
    tenants = []
    for row in list_tenants():
        payload = _tenant_payload(row)
        payload["apiKey"] = row.get("api_key")
        tenants.append(payload)
    return {"tenants": tenants}


@app.post("/v1/tenants")
def create_tenant(body: TenantCreate, _: str = Depends(require_admin)) -> dict[str, Any]:
    try:
        tenant_id = validate_tenant_id(body.tenantId)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    api_key = body.apiKey.strip()
    if not api_key:
        raise HTTPException(status_code=400, detail="apiKey is required")
    try:
        get_tenant(tenant_id)
        raise HTTPException(status_code=409, detail="tenant already exists")
    except KeyError:
        pass
    placement = _validate_placement(body.placement or PlacementBody())
    ensure_tenant(tenant_id, placement)
    update_placement(tenant_id, placement)
    upsert_credential(tenant_id, sha256_text(api_key), api_key)
    return {**_tenant_payload(get_tenant(tenant_id)), "apiKey": api_key}


@app.get("/v1/tenant")
def read_tenant(tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    return _tenant_payload(get_tenant(tenant_id))


@app.put("/v1/tenant/placement")
def put_placement(body: PlacementBody, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    placement = _validate_placement(body)
    return _tenant_payload(update_placement(tenant_id, placement))


@app.put("/v1/ontology")
def put_ontology(body: OntologyBody, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    payload = body.model_dump()
    with connect() as conn:
        conn.execute(
            f"""
            INSERT INTO {schema}.ontology (id, body, updated_at)
            VALUES (1, %s, now())
            ON CONFLICT (id) DO UPDATE SET body = EXCLUDED.body, updated_at = now()
            """,
            (Json(payload),),
        )
    return {"tenantId": tenant_id, "ontology": payload}


@app.get("/v1/ontology")
def get_ontology(tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        row = conn.execute(f"SELECT body FROM {schema}.ontology WHERE id = 1").fetchone()
    return {"tenantId": tenant_id, "ontology": row["body"] if row else OntologyBody().model_dump()}


@app.get("/v1/extractors")
def get_extractors(tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    ontology = get_ontology(tenant_id)
    return {"tenantId": tenant_id, "extractors": ontology["ontology"].get("extractors") or []}


@app.put("/v1/extractors")
def put_extractors(body: ExtractorsBody, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    current = get_ontology(tenant_id)["ontology"]
    current["extractors"] = body.extractors
    saved = put_ontology(OntologyBody(**current), tenant_id)
    return {"tenantId": tenant_id, "extractors": saved["ontology"].get("extractors") or []}


@app.post("/v1/corpora")
def create_corpus(body: CorpusCreate, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    corpus_id = validate_corpus_id(body.corpusId)
    model = body.embeddingModelRef or settings.embedding_model
    dim = body.dimensions or settings.embedding_dim
    if dim != settings.embedding_dim:
        raise HTTPException(status_code=400, detail="dimensions must match the service embedding pin")
    with connect() as conn:
        existing = conn.execute(
            f"SELECT corpus_id FROM {schema}.corpora WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="corpus already exists")
        conn.execute(
            f"""
            INSERT INTO {schema}.corpora (
                corpus_id, name, index_mode, embedding_model_ref, dimensions, chunk_size, chunk_overlap
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                corpus_id,
                body.name or corpus_id,
                body.indexMode,
                model,
                dim,
                body.chunkSize,
                body.chunkOverlap,
            ),
        )
    return get_corpus(corpus_id, tenant_id)


@app.get("/v1/corpora")
def list_corpora(tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT corpus_id, name, revision, corpus_hash, index_mode FROM {schema}.corpora ORDER BY corpus_id"
        ).fetchall()
    return {"corpora": rows}


@app.get("/v1/corpora/{corpus_id}")
def get_corpus(corpus_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        corpus = conn.execute(
            f"SELECT * FROM {schema}.corpora WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchone()
        if not corpus:
            raise HTTPException(status_code=404, detail="corpus not found")
        counts = conn.execute(
            f"""
            SELECT
              (SELECT count(*) FROM {schema}.documents WHERE corpus_id = %s) AS documents,
              (SELECT count(*) FROM {schema}.chunks WHERE corpus_id = %s) AS chunks
            """,
            (corpus_id, corpus_id),
        ).fetchone()
    return {
        "corpusId": corpus["corpus_id"],
        "name": corpus["name"],
        "revision": corpus["revision"],
        "indexMode": corpus["index_mode"],
        "embeddingModelRef": corpus["embedding_model_ref"],
        "dimensions": corpus["dimensions"],
        "chunkSize": corpus["chunk_size"],
        "chunkOverlap": corpus["chunk_overlap"],
        "corpusHash": corpus["corpus_hash"],
        "counts": counts,
    }


@app.post("/v1/corpora/{corpus_id}/documents", status_code=202)
async def ingest_document(
    corpus_id: str,
    request: Request,
    background: BackgroundTasks,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if not isinstance(upload, UploadFile):
            raise HTTPException(status_code=400, detail="file is required")
        data = await upload.read()
        metadata_raw = str(form.get("metadata") or "{}")
        try:
            metadata = json.loads(metadata_raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail="metadata must be JSON") from exc
        accepted = accept_document(
            tenant_id=tenant_id,
            corpus_id=corpus_id,
            source_uri=str(form.get("sourceUri") or upload.filename or "upload"),
            source_version=str(form.get("sourceVersion") or "1"),
            content_type=str(form.get("contentType") or upload.content_type or "application/octet-stream"),
            data=data,
            metadata=metadata,
            filename=upload.filename,
            artifact_class=str(form.get("artifactClass") or "") or None,
        )
    else:
        body = DocumentIngest.model_validate(await request.json())
        data, resolved_type, filename = resolve_payload(body)
        accepted = accept_document(
            tenant_id=tenant_id,
            corpus_id=corpus_id,
            source_uri=body.sourceUri,
            source_version=body.sourceVersion,
            content_type=resolved_type,
            data=data,
            metadata=body.metadata,
            filename=filename or body.filename,
            artifact_class=body.artifactClass,
        )

    if settings.rag_worker_inline and not accepted.get("idempotent"):
        background.add_task(process_job, tenant_id, accepted["jobId"])
    return accepted


@app.get("/v1/jobs/{job_id}")
def get_job(job_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        job = conn.execute(
            f"SELECT * FROM {schema}.jobs WHERE job_id = %s",
            (job_id,),
        ).fetchone()
    if not job:
        raise HTTPException(status_code=404, detail="job not found")
    return {
        "jobId": job["job_id"],
        "corpusId": job["corpus_id"],
        "documentId": job["document_id"],
        "state": job["state"],
        "error": job["error"],
    }


@app.get("/v1/corpora/{corpus_id}/documents")
def list_documents(corpus_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        corpus = conn.execute(
            f"SELECT corpus_id FROM {schema}.corpora WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchone()
        if not corpus:
            raise HTTPException(status_code=404, detail="corpus not found")
        rows = conn.execute(
            f"""
            SELECT document_id, source_uri, source_version, content_type, filename,
                   artifact_class, status, metadata, extract_text, updated_at
            FROM {schema}.documents
            WHERE corpus_id = %s
            ORDER BY updated_at DESC
            """,
            (corpus_id,),
        ).fetchall()
    return {
        "documents": [
            {
                "documentId": row["document_id"],
                "sourceUri": row["source_uri"],
                "sourceVersion": row["source_version"],
                "contentType": row["content_type"],
                "filename": row["filename"],
                "artifactClass": row["artifact_class"],
                "status": row["status"],
                "metadata": row["metadata"],
                "extractText": row["extract_text"],
            }
            for row in rows
        ]
    }


def _load_document(schema: str, corpus_id: str, document_id: str) -> dict[str, Any]:
    with connect() as conn:
        document = conn.execute(
            f"""
            SELECT * FROM {schema}.documents
            WHERE corpus_id = %s AND document_id = %s
            """,
            (corpus_id, document_id),
        ).fetchone()
    if not document:
        raise HTTPException(status_code=404, detail="document not found")
    return document


@app.get("/v1/corpora/{corpus_id}/documents/{document_id}/content")
def get_document_content(
    corpus_id: str,
    document_id: str,
    raw: bool = False,
    tenant_id: str = Depends(require_tenant),
):
    schema = tenant_schema(tenant_id)
    document = _load_document(schema, corpus_id, document_id)
    data = object_store.get_bytes(document["blob_ref"])
    if raw or not (document["content_type"] or "").startswith("text/"):
        filename = document["filename"] or f"{document_id}"
        return Response(
            content=data,
            media_type=document["content_type"] or "application/octet-stream",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    return {
        "documentId": document_id,
        "sourceUri": document["source_uri"],
        "contentType": document["content_type"],
        "text": data.decode("utf-8"),
    }


@app.delete("/v1/corpora/{corpus_id}/documents/{document_id}")
def delete_document(
    corpus_id: str,
    document_id: str,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    document = _load_document(schema, corpus_id, document_id)
    with connect() as conn:
        conn.execute(f"DELETE FROM {schema}.jobs WHERE document_id = %s", (document_id,))
        conn.execute(
            f"DELETE FROM {schema}.documents WHERE corpus_id = %s AND document_id = %s",
            (corpus_id, document_id),
        )
    object_store.delete(document["blob_ref"])
    reseal_corpus(tenant_id, corpus_id)
    return {"documentId": document_id, "deleted": True}


@app.get("/v1/corpora/{corpus_id}/extracts")
def list_extracts(corpus_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT extract_id, document_id, body, lexical_text, content_hash, metadata
            FROM {schema}.extracts
            WHERE corpus_id = %s
            ORDER BY created_at DESC
            """,
            (corpus_id,),
        ).fetchall()
    return {
        "extracts": [
            {
                "extractId": row["extract_id"],
                "documentId": row["document_id"],
                "body": row["body"],
                "lexicalText": row["lexical_text"],
                "contentHash": row["content_hash"],
                "metadata": row["metadata"],
            }
            for row in rows
        ]
    }


@app.get("/v1/corpora/{corpus_id}/extracts/{artifact_id}")
def get_extract(
    corpus_id: str,
    artifact_id: str,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        row = conn.execute(
            f"""
            SELECT * FROM {schema}.extracts
            WHERE corpus_id = %s AND (extract_id = %s OR document_id = %s)
            """,
            (corpus_id, artifact_id, artifact_id),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="extract not found")
    return {
        "extractId": row["extract_id"],
        "documentId": row["document_id"],
        "corpusId": corpus_id,
        "body": row["body"],
        "lexicalText": row["lexical_text"],
        "contentHash": row["content_hash"],
        "metadata": row["metadata"],
    }


@app.get("/v1/corpora/{corpus_id}/instructions/{name}")
def get_instruction(
    corpus_id: str,
    name: str,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        row = conn.execute(
            f"""
            SELECT * FROM {schema}.instructions
            WHERE corpus_id = %s AND name = %s AND status = 'active'
            ORDER BY created_at DESC
            LIMIT 1
            """,
            (corpus_id, name),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="instruction not found")
    return {
        "name": row["name"],
        "version": row["version"],
        "text": row["text"],
        "documentId": row["document_id"],
        "corpusId": corpus_id,
    }


def _consume_args(body: RetrieveRequest, tenant_id: str) -> dict[str, Any]:
    return resolve_consume(
        tenant_id,
        corpus_ids=body.corpusIds,
        binding_id=body.bindingId,
        filters=body.filters,
        top_k=body.topK,
        min_score=body.minScore,
        search_type=body.searchType,
        instructions=getattr(body, "instructions", None),
    )


@app.post("/v1/bindings")
def create_binding(body: BindingBody, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    return upsert_binding(tenant_id, body.model_dump())


@app.put("/v1/bindings/{binding_id}")
def put_binding(
    binding_id: str,
    body: BindingBody,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    payload = body.model_dump()
    payload["bindingId"] = binding_id
    return upsert_binding(tenant_id, payload)


@app.get("/v1/bindings")
def get_bindings(tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    return {"bindings": list_bindings(tenant_id)}


@app.get("/v1/bindings/{binding_id}")
def read_binding(binding_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    return get_binding(tenant_id, binding_id)


@app.delete("/v1/bindings/{binding_id}")
def remove_binding(binding_id: str, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    return delete_binding(tenant_id, binding_id)


@app.post("/v1/retrieve")
def retrieve(body: RetrieveRequest, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    resolved = _consume_args(body, tenant_id)
    try:
        pack = retrieve_pack(
            tenant_id=tenant_id,
            corpus_ids=resolved["corpusIds"],
            query=body.query,
            filters=resolved["filters"],
            top_k=resolved["topK"],
            search_type=resolved["searchType"],
            min_score=resolved["minScore"],
        )
        pack["bindingId"] = resolved["bindingId"]
        return pack
    except KeyError:
        raise HTTPException(status_code=404, detail="corpus not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/v1/query")
def query(body: QueryRequest, tenant_id: str = Depends(require_tenant)) -> dict[str, Any]:
    resolved = _consume_args(body, tenant_id)
    try:
        return query_answer(
            tenant_id=tenant_id,
            corpus_ids=resolved["corpusIds"],
            query=body.query,
            filters=resolved["filters"],
            top_k=resolved["topK"],
            search_type=resolved["searchType"],
            min_score=resolved["minScore"],
            instructions=resolved["instructions"],
            binding_id=resolved["bindingId"],
        )
    except KeyError:
        raise HTTPException(status_code=404, detail="corpus not found")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/v1/corpora/{corpus_id}/search")
def search_corpus(
    corpus_id: str,
    body: RetrieveRequest,
    tenant_id: str = Depends(require_tenant),
) -> dict[str, Any]:
    body.corpusIds = [corpus_id]
    return retrieve(body, tenant_id)
