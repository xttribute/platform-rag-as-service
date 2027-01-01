from pathlib import Path
from typing import Any

import httpx

from app.config import settings


def media_family(content_type: str, filename: str | None = None) -> str:
    media = (content_type or "").split(";")[0].strip().lower()
    name = (filename or "").lower()
    if media.startswith("image/") or name.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
        return "image"
    if media.startswith("audio/") or name.endswith((".mp3", ".wav", ".m4a")):
        return "audio"
    if media.startswith("video/") or name.endswith((".mp4", ".mov", ".webm")):
        return "video"
    return "file"


def find_extractor(ontology: dict[str, Any], family: str, metadata: dict[str, Any]) -> dict[str, Any] | None:
    kind = str(metadata.get("kind") or "")
    for extractor in ontology.get("extractors") or []:
        media_type = str(extractor.get("mediaType") or extractor.get("media") or "")
        kinds = extractor.get("kinds") or []
        if media_type and media_type not in {family, f"{family}/*", content_type_or_empty(extractor)}:
            if kind and kind in kinds:
                return extractor
            continue
        if kinds and kind and kind not in kinds:
            continue
        if media_type in {"", family, f"{family}/*"} or kind in kinds:
            return extractor
    return None


def content_type_or_empty(extractor: dict[str, Any]) -> str:
    return str(extractor.get("contentType") or "")


def default_extract(family: str, filename: str | None, content_type: str) -> dict[str, Any]:
    stem = Path(filename or family).stem.replace("-", " ").replace("_", " ").strip() or family
    label = {"image": "Image", "audio": "Audio", "video": "Video"}.get(family, "File")
    text = f"{label} {stem}."
    return {"text": text, "metadata": {"extractor": "rag-default", "family": family, "contentType": content_type}}


def extract_media(
    *,
    ontology: dict[str, Any],
    content_type: str,
    filename: str | None,
    source_uri: str,
    blob_ref: str,
    metadata: dict[str, Any],
    data: bytes,
) -> dict[str, Any]:
    family = media_family(content_type, filename)
    extractor = find_extractor(ontology, family, metadata)
    url = str((extractor or {}).get("url") or "")
    if not url or url.startswith("stub://") or url.startswith("default://"):
        result = default_extract(family, filename, content_type)
        if url.startswith("stub://"):
            result["text"] = url.split("://", 1)[1] or result["text"]
            result["metadata"]["extractor"] = "stub"
        return result

    timeout = float((extractor or {}).get("timeout") or settings.extractor_timeout_seconds)
    headers = {}
    token = (extractor or {}).get("auth") or (extractor or {}).get("token")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {
        "sourceUri": source_uri,
        "blobRef": blob_ref,
        "contentType": content_type,
        "filename": filename,
        "metadata": metadata,
        "url": metadata.get("url") or metadata.get("preview") or metadata.get("sourceUrl"),
    }
    with httpx.Client(timeout=timeout) as client:
        response = client.post(url, json=payload, headers=headers)
        if response.status_code >= 400:
            files = {"file": (filename or "upload.bin", data, content_type)}
            response = client.post(url, data={"sourceUri": source_uri}, files=files, headers=headers)
        response.raise_for_status()
        body = response.json()
    text = str(body.get("text") or "").strip()
    if not text:
        raise ValueError("extractor returned no text")
    return {"text": text, "metadata": body.get("metadata") or {}}
