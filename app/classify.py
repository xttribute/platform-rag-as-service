from typing import Any


MEDIA_PREFIXES = ("image/", "audio/", "video/")
STRUCTURED_TYPES = {
    "application/json",
    "text/json",
    "text/csv",
    "application/csv",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.ms-excel",
}


def classify_document(
    content_type: str,
    metadata: dict[str, Any],
    ontology: dict[str, Any],
    filename: str | None = None,
    artifact_class: str | None = None,
) -> str:
    if artifact_class in {"unstructured", "structured", "instruction"}:
        return artifact_class

    kind_name = str(metadata.get("kind") or "")
    for kind in ontology.get("kinds") or []:
        if kind.get("kind") == kind_name and kind.get("artifact") in {
            "unstructured",
            "structured",
            "instruction",
        }:
            return kind["artifact"]

    declared = str(metadata.get("artifactClass") or metadata.get("artifact") or "")
    if declared in {"unstructured", "structured", "instruction"}:
        return declared

    media = (content_type or "").split(";")[0].strip().lower()
    name = (filename or "").lower()
    if media.startswith(MEDIA_PREFIXES) or name.endswith(
        (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".mp4", ".mov")
    ):
        return "unstructured"
    if media in STRUCTURED_TYPES or name.endswith((".json", ".csv", ".xlsx")):
        return "structured"
    if media in {"text/x-instruction"} or name.endswith(".prompt"):
        return "instruction"
    return "unstructured"


def is_media(content_type: str, filename: str | None = None) -> bool:
    media = (content_type or "").split(";")[0].strip().lower()
    name = (filename or "").lower()
    return media.startswith(MEDIA_PREFIXES) or name.endswith(
        (".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp3", ".wav", ".m4a", ".mp4", ".mov", ".webm")
    )
