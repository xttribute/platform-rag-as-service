-- Applied once per tenant schema. {schema} and {dim} are filled by migrate.py.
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
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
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
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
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
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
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
    filters JSONB NOT NULL DEFAULT '{}'::jsonb,
    top_k INTEGER NOT NULL DEFAULT 12,
    min_score DOUBLE PRECISION,
    search_type TEXT NOT NULL DEFAULT 'hybrid',
    instructions TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE {schema}.documents ADD COLUMN IF NOT EXISTS artifact_class TEXT;
ALTER TABLE {schema}.documents ADD COLUMN IF NOT EXISTS filename TEXT;
ALTER TABLE {schema}.documents ADD COLUMN IF NOT EXISTS extract_text TEXT;
