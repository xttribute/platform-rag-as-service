from fastapi import Header, HTTPException

from app.config import settings
from app.db import tenant_for_key_hash
from app.hashing import sha256_text


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer credential")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer credential")
    return token


def require_admin(authorization: str | None = Header(default=None)) -> str:
    token = _bearer_token(authorization)
    if not settings.rag_admin_key or token != settings.rag_admin_key:
        raise HTTPException(status_code=401, detail="invalid admin credential")
    return token


def require_tenant(authorization: str | None = Header(default=None)) -> str:
    token = _bearer_token(authorization)
    tenant_id = tenant_for_key_hash(sha256_text(token))
    if not tenant_id:
        raise HTTPException(status_code=401, detail="invalid credential")
    return tenant_id
