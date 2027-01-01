"""Ingest a file through the Python SDK and ask a question with citations."""

from __future__ import annotations

import argparse
import tempfile
import uuid
from pathlib import Path

from rag_sdk import RagClient


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8900")
    parser.add_argument("--api-key", default="key-tenant-a")
    args = parser.parse_args()

    corpus_id = f"sdk_{uuid.uuid4().hex[:8]}"
    with tempfile.TemporaryDirectory() as tmp:
        sample = Path(tmp) / "walnut-chair.txt"
        sample.write_text("Walnut lounge chair with a curved seat and brass feet.\n", encoding="utf-8")
        with RagClient(args.base_url, args.api_key) as client:
            client.create_corpus(corpus_id, "SDK sample")
            accepted = client.ingest_file(
                corpus_id,
                sample,
                source_uri="file://walnut-chair.txt",
                metadata={"kind": "note"},
                content_type="text/plain",
            )
            job = client.wait_job(accepted["jobId"])
            if job["state"] != "succeeded":
                raise SystemExit(job.get("error") or "ingest failed")
            answer = client.query(
                "What kind of chair is described?",
                corpus_ids=[corpus_id],
                filters={"kind": "note"},
                search_type="hybrid",
            )
            print(answer["answer"])
            for citation in answer["citations"]:
                print(f"- {citation['sourceUri']}: {citation['text']}")


if __name__ == "__main__":
    main()
