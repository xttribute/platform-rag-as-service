from contextlib import contextmanager
from typing import Any, Iterator

import psycopg
from pgvector.psycopg import register_vector
from psycopg.rows import dict_row
from psycopg.types.json import Json

from app.config import settings
from app.hashing import sha256_text
from app.ids import schema_for_tenant, validate_tenant_id


CONTROL_DDL = """
CREATE SCHEMA IF NOT EXISTS rag_control;

CREATE TABLE IF NOT EXISTS rag_control.tenants (
    tenant_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'active',
    schema_name TEXT NOT NULL UNIQUE,
    placement JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS rag_control.credentials (
    key_hash TEXT PRIMARY KEY,
    tenant_id TEXT NOT NULL REFERENCES rag_control.tenants(tenant_id),
    api_key TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def tenant_ddl(schema: str, dim: int) -> str:
    return f"""
CREATE SCHEMA IF NOT EXISTS {schema};

CREATE TABLE IF NOT EXISTS {schema}.ontology (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    body JSONB NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.corpora (
    corpus_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    revision INTEGER NOT NULL DEFAULT 1,
    index_mode TEXT NOT NULL DEFAULT 'auto',
    embedding_model_ref TEXT NOT NULL,
    dimensions INTEGER NOT NULL,
    chunk_size INTEGER NOT NULL DEFAULT 800,
    chunk_overlap INTEGER NOT NULL DEFAULT 100,
    corpus_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.documents (
    document_id TEXT PRIMARY KEY,
    corpus_id TEXT NOT NULL REFERENCES {schema}.corpora(corpus_id) ON DELETE CASCADE,
    source_uri TEXT NOT NULL,
    source_version TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    blob_ref TEXT,
    content_type TEXT NOT NULL DEFAULT 'text/plain',
    metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    status TEXT NOT NULL DEFAULT 'accepted',
    artifact_class TEXT,
    filename TEXT,
    extract_text TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (corpus_id, source_uri, source_version)
);

CREATE TABLE IF NOT EXISTS {schema}.chunks (
    chunk_id TEXT PRIMARY KEY,
    corpus_id TEXT NOT NULL REFERENCES {schema}.corpora(corpus_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES {schema}.documents(document_id) ON DELETE CASCADE,
    ordinal INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    embedding_model_ref TEXT NOT NULL,
    embedding vector({dim}) NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED
);

CREATE INDEX IF NOT EXISTS {schema}_chunks_corpus_idx ON {schema}.chunks (corpus_id);
CREATE INDEX IF NOT EXISTS {schema}_chunks_tsv_idx ON {schema}.chunks USING GIN (tsv);
CREATE INDEX IF NOT EXISTS {schema}_chunks_embedding_idx
    ON {schema}.chunks USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS {schema}.extracts (
    extract_id TEXT PRIMARY KEY,
    corpus_id TEXT NOT NULL REFERENCES {schema}.corpora(corpus_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES {schema}.documents(document_id) ON DELETE CASCADE,
    body JSONB NOT NULL,
    lexical_text TEXT NOT NULL DEFAULT '',
    content_hash TEXT NOT NULL,
    metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.instructions (
    instruction_id TEXT PRIMARY KEY,
    corpus_id TEXT NOT NULL REFERENCES {schema}.corpora(corpus_id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES {schema}.documents(document_id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    text TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.jobs (
    job_id TEXT PRIMARY KEY,
    corpus_id TEXT NOT NULL,
    document_id TEXT,
    state TEXT NOT NULL,
    error TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS {schema}.bindings (
    binding_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    corpus_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    filters JSONB NOT NULL DEFAULT '{{}}'::jsonb,
    top_k INTEGER NOT NULL DEFAULT 12,
    min_score DOUBLE PRECISION,
    search_type TEXT NOT NULL DEFAULT 'hybrid',
    instructions TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


@contextmanager
def connect() -> Iterator[psycopg.Connection]:
    conn = psycopg.connect(settings.database_url, row_factory=dict_row)
    try:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.commit()
        register_vector(conn)
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_control() -> None:
    from app.config import settings
    from app.migrate import apply_migrations

    if settings.rag_migrate_on_start:
        apply_migrations()


def ensure_tenant(tenant_id: str, placement: dict[str, Any] | None = None) -> str:
    tenant_id = validate_tenant_id(tenant_id)
    schema = schema_for_tenant(tenant_id)
    placement = placement or {
        "mode": "saas_shared",
        "corpusStore": "postgres",
        "vectorStore": "pgvector",
        "objectStore": "local",
    }
    with connect() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute(
            """
            INSERT INTO rag_control.tenants (tenant_id, schema_name, placement)
            VALUES (%s, %s, %s)
            ON CONFLICT (tenant_id) DO NOTHING
            """,
            (tenant_id, schema, Json(placement)),
        )
    from app.migrate import apply_tenant_migrations

    apply_tenant_migrations(tenant_id)
    return schema


def upsert_credential(tenant_id: str, key_hash: str, api_key: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO rag_control.credentials (key_hash, tenant_id, api_key)
            VALUES (%s, %s, %s)
            ON CONFLICT (key_hash) DO UPDATE SET
                tenant_id = EXCLUDED.tenant_id,
                api_key = COALESCE(EXCLUDED.api_key, rag_control.credentials.api_key)
            """,
            (key_hash, tenant_id, api_key),
        )


def remember_api_key(api_key: str) -> None:
    key_hash = sha256_text(api_key)
    with connect() as conn:
        conn.execute(
            """
            UPDATE rag_control.credentials
            SET api_key = %s
            WHERE key_hash = %s AND (api_key IS NULL OR api_key = '')
            """,
            (api_key, key_hash),
        )


def tenant_for_key_hash(key_hash: str) -> str | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT tenant_id FROM rag_control.credentials WHERE key_hash = %s",
            (key_hash,),
        ).fetchone()
    return row["tenant_id"] if row else None


def get_tenant(tenant_id: str) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT tenant_id, status, schema_name, placement
            FROM rag_control.tenants
            WHERE tenant_id = %s
            """,
            (tenant_id,),
        ).fetchone()
    if not row or row["status"] != "active":
        raise KeyError(tenant_id)
    return row


def list_tenants() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT
                t.tenant_id,
                t.status,
                t.schema_name,
                t.placement,
                (
                    SELECT c.api_key
                    FROM rag_control.credentials c
                    WHERE c.tenant_id = t.tenant_id
                    ORDER BY c.created_at DESC
                    LIMIT 1
                ) AS api_key
            FROM rag_control.tenants t
            ORDER BY t.tenant_id
            """
        ).fetchall()
    return list(rows)


def update_placement(tenant_id: str, placement: dict[str, Any]) -> dict[str, Any]:
    tenant_id = validate_tenant_id(tenant_id)
    with connect() as conn:
        updated = conn.execute(
            """
            UPDATE rag_control.tenants
            SET placement = %s
            WHERE tenant_id = %s
            RETURNING tenant_id, status, schema_name, placement
            """,
            (Json(placement), tenant_id),
        ).fetchone()
    if not updated:
        raise KeyError(tenant_id)
    return updated


def tenant_schema(tenant_id: str) -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT schema_name, status FROM rag_control.tenants WHERE tenant_id = %s",
            (tenant_id,),
        ).fetchone()
    if not row or row["status"] != "active":
        raise KeyError(tenant_id)
    return row["schema_name"]
