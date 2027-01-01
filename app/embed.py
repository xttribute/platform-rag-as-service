import hashlib
import math
from typing import Iterable

from app.config import settings


def embed_texts(texts: Iterable[str], model: str, dim: int) -> list[list[float]]:
    items = list(texts)
    if not items:
        return []
    if model.startswith("text-embedding-"):
        if not settings.openai_api_key:
            raise RuntimeError("OPENAI_API_KEY is required for OpenAI embeddings")
        return _openai_embed(items, model, dim)
    if model == "local-hash-v1":
        return [_local_embed(text, dim) for text in items]
    raise ValueError(f"unsupported embedding model: {model}")


def _local_embed(text: str, dim: int) -> list[float]:
    values = [0.0] * dim
    tokens = text.lower().split() or [text.lower()]
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        for i in range(dim):
            values[i] += (digest[i % len(digest)] - 128) / 128.0
    return _normalize(values)


def _openai_embed(texts: list[str], model: str, dim: int) -> list[list[float]]:
    from openai import OpenAI

    client = OpenAI(api_key=settings.openai_api_key)
    response = client.embeddings.create(model=model, input=texts, dimensions=dim)
    ordered = sorted(response.data, key=lambda row: row.index)
    return [_normalize(list(row.embedding)) for row in ordered]


def _normalize(values: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in values)) or 1.0
    return [v / norm for v in values]
