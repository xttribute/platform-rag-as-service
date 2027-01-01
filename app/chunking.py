from dataclasses import dataclass

from app.hashing import sha256_text


@dataclass(frozen=True)
class Chunk:
    ordinal: int
    start: int
    end: int
    text: str
    content_hash: str


def chunk_text(text: str, size: int = 800, overlap: int = 100) -> list[Chunk]:
    cleaned = text.strip()
    if not cleaned:
        return []
    if size <= 0:
        raise ValueError("chunk size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("chunk overlap must be >= 0 and < size")

    chunks: list[Chunk] = []
    start = 0
    ordinal = 0
    length = len(cleaned)
    while start < length:
        end = min(start + size, length)
        piece = cleaned[start:end]
        chunks.append(
            Chunk(
                ordinal=ordinal,
                start=start,
                end=end,
                text=piece,
                content_hash=sha256_text(piece),
            )
        )
        if end >= length:
            break
        start = end - overlap
        ordinal += 1
    return chunks
