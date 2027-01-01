import hashlib
import json
from typing import Any


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_json(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return sha256_text(payload)


def corpus_hash(
    document_hashes: list[str],
    chunk_hashes: list[str],
    extract_hashes: list[str] | None = None,
    instruction_hashes: list[str] | None = None,
) -> str:
    return sha256_json(
        {
            "documents": sorted(document_hashes),
            "chunks": sorted(chunk_hashes),
            "extracts": sorted(extract_hashes or []),
            "instructions": sorted(instruction_hashes or []),
        }
    )
