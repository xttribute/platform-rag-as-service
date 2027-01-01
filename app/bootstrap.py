from app.config import settings
from app.db import ensure_tenant, init_control, remember_api_key, upsert_credential
from app.hashing import sha256_text


def bootstrap() -> None:
    init_control()
    raw = settings.rag_bootstrap_tenants.strip()
    if not raw:
        return
    for pair in raw.split(","):
        item = pair.strip()
        if not item:
            continue
        tenant_id, _, key = item.partition(":")
        tenant_id = tenant_id.strip()
        key = key.strip()
        if not tenant_id or not key:
            raise ValueError("RAG_BOOTSTRAP_TENANTS must be tenant:key pairs")
        ensure_tenant(tenant_id)
        upsert_credential(tenant_id, sha256_text(key), key)
        remember_api_key(key)
