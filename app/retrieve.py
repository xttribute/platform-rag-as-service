from typing import Any

from app.db import connect, tenant_schema
from app.embed import embed_texts


def retrieve_pack(
    tenant_id: str,
    corpus_ids: list[str],
    query: str,
    filters: dict[str, Any],
    top_k: int,
    search_type: str,
    min_score: float | None,
) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    if not corpus_ids:
        raise ValueError("corpusIds is required")
    search_type = search_type or "hybrid"
    hits: list[dict[str, Any]] = []
    corpus_hashes: dict[str, str | None] = {}

    with connect() as conn:
        for corpus_id in corpus_ids:
            corpus = conn.execute(
                f"SELECT * FROM {schema}.corpora WHERE corpus_id = %s",
                (corpus_id,),
            ).fetchone()
            if not corpus:
                raise KeyError(corpus_id)
            corpus_hashes[corpus_id] = corpus["corpus_hash"]
            if search_type in {"semantic", "hybrid"}:
                hits.extend(
                    _semantic(conn, schema, corpus, query, filters, top_k)
                )
            if search_type in {"lexical", "hybrid"}:
                hits.extend(
                    _lexical(conn, schema, corpus_id, query, filters, top_k)
                )
                hits.extend(_extract_lexical(conn, schema, corpus_id, query, filters, top_k))
            if search_type == "exact":
                hits.extend(_exact(conn, schema, corpus_id, query, filters, top_k))
                hits.extend(_extract_exact(conn, schema, corpus_id, query, filters, top_k))

    fused = _fuse(hits, search_type)
    if min_score is not None:
        fused = [hit for hit in fused if hit["score"] >= min_score]
    fused = fused[:top_k]
    primary = corpus_ids[0]
    return {
        "corpusId": primary,
        "corpusIds": corpus_ids,
        "corpusHash": corpus_hashes.get(primary),
        "corpusHashes": corpus_hashes,
        "query": query,
        "searchType": search_type,
        "chunks": fused,
    }


def _semantic(conn, schema, corpus, query, filters, top_k):
    vector = embed_texts([query], corpus["embedding_model_ref"], corpus["dimensions"])[0]
    rows = conn.execute(
        f"""
        SELECT c.chunk_id, c.document_id, c.corpus_id, c.text, c.metadata,
               d.source_uri, 1 - (c.embedding <=> %s::vector) AS score
        FROM {schema}.chunks c
        JOIN {schema}.documents d ON d.document_id = c.document_id
        WHERE c.corpus_id = %s
          AND c.metadata @> %s::jsonb
        ORDER BY c.embedding <=> %s::vector
        LIMIT %s
        """,
        (vector, corpus["corpus_id"], _json_filter(filters), vector, top_k),
    ).fetchall()
    return [_hit(row, "semantic") for row in rows]


def _lexical(conn, schema, corpus_id, query, filters, top_k):
    rows = conn.execute(
        f"""
        SELECT c.chunk_id, c.document_id, c.corpus_id, c.text, c.metadata,
               d.source_uri, ts_rank_cd(c.tsv, plainto_tsquery('english', %s)) AS score
        FROM {schema}.chunks c
        JOIN {schema}.documents d ON d.document_id = c.document_id
        WHERE c.corpus_id = %s
          AND c.metadata @> %s::jsonb
          AND c.tsv @@ plainto_tsquery('english', %s)
        ORDER BY score DESC
        LIMIT %s
        """,
        (query, corpus_id, _json_filter(filters), query, top_k),
    ).fetchall()
    return [_hit(row, "lexical") for row in rows]


def _exact(conn, schema, corpus_id, query, filters, top_k):
    rows = conn.execute(
        f"""
        SELECT c.chunk_id, c.document_id, c.corpus_id, c.text, c.metadata,
               d.source_uri, 1.0 AS score
        FROM {schema}.chunks c
        JOIN {schema}.documents d ON d.document_id = c.document_id
        WHERE c.corpus_id = %s
          AND c.metadata @> %s::jsonb
          AND c.text ILIKE %s
        LIMIT %s
        """,
        (corpus_id, _json_filter(filters), f"%{query}%", top_k),
    ).fetchall()
    return [_hit(row, "exact") for row in rows]


def _extract_lexical(conn, schema, corpus_id, query, filters, top_k):
    rows = conn.execute(
        f"""
        SELECT e.extract_id, e.document_id, e.corpus_id, e.lexical_text AS text, e.metadata,
               d.source_uri,
               ts_rank_cd(to_tsvector('english', e.lexical_text), plainto_tsquery('english', %s)) AS score
        FROM {schema}.extracts e
        JOIN {schema}.documents d ON d.document_id = e.document_id
        WHERE e.corpus_id = %s
          AND e.metadata @> %s::jsonb
          AND to_tsvector('english', e.lexical_text) @@ plainto_tsquery('english', %s)
        ORDER BY score DESC
        LIMIT %s
        """,
        (query, corpus_id, _json_filter(filters), query, top_k),
    ).fetchall()
    return [_extract_hit(row, "lexical") for row in rows]


def _extract_exact(conn, schema, corpus_id, query, filters, top_k):
    rows = conn.execute(
        f"""
        SELECT e.extract_id, e.document_id, e.corpus_id, e.lexical_text AS text, e.metadata,
               d.source_uri, 1.0 AS score
        FROM {schema}.extracts e
        JOIN {schema}.documents d ON d.document_id = e.document_id
        WHERE e.corpus_id = %s
          AND e.metadata @> %s::jsonb
          AND e.lexical_text ILIKE %s
        LIMIT %s
        """,
        (corpus_id, _json_filter(filters), f"%{query}%", top_k),
    ).fetchall()
    return [_extract_hit(row, "exact") for row in rows]


def _extract_hit(row: dict[str, Any], source: str) -> dict[str, Any]:
    metadata = dict(row["metadata"] or {})
    return {
        "chunkId": row["extract_id"],
        "documentId": row["document_id"],
        "corpusId": row["corpus_id"],
        "score": float(row["score"] or 0),
        "text": row["text"],
        "metadata": metadata,
        "citation": {"sourceUri": row["source_uri"]},
        "match": source,
        "artifactClass": "structured",
    }


def _json_filter(filters: dict[str, Any]) -> str:
    import json

    return json.dumps(filters or {})


def _hit(row: dict[str, Any], source: str) -> dict[str, Any]:
    metadata = dict(row["metadata"] or {})
    return {
        "chunkId": row["chunk_id"],
        "documentId": row["document_id"],
        "corpusId": row["corpus_id"],
        "score": float(row["score"] or 0),
        "text": row["text"],
        "metadata": metadata,
        "citation": {"sourceUri": row["source_uri"]},
        "match": source,
    }


def _fuse(hits: list[dict[str, Any]], search_type: str) -> list[dict[str, Any]]:
    if search_type != "hybrid":
        best: dict[str, dict[str, Any]] = {}
        for hit in hits:
            current = best.get(hit["chunkId"])
            if current is None or hit["score"] > current["score"]:
                best[hit["chunkId"]] = hit
        return sorted(best.values(), key=lambda item: item["score"], reverse=True)

    ranks: dict[str, dict[str, Any]] = {}
    by_source: dict[str, list[dict[str, Any]]] = {"semantic": [], "lexical": []}
    for hit in hits:
        by_source.setdefault(hit["match"], []).append(hit)
    for source, group in by_source.items():
        ordered = sorted(group, key=lambda item: item["score"], reverse=True)
        for rank, hit in enumerate(ordered, start=1):
            entry = ranks.setdefault(hit["chunkId"], {**hit, "score": 0.0, "match": "hybrid"})
            entry["score"] += 1.0 / (60 + rank)
    return sorted(ranks.values(), key=lambda item: item["score"], reverse=True)
