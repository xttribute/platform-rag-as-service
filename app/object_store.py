from pathlib import Path

from app.config import settings


class LocalObjectStore:
    def __init__(self, root: str | None = None) -> None:
        self.root = Path(root or settings.object_store_dir)
        self.root.mkdir(parents=True, exist_ok=True)

    def put_bytes(self, tenant_id: str, document_id: str, data: bytes, suffix: str = "") -> str:
        safe_suffix = suffix if suffix.startswith(".") or suffix == "" else f".{suffix}"
        path = self.root / tenant_id / f"{document_id}{safe_suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return str(path)

    def put_text(self, tenant_id: str, document_id: str, text: str) -> str:
        return self.put_bytes(tenant_id, document_id, text.encode("utf-8"), ".txt")

    def get_bytes(self, blob_ref: str) -> bytes:
        return Path(blob_ref).read_bytes()

    def get_text(self, blob_ref: str) -> str:
        return self.get_bytes(blob_ref).decode("utf-8")

    def delete(self, blob_ref: str | None) -> None:
        if not blob_ref:
            return
        path = Path(blob_ref)
        if path.exists() and path.is_file():
            path.unlink()


class GcsObjectStore:
    def __init__(self, bucket_name: str | None = None) -> None:
        from google.cloud import storage

        name = bucket_name or settings.gcs_bucket
        if not name:
            raise RuntimeError("GCS_BUCKET is required when OBJECT_STORE=gcs")
        self.bucket_name = name
        self.client = storage.Client()
        self.bucket = self.client.bucket(name)

    def _object_name(self, blob_ref: str) -> str:
        prefix = f"gs://{self.bucket_name}/"
        if blob_ref.startswith(prefix):
            return blob_ref[len(prefix) :]
        if blob_ref.startswith("gs://"):
            raise ValueError(f"blob ref bucket mismatch: {blob_ref}")
        return blob_ref

    def put_bytes(self, tenant_id: str, document_id: str, data: bytes, suffix: str = "") -> str:
        safe_suffix = suffix if suffix.startswith(".") or suffix == "" else f".{suffix}"
        object_name = f"{tenant_id}/{document_id}{safe_suffix}"
        blob = self.bucket.blob(object_name)
        blob.upload_from_string(data)
        return f"gs://{self.bucket_name}/{object_name}"

    def put_text(self, tenant_id: str, document_id: str, text: str) -> str:
        return self.put_bytes(tenant_id, document_id, text.encode("utf-8"), ".txt")

    def get_bytes(self, blob_ref: str) -> bytes:
        return self.bucket.blob(self._object_name(blob_ref)).download_as_bytes()

    def get_text(self, blob_ref: str) -> str:
        return self.get_bytes(blob_ref).decode("utf-8")

    def delete(self, blob_ref: str | None) -> None:
        if not blob_ref:
            return
        blob = self.bucket.blob(self._object_name(blob_ref))
        if blob.exists():
            blob.delete()


def build_object_store():
    if settings.object_store.lower() == "gcs":
        return GcsObjectStore()
    return LocalObjectStore()


object_store = build_object_store()
