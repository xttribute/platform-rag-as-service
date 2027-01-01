# RAG as a Service

General multi-tenant RAG service. Phase 4 adds tenant onboard APIs and a general console for tenant setup.

## Phase 1

- Credential → `tenantId`. Body `tenantId` is ignored.
- PostgreSQL corpus store, schema per tenant.
- pgvector embeddings in the tenant schema.
- Inline text ingest returns `202` and a job id.
- Retrieve returns a cited context pack with `corpusHash`.

## Phase 2

- File upload, `blobRef`, and structured JSON ingest.
- Golden copy download.
- PDF / Office parse.
- Classify unstructured, structured, instruction.
- Structured extracts with exact/lexical read and no vector.
- Media extract port: tenant extractor URL, or RAG default extractor.
- Delete document purges bytes and derivatives.
- RAG Console portal at `/console` adds file ingest, documents, extractors, download, and delete.

## Phase 3

- `POST /v1/query` retrieves, then returns an answer with citations.
- Bindings / profiles set default corpora, filters, `topK`, search type, and instructions.
- Lexical and exact search types on retrieve and query.
- Python SDK in `sdk/python/rag_sdk.py` and JS SDK in `sdk/js/rag-sdk.mjs`.
- RAG Console portal adds query, citations, and bindings.

## Phase 4 onboard

- Admin key creates a tenant and API key. The RAG operator provides the admin key from `RAG_ADMIN_KEY`.
- The tenant API key is chosen at create time. Callers use that key. The tenant id is not a credential.
- Tenant placement: SaaS shared, Postgres, pgvector, local or GCS object-store setting.
- RAG Console at `/console` is a general step-tab portal: tenant, placement, ontology JSON, extractors, corpus, ingest, documents, retrieve, query, and bindings.
- Extract-only changes on the current Xttribute agents come after this onboard.

## Local run

```bash
cp .env.example .env
docker compose up --build
```

API: `http://localhost:8900`
Console: `http://localhost:8900/console`

Bootstrap tenants from `.env.example`:

- `tenant_a` / `key-tenant-a`
- `tenant_b` / `key-tenant-b`
- Admin key: `key-rag-admin` (platform operator; creates tenants)
- Tenant `xttribute` local API key, if created: `key-xttribute`

```bash
curl -s http://localhost:8900/health

curl -s -X POST http://localhost:8900/v1/corpora \
  -H "Authorization: Bearer key-tenant-a" \
  -H "Content-Type: application/json" \
  -d '{"corpusId":"notes","name":"Notes"}'

curl -s -X POST http://localhost:8900/v1/corpora/notes/documents \
  -H "Authorization: Bearer key-tenant-a" \
  -H "Content-Type: application/json" \
  -d '{"sourceUri":"doc://1","text":"Walnut lounge chair","metadata":{"kind":"note"}}'
```

Local and deployed retrieve use `text-embedding-3-small` with `EMBEDDING_DIM=384` and `OPENAI_API_KEY`. Pytest pins `local-hash-v1` so unit tests can run without an API key. Query uses a local extractive answer unless `OPENAI_API_KEY` is set, then it calls `GENERATION_MODEL` (default `gpt-4o-mini`). After changing the embedding pin, re-embed existing corpora.

Python SDK sample:

```bash
PYTHONPATH=sdk/python .venv/bin/python examples/sdk_sample.py
```

## Tests

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d postgres
pytest -q
```
