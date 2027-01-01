import re
import uuid

TENANT_RE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
CORPUS_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,62}$")


def new_id() -> str:
    return uuid.uuid4().hex


def validate_tenant_id(tenant_id: str) -> str:
    if not TENANT_RE.match(tenant_id):
        raise ValueError("tenant id must match [a-z][a-z0-9_]{0,62}")
    return tenant_id


def schema_for_tenant(tenant_id: str) -> str:
    return f"tenant_{validate_tenant_id(tenant_id)}"


def validate_corpus_id(corpus_id: str) -> str:
    if not CORPUS_RE.match(corpus_id):
        raise ValueError("corpus id must match [a-zA-Z0-9][a-zA-Z0-9_-]{0,62}")
    return corpus_id
