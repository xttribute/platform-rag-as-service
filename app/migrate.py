from __future__ import annotations

import hashlib
from pathlib import Path

from app.config import settings
from app.db import connect
from app.ids import schema_for_tenant, validate_tenant_id

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"


def _checksum(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _migration_files() -> list[Path]:
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def _render(sql: str, schema: str | None = None) -> str:
    rendered = sql.replace("{dim}", str(settings.embedding_dim))
    if schema:
        rendered = rendered.replace("{schema}", schema)
    return rendered


def apply_migrations() -> list[str]:
    applied: list[str] = []
    with connect() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("CREATE SCHEMA IF NOT EXISTS rag_control")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rag_control.schema_migrations (
                id TEXT PRIMARY KEY,
                checksum TEXT NOT NULL,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        rows = conn.execute("SELECT id, checksum FROM rag_control.schema_migrations").fetchall()
        seen = {row["id"]: row["checksum"] for row in rows}
        tenants = []
        tenants_table = conn.execute("SELECT to_regclass('rag_control.tenants') AS rel").fetchone()
        if tenants_table and tenants_table["rel"]:
            tenants = [
                row["tenant_id"]
                for row in conn.execute("SELECT tenant_id FROM rag_control.tenants").fetchall()
            ]

        for path in _migration_files():
            raw = path.read_text()
            checksum = _checksum(raw)
            migration_id = path.name
            if migration_id in seen:
                if seen[migration_id] != checksum:
                    raise RuntimeError(f"migration {migration_id} checksum changed after apply")
                continue
            if "{schema}" in raw:
                schemas = [schema_for_tenant(validate_tenant_id(tenant_id)) for tenant_id in tenants]
                for schema in schemas:
                    conn.execute(_render(raw, schema))
            else:
                conn.execute(_render(raw))
            conn.execute(
                "INSERT INTO rag_control.schema_migrations (id, checksum) VALUES (%s, %s)",
                (migration_id, checksum),
            )
            applied.append(migration_id)
    return applied


def apply_tenant_migrations(tenant_id: str) -> None:
    schema = schema_for_tenant(validate_tenant_id(tenant_id))
    with connect() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        for path in _migration_files():
            raw = path.read_text()
            if "{schema}" not in raw:
                continue
            conn.execute(_render(raw, schema))


if __name__ == "__main__":
    done = apply_migrations()
    print("applied:", ", ".join(done) if done else "(none)")
