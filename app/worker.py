import json
from typing import Any

from psycopg.types.json import Json

from app.chunking import chunk_text
from app.classify import classify_document, is_media
from app.db import connect, tenant_schema
from app.embed import embed_texts
from app.extract import extract_media
from app.hashing import corpus_hash, sha256_json, sha256_text
from app.ids import new_id
from app.object_store import object_store
from app.parse import parse_bytes


def process_job(tenant_id: str, job_id: str) -> None:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        job = conn.execute(
            f"SELECT * FROM {schema}.jobs WHERE job_id = %s",
            (job_id,),
        ).fetchone()
        if not job:
            return
        if job["state"] in {"succeeded", "running"}:
            return
        conn.execute(
            f"UPDATE {schema}.jobs SET state = 'running', updated_at = now() WHERE job_id = %s",
            (job_id,),
        )
        document = conn.execute(
            f"SELECT * FROM {schema}.documents WHERE document_id = %s",
            (job["document_id"],),
        ).fetchone()
        corpus = conn.execute(
            f"SELECT * FROM {schema}.corpora WHERE corpus_id = %s",
            (job["corpus_id"],),
        ).fetchone()
        ontology_row = conn.execute(f"SELECT body FROM {schema}.ontology WHERE id = 1").fetchone()
        ontology = ontology_row["body"] if ontology_row else {}

    try:
        _index_document(tenant_id, schema, corpus, document, ontology)
        _seal_corpus(schema, corpus["corpus_id"])
        with connect() as conn:
            conn.execute(
                f"""
                UPDATE {schema}.documents
                SET status = 'indexed', updated_at = now()
                WHERE document_id = %s
                """,
                (document["document_id"],),
            )
            conn.execute(
                f"""
                UPDATE {schema}.jobs
                SET state = 'succeeded', error = NULL, updated_at = now()
                WHERE job_id = %s
                """,
                (job_id,),
            )
    except Exception as exc:
        with connect() as conn:
            conn.execute(
                f"""
                UPDATE {schema}.jobs
                SET state = 'failed', error = %s, updated_at = now()
                WHERE job_id = %s
                """,
                (str(exc), job_id),
            )
            conn.execute(
                f"""
                UPDATE {schema}.documents
                SET status = 'failed', updated_at = now()
                WHERE document_id = %s
                """,
                (document["document_id"],),
            )
        raise


def drain_queued(tenant_id: str, limit: int = 20) -> int:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        rows = conn.execute(
            f"""
            SELECT job_id FROM {schema}.jobs
            WHERE state = 'queued'
            ORDER BY created_at
            LIMIT %s
            """,
            (limit,),
        ).fetchall()
    for row in rows:
        process_job(tenant_id, row["job_id"])
    return len(rows)


def _lexical_projection(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, dict):
        return " ".join(_lexical_projection(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_lexical_projection(item) for item in value)
    return str(value)


def _index_document(
    tenant_id: str,
    schema: str,
    corpus: dict[str, Any],
    document: dict[str, Any],
    ontology: dict[str, Any],
) -> None:
    data = object_store.get_bytes(document["blob_ref"])
    metadata = dict(document["metadata"] or {})
    content_type = document["content_type"]
    filename = document.get("filename")
    artifact_class = classify_document(
        content_type,
        metadata,
        ontology,
        filename,
        document.get("artifact_class") or metadata.get("artifactClass"),
    )

    extract_meta: dict[str, Any] = {}
    structured = None
    text = ""

    if is_media(content_type, filename):
        extracted = extract_media(
            ontology=ontology,
            content_type=content_type,
            filename=filename,
            source_uri=document["source_uri"],
            blob_ref=document["blob_ref"],
            metadata=metadata,
            data=data,
        )
        text = extracted["text"]
        extract_meta = extracted.get("metadata") or {}
        artifact_class = "unstructured"
    elif artifact_class == "structured" or (content_type or "").startswith("application/json"):
        parsed = parse_bytes(content_type if content_type != "text/plain" else "application/json", data, filename)
        structured = parsed["structured"]
        if structured is None:
            structured = json.loads(data.decode("utf-8"))
        text = parsed["text"]
        artifact_class = "structured"
    elif artifact_class == "instruction":
        text = data.decode("utf-8")
    else:
        parsed = parse_bytes(content_type, data, filename)
        text = parsed["text"]
        structured = parsed["structured"]
        if structured is not None and artifact_class != "instruction":
            artifact_class = "structured"

    merged_metadata = {**metadata, **{k: v for k, v in extract_meta.items() if k not in metadata}}

    with connect() as conn:
        conn.execute(f"DELETE FROM {schema}.chunks WHERE document_id = %s", (document["document_id"],))
        conn.execute(f"DELETE FROM {schema}.extracts WHERE document_id = %s", (document["document_id"],))
        conn.execute(f"DELETE FROM {schema}.instructions WHERE document_id = %s", (document["document_id"],))
        conn.execute(
            f"""
            UPDATE {schema}.documents
            SET artifact_class = %s, extract_text = %s, metadata = %s, updated_at = now()
            WHERE document_id = %s
            """,
            (artifact_class, text, Json(merged_metadata), document["document_id"]),
        )

        if artifact_class == "structured":
            lexical = _lexical_projection(structured if structured is not None else text)
            conn.execute(
                f"""
                INSERT INTO {schema}.extracts (
                    extract_id, corpus_id, document_id, body, lexical_text, content_hash, metadata
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    document["document_id"],
                    corpus["corpus_id"],
                    document["document_id"],
                    Json(structured if structured is not None else {"text": text}),
                    lexical,
                    sha256_json(structured if structured is not None else {"text": text}),
                    Json({**merged_metadata, "corpusId": corpus["corpus_id"]}),
                ),
            )
            return

        if artifact_class == "instruction":
            name = str(metadata.get("name") or metadata.get("objectId") or document["source_uri"])
            conn.execute(
                f"""
                INSERT INTO {schema}.instructions (
                    instruction_id, corpus_id, document_id, name, version, text, content_hash, status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, 'active')
                """,
                (
                    new_id(),
                    corpus["corpus_id"],
                    document["document_id"],
                    name,
                    document["source_version"],
                    text,
                    sha256_text(text),
                ),
            )
            return

    if not text.strip():
        raise ValueError("parse or extract produced no text")

    chunks = chunk_text(text, corpus["chunk_size"], corpus["chunk_overlap"])
    vectors = embed_texts(
        [chunk.text for chunk in chunks],
        corpus["embedding_model_ref"],
        corpus["dimensions"],
    )
    with connect() as conn:
        for chunk, vector in zip(chunks, vectors):
            conn.execute(
                f"""
                INSERT INTO {schema}.chunks (
                    chunk_id, corpus_id, document_id, ordinal, start_offset, end_offset,
                    text, content_hash, embedding_model_ref, embedding, metadata
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    new_id(),
                    corpus["corpus_id"],
                    document["document_id"],
                    chunk.ordinal,
                    chunk.start,
                    chunk.end,
                    chunk.text,
                    chunk.content_hash,
                    corpus["embedding_model_ref"],
                    vector,
                    Json({**merged_metadata, "corpusId": corpus["corpus_id"]}),
                ),
            )


def _seal_corpus(schema: str, corpus_id: str) -> None:
    with connect() as conn:
        documents = conn.execute(
            f"""
            SELECT content_hash FROM {schema}.documents
            WHERE corpus_id = %s AND status = 'indexed'
            """,
            (corpus_id,),
        ).fetchall()
        chunks = conn.execute(
            f"SELECT content_hash FROM {schema}.chunks WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchall()
        extracts = conn.execute(
            f"SELECT content_hash FROM {schema}.extracts WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchall()
        instructions = conn.execute(
            f"SELECT content_hash FROM {schema}.instructions WHERE corpus_id = %s AND status = 'active'",
            (corpus_id,),
        ).fetchall()
        digest = corpus_hash(
            [row["content_hash"] for row in documents],
            [row["content_hash"] for row in chunks],
            [row["content_hash"] for row in extracts],
            [row["content_hash"] for row in instructions],
        )
        conn.execute(
            f"""
            UPDATE {schema}.corpora
            SET corpus_hash = %s, revision = revision + 1, updated_at = now()
            WHERE corpus_id = %s
            """,
            (digest, corpus_id),
        )


def content_hash_for_text(text: str) -> str:
    return sha256_text(text)


def reseal_corpus(tenant_id: str, corpus_id: str) -> None:
    _seal_corpus(tenant_schema(tenant_id), corpus_id)


def reembed_corpus(tenant_id: str, corpus_id: str, model: str, dim: int) -> int:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        corpus = conn.execute(
            f"SELECT corpus_id FROM {schema}.corpora WHERE corpus_id = %s",
            (corpus_id,),
        ).fetchone()
        if not corpus:
            raise KeyError(corpus_id)
        chunks = conn.execute(
            f"""
            SELECT chunk_id, text FROM {schema}.chunks
            WHERE corpus_id = %s
            ORDER BY document_id, ordinal
            """,
            (corpus_id,),
        ).fetchall()
    vectors = embed_texts([row["text"] for row in chunks], model, dim) if chunks else []
    with connect() as conn:
        conn.execute(
            f"""
            UPDATE {schema}.corpora
            SET embedding_model_ref = %s, dimensions = %s, updated_at = now()
            WHERE corpus_id = %s
            """,
            (model, dim, corpus_id),
        )
        for chunk, vector in zip(chunks, vectors):
            conn.execute(
                f"""
                UPDATE {schema}.chunks
                SET embedding = %s, embedding_model_ref = %s
                WHERE chunk_id = %s
                """,
                (vector, model, chunk["chunk_id"]),
            )
    return len(chunks)
