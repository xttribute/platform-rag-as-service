import csv
import io
import json
from typing import Any

from docx import Document as DocxDocument
from openpyxl import load_workbook
from pypdf import PdfReader


TEXT_TYPES = {
    "text/plain",
    "text/markdown",
    "text/html",
    "application/xml",
    "text/xml",
}


def parse_bytes(content_type: str, data: bytes, filename: str | None = None) -> dict[str, Any]:
    kind = (content_type or "").split(";")[0].strip().lower()
    name = (filename or "").lower()

    if kind in TEXT_TYPES or kind.startswith("text/") and kind not in {"text/csv"}:
        return {"text": data.decode("utf-8"), "structured": None}
    if kind in {"application/json", "text/json"} or name.endswith(".json"):
        payload = json.loads(data.decode("utf-8"))
        return {"text": json.dumps(payload, ensure_ascii=False), "structured": payload}
    if kind in {"text/csv", "application/csv"} or name.endswith(".csv"):
        rows = list(csv.DictReader(io.StringIO(data.decode("utf-8"))))
        return {"text": data.decode("utf-8"), "structured": rows}
    if kind == "application/pdf" or name.endswith(".pdf"):
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        if not text:
            raise ValueError("pdf parse produced no text")
        return {"text": text, "structured": None}
    if (
        kind
        in {
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "application/msword",
        }
        or name.endswith(".docx")
    ):
        document = DocxDocument(io.BytesIO(data))
        text = "\n".join(paragraph.text for paragraph in document.paragraphs).strip()
        if not text:
            raise ValueError("docx parse produced no text")
        return {"text": text, "structured": None}
    if (
        kind
        in {
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "application/vnd.ms-excel",
        }
        or name.endswith(".xlsx")
    ):
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        rows: list[dict[str, Any]] = []
        lines: list[str] = []
        for sheet in workbook.worksheets:
            values = list(sheet.iter_rows(values_only=True))
            if not values:
                continue
            headers = [str(cell) if cell is not None else f"col{index}" for index, cell in enumerate(values[0])]
            for raw in values[1:]:
                row = {headers[index]: raw[index] if index < len(raw) else None for index in range(len(headers))}
                rows.append(row)
                lines.append(" ".join(str(value) for value in row.values() if value is not None))
        return {"text": "\n".join(lines), "structured": rows}

    raise ValueError(f"no parser for content type {content_type}")
