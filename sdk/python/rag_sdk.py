from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import httpx


class RagError(RuntimeError):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


class RagClient:
    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        client: httpx.Client | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self._owns_client = client is None
        self._client = client or httpx.Client(base_url=self.base_url, timeout=timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "RagClient":
        return self

    def __exit__(self, *_) -> None:
        self.close()

    def create_corpus(self, corpus_id: str, name: str | None = None) -> dict[str, Any]:
        return self._json("POST", "/v1/corpora", {"corpusId": corpus_id, "name": name or corpus_id})

    def ingest(
        self,
        corpus_id: str,
        *,
        source_uri: str,
        text: str | None = None,
        structured: Any | None = None,
        source_version: str = "1",
        metadata: dict[str, Any] | None = None,
        content_type: str = "text/plain",
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "sourceUri": source_uri,
            "sourceVersion": source_version,
            "contentType": content_type,
            "metadata": metadata or {},
        }
        if structured is not None:
            body["structured"] = structured
            body["contentType"] = "application/json"
        else:
            body["text"] = text or ""
        return self._json("POST", f"/v1/corpora/{corpus_id}/documents", body)

    def ingest_file(
        self,
        corpus_id: str,
        path: str | Path,
        *,
        source_uri: str | None = None,
        source_version: str = "1",
        metadata: dict[str, Any] | None = None,
        content_type: str | None = None,
    ) -> dict[str, Any]:
        file_path = Path(path)
        data = {
            "sourceUri": source_uri or f"file://{file_path.name}",
            "sourceVersion": source_version,
            "metadata": json.dumps(metadata or {}),
        }
        files = {
            "file": (
                file_path.name,
                file_path.read_bytes(),
                content_type or "application/octet-stream",
            )
        }
        return self._request(
            "POST",
            f"/v1/corpora/{corpus_id}/documents",
            data=data,
            files=files,
        )

    def get_job(self, job_id: str) -> dict[str, Any]:
        return self._json("GET", f"/v1/jobs/{job_id}")

    def wait_job(self, job_id: str, *, timeout_seconds: float = 20.0) -> dict[str, Any]:
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            job = self.get_job(job_id)
            if job["state"] in {"succeeded", "failed"}:
                return job
            time.sleep(0.1)
        raise RagError(408, f"job {job_id} did not finish")

    def retrieve(
        self,
        query: str,
        *,
        corpus_ids: list[str] | None = None,
        binding_id: str | None = None,
        filters: dict[str, Any] | None = None,
        top_k: int | None = None,
        search_type: str | None = None,
        min_score: float | None = None,
    ) -> dict[str, Any]:
        return self._json(
            "POST",
            "/v1/retrieve",
            {
                "query": query,
                "corpusIds": corpus_ids or [],
                "bindingId": binding_id,
                "filters": filters or {},
                "topK": top_k,
                "searchType": search_type,
                "minScore": min_score,
            },
        )

    def query(
        self,
        question: str,
        *,
        corpus_ids: list[str] | None = None,
        binding_id: str | None = None,
        filters: dict[str, Any] | None = None,
        top_k: int | None = None,
        search_type: str | None = None,
        min_score: float | None = None,
        instructions: str | None = None,
    ) -> dict[str, Any]:
        return self._json(
            "POST",
            "/v1/query",
            {
                "query": question,
                "corpusIds": corpus_ids or [],
                "bindingId": binding_id,
                "filters": filters or {},
                "topK": top_k,
                "searchType": search_type,
                "minScore": min_score,
                "instructions": instructions,
            },
        )

    def put_binding(
        self,
        binding_id: str,
        *,
        corpus_ids: list[str],
        name: str | None = None,
        filters: dict[str, Any] | None = None,
        top_k: int = 12,
        min_score: float | None = None,
        search_type: str = "hybrid",
        instructions: str = "",
    ) -> dict[str, Any]:
        return self._json(
            "PUT",
            f"/v1/bindings/{binding_id}",
            {
                "bindingId": binding_id,
                "name": name or binding_id,
                "corpusIds": corpus_ids,
                "filters": filters or {},
                "topK": top_k,
                "minScore": min_score,
                "searchType": search_type,
                "instructions": instructions,
            },
        )

    def delete_document(self, corpus_id: str, document_id: str) -> dict[str, Any]:
        return self._json("DELETE", f"/v1/corpora/{corpus_id}/documents/{document_id}")

    def _json(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._request(method, path, json=body)

    def _request(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.api_key}"}
        response = self._client.request(method, path, headers=headers, **kwargs)
        try:
            payload = response.json()
        except json.JSONDecodeError:
            payload = {"detail": response.text}
        if response.status_code >= 400:
            detail = payload.get("detail") if isinstance(payload, dict) else response.text
            raise RagError(response.status_code, str(detail))
        return payload
