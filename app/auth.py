from fastapi import Header, HTTPException

from app.config import settings
from app.db import get_tenant, tenant_for_key_hash
from app.hashing import sha256_text
from app.identity import identity_admin


def _bearer_token(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer credential")
    token = authorization.split(" ", 1)[1].strip()
    if not token:
        raise HTTPException(status_code=401, detail="missing bearer credential")
    return token


def require_admin(authorization: str | None = Header(default=None)) -> str:
    token = _bearer_token(authorization)
    if settings.rag_admin_key and token == settings.rag_admin_key:
        return token
    if identity_admin(token):
        return token
    raise HTTPException(status_code=401, detail="invalid admin credential")


def require_tenant(authorization: str | None = Header(default=None)) -> str:
    token = _bearer_token(authorization)
    tenant_id = tenant_for_key_hash(sha256_text(token))
    if tenant_id:
        return tenant_id
    if identity_admin(token):
        console_tenant = (settings.rag_console_tenant_id or "").strip()
        if not console_tenant:
            raise HTTPException(status_code=401, detail="invalid credential")
        try:
            get_tenant(console_tenant)
        except KeyError as exc:
            raise HTTPException(status_code=401, detail="console tenant is not onboarded") from exc
        return console_tenant
    raise HTTPException(status_code=401, detail="invalid credential")
