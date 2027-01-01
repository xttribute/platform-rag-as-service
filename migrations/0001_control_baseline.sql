CREATE SCHEMA IF NOT EXISTS rag_control;

CREATE TABLE IF NOT EXISTS rag_control.schema_migrations (
    id TEXT PRIMARY KEY,
    checksum TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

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

ALTER TABLE rag_control.credentials ADD COLUMN IF NOT EXISTS api_key TEXT;
