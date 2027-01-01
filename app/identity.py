from __future__ import annotations

import time
from typing import Any

import httpx

from app.config import settings

_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_SECONDS = 30.0


def identity_session(token: str) -> dict[str, Any] | None:
    if not token or not settings.identity_api_url:
        return None
    now = time.time()
    cached = _CACHE.get(token)
    if cached and cached[0] > now:
        return cached[1]
    url = settings.identity_api_url.rstrip("/") + "/api/auth/me"
    try:
        response = httpx.get(url, headers={"Authorization": f"Bearer {token}"}, timeout=5.0)
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    _CACHE[token] = (now + _CACHE_SECONDS, payload)
    return payload


def identity_admin(token: str) -> bool:
    session = identity_session(token)
    roles = session.get("roles") if session else None
    return isinstance(roles, list) and "admin" in roles
