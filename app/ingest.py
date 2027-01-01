import base64
import json
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from psycopg.types.json import Json

from app.config import settings
from app.db import connect, tenant_schema
from app.hashing import sha256_bytes, sha256_json, sha256_text
from app.ids import new_id
from app.object_store import object_store
from app.schemas import DocumentIngest


def _guess_content_type(filename: str | None, fallback: str) -> str:
    name = (filename or "").lower()
    mapping = {
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".csv": "text/csv",
        ".json": "application/json",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".mp4": "video/mp4",
        ".txt": "text/plain",
        ".md": "text/markdown",
    }
    for suffix, content_type in mapping.items():
        if name.endswith(suffix):
            return content_type
    return fallback


def resolve_payload(body: DocumentIngest) -> tuple[bytes, str, str | None]:
    filename = body.filename
    content_type = body.contentType or "application/octet-stream"
    if body.fileBase64:
        data = base64.b64decode(body.fileBase64)
        return data, _guess_content_type(filename, content_type), filename
    if body.blobRef:
        path = Path(body.blobRef)
        if not path.exists():
            raise HTTPException(status_code=400, detail="blobRef not found")
        data = path.read_bytes()
        filename = filename or path.name
        return data, _guess_content_type(filename, content_type), filename
    if body.structured is not None:
        data = json.dumps(body.structured, ensure_ascii=False).encode("utf-8")
        return data, "application/json", filename or "record.json"
    if body.text is not None:
        if not body.text.strip() and not (body.contentType or "").startswith("application/json"):
            raise HTTPException(status_code=400, detail="text is required")
        data = body.text.encode("utf-8")
        return data, content_type if content_type != "application/octet-stream" else "text/plain", filename
    raise HTTPException(status_code=400, detail="text, structured, file, or blobRef is required")


def accept_document(
    *,
    tenant_id: str,
    corpus_id: str,
    source_uri: str,
    source_version: str,
    content_type: str,
    data: bytes,
    metadata: dict[str, Any],
    filename: str | None = None,
    artifact_class: str | None = None,
) -> dict[str, Any]:
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(status_code=413, detail="payload too large")
    if content_type.startswith("text/") and len(data) > settings.max_inline_text_bytes:
        raise HTTPException(status_code=413, detail="text too large")

    schema = tenant_schema(tenant_id)
    content_hash = sha256_bytes(data)
    suffix = Path(filename).suffix if filename else (".txt" if content_type.startswith("text/") else "")

    with connect() as conn:
        corpus = conn.execute(
            f"SELECT corpus_id FROM {schema}.corpora WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchone()
        if not corpus:
            raise HTTPException(status_code=404, detail="corpus not found")

        existing = conn.execute(
            f"""
            SELECT * FROM {schema}.documents
            WHERE corpus_id = %s AND source_uri = %s
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (corpus_id, source_uri),
        ).fetchone()

        if (
            existing
            and existing["source_version"] == source_version
            and existing["content_hash"] == content_hash
            and existing["status"] == "indexed"
        ):
            _refresh_indexed_metadata(conn, schema, existing, metadata or {})
            job = conn.execute(
                f"""
                SELECT job_id, state FROM {schema}.jobs
                WHERE document_id = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (existing["document_id"],),
            ).fetchone()
            return {
                "jobId": job["job_id"] if job else None,
                "documentId": existing["document_id"],
                "state": "succeeded",
                "idempotent": True,
            }

        document_id = existing["document_id"] if existing else new_id()
        blob_ref = object_store.put_bytes(tenant_id, document_id, data, suffix)
        stored_metadata = dict(metadata or {})
        if artifact_class:
            stored_metadata["artifactClass"] = artifact_class
        if existing:
            if existing.get("blob_ref") and existing["blob_ref"] != blob_ref:
                object_store.delete(existing["blob_ref"])
            conn.execute(
                f"""
                UPDATE {schema}.documents
                SET source_version = %s, content_hash = %s, blob_ref = %s, content_type = %s,
                    metadata = %s, filename = %s, artifact_class = %s, extract_text = NULL,
                    status = 'accepted', updated_at = now()
                WHERE document_id = %s
                """,
                (
                    source_version,
                    content_hash,
                    blob_ref,
                    content_type,
                    Json(stored_metadata),
                    filename,
                    artifact_class,
                    document_id,
                ),
            )
        else:
            conn.execute(
                f"""
                INSERT INTO {schema}.documents (
                    document_id, corpus_id, source_uri, source_version, content_hash,
                    blob_ref, content_type, metadata, filename, artifact_class, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'accepted')
                """,
                (
                    document_id,
                    corpus_id,
                    source_uri,
                    source_version,
                    content_hash,
                    blob_ref,
                    content_type,
                    Json(stored_metadata),
                    filename,
                    artifact_class,
                ),
            )
        job_id = new_id()
        conn.execute(
            f"""
            INSERT INTO {schema}.jobs (job_id, corpus_id, document_id, state)
            VALUES (%s, %s, %s, 'queued')
            """,
            (job_id, corpus_id, document_id),
        )

    return {"jobId": job_id, "documentId": document_id, "state": "queued", "idempotent": False}


def _metadata_covers(stored: dict[str, Any] | None, incoming: dict[str, Any]) -> bool:
    current = dict(stored or {})
    return all(current.get(key) == value for key, value in incoming.items())


def _refresh_indexed_metadata(conn, schema: str, document: dict[str, Any], incoming: dict[str, Any]) -> None:
    stored = dict(document.get("metadata") or {})
    if not incoming or _metadata_covers(stored, incoming):
        return
    merged = {**stored, **incoming}
    document_id = document["document_id"]
    corpus_id = document["corpus_id"]
    conn.execute(
        f"""
        UPDATE {schema}.documents
        SET metadata = %s, updated_at = now()
        WHERE document_id = %s
        """,
        (Json(merged), document_id),
    )
    conn.execute(
        f"""
        UPDATE {schema}.chunks
        SET metadata = %s
        WHERE document_id = %s
        """,
        (Json({**merged, "corpusId": corpus_id}), document_id),
    )
    conn.execute(
        f"""
        UPDATE {schema}.extracts
        SET metadata = %s
        WHERE document_id = %s
        """,
        (Json({**merged, "corpusId": corpus_id}), document_id),
    )


def content_hash_for_payload(data: bytes, structured: Any | None = None) -> str:
    if structured is not None:
        return sha256_json(structured)
    try:
        return sha256_text(data.decode("utf-8"))
    except UnicodeDecodeError:
        return sha256_bytes(data)
