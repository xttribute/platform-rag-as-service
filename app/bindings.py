from typing import Any

from fastapi import HTTPException
from psycopg.types.json import Json

from app.db import connect, tenant_schema
from app.ids import validate_corpus_id

ALLOWED_SEARCH_TYPES = {"hybrid", "semantic", "lexical", "exact"}


def _row_to_binding(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "bindingId": row["binding_id"],
        "name": row["name"],
        "corpusIds": list(row["corpus_ids"] or []),
        "filters": dict(row["filters"] or {}),
        "topK": row["top_k"],
        "minScore": row["min_score"],
        "searchType": row["search_type"],
        "instructions": row["instructions"] or "",
    }


def list_bindings(tenant_id: str) -> list[dict[str, Any]]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM {schema}.bindings ORDER BY binding_id"
        ).fetchall()
    return [_row_to_binding(row) for row in rows]


def get_binding(tenant_id: str, binding_id: str) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        row = conn.execute(
            f"SELECT * FROM {schema}.bindings WHERE binding_id = %s",
            (binding_id,),
        ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="binding not found")
    return _row_to_binding(row)


def upsert_binding(tenant_id: str, body: dict[str, Any]) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    try:
        binding_id = validate_corpus_id(body["bindingId"])
        corpus_ids = [validate_corpus_id(corpus_id) for corpus_id in body.get("corpusIds") or []]
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not corpus_ids:
        raise HTTPException(status_code=400, detail="corpusIds is required")
    search_type = body.get("searchType") or "hybrid"
    if search_type not in ALLOWED_SEARCH_TYPES:
        raise HTTPException(status_code=400, detail="unsupported searchType")
    with connect() as conn:
        for corpus_id in corpus_ids:
            corpus = conn.execute(
                f"SELECT corpus_id FROM {schema}.corpora WHERE corpus_id = %s",
                (corpus_id,),
            ).fetchone()
            if not corpus:
                raise HTTPException(status_code=404, detail="corpus not found")
        conn.execute(
            f"""
            INSERT INTO {schema}.bindings (
                binding_id, name, corpus_ids, filters, top_k, min_score, search_type, instructions, updated_at
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, now())
            ON CONFLICT (binding_id) DO UPDATE SET
                name = EXCLUDED.name,
                corpus_ids = EXCLUDED.corpus_ids,
                filters = EXCLUDED.filters,
                top_k = EXCLUDED.top_k,
                min_score = EXCLUDED.min_score,
                search_type = EXCLUDED.search_type,
                instructions = EXCLUDED.instructions,
                updated_at = now()
            """,
            (
                binding_id,
                body.get("name") or binding_id,
                Json(corpus_ids),
                Json(body.get("filters") or {}),
                int(body.get("topK") or 12),
                body.get("minScore"),
                search_type,
                body.get("instructions") or "",
            ),
        )
    return get_binding(tenant_id, binding_id)


def delete_binding(tenant_id: str, binding_id: str) -> dict[str, Any]:
    schema = tenant_schema(tenant_id)
    with connect() as conn:
        deleted = conn.execute(
            f"DELETE FROM {schema}.bindings WHERE binding_id = %s RETURNING binding_id",
            (binding_id,),
        ).fetchone()
    if not deleted:
        raise HTTPException(status_code=404, detail="binding not found")
    return {"bindingId": binding_id, "deleted": True}


def resolve_consume(
    tenant_id: str,
    *,
    corpus_ids: list[str],
    binding_id: str | None,
    filters: dict[str, Any],
    top_k: int | None,
    min_score: float | None,
    search_type: str | None,
    instructions: str | None = None,
) -> dict[str, Any]:
    binding = get_binding(tenant_id, binding_id) if binding_id else None
    resolved_corpora = corpus_ids or (binding["corpusIds"] if binding else [])
    if not resolved_corpora:
        raise HTTPException(status_code=400, detail="corpusIds or bindingId is required")
    resolved_filters = dict(binding["filters"] if binding else {})
    resolved_filters.update(filters or {})
    resolved_search = search_type or (binding["searchType"] if binding else "hybrid")
    if resolved_search not in ALLOWED_SEARCH_TYPES:
        raise HTTPException(status_code=400, detail="unsupported searchType")
    return {
        "bindingId": binding_id,
        "corpusIds": resolved_corpora,
        "filters": resolved_filters,
        "topK": top_k if top_k is not None else (binding["topK"] if binding else 12),
        "minScore": min_score if min_score is not None else (binding["minScore"] if binding else None),
        "searchType": resolved_search,
        "instructions": instructions if instructions is not None else (binding["instructions"] if binding else ""),
    }
