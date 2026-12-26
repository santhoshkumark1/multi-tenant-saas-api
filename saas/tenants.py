"""Platform-level operations (outside any tenant scope): creating tenants and resolving keys."""
from __future__ import annotations

from dataclasses import dataclass

from . import keys
from .db import Database
from .scope import TenantScope, now


@dataclass(frozen=True)
class Principal:
    tenant_id: int
    key_id: int
    role: str


def create_tenant(db: Database, name: str) -> tuple[int, str]:
    """Create a tenant and its first admin key. Returns (tenant_id, full key shown once)."""
    with db.lock:
        tid = db.conn.execute("INSERT INTO tenants (name, created_at) VALUES (?, ?)", (name, now())).lastrowid
        full, prefix, secret_hash = keys.generate()
        key = TenantScope(db.conn, tid).insert("api_keys", {"prefix": prefix, "secret_hash": secret_hash, "name": "bootstrap admin", "role": "admin"})
        TenantScope(db.conn, tid).audit(None, "tenant.create", f"tenant:{tid}", "ok", f"name={name}; bootstrap key {key['id']}")
    return tid, full


def authenticate(db: Database, presented: str | None) -> tuple[Principal | None, str]:
    """Resolve an API key to a principal. Returns (principal or None, failure reason)."""
    if not presented:
        return None, "missing key"
    parsed = keys.parse(presented)
    if parsed is None:
        return None, "malformed key"
    prefix, secret = parsed
    with db.lock:
        row = db.conn.execute("SELECT id, tenant_id, secret_hash, role, revoked_at FROM api_keys WHERE prefix = ?", (prefix,)).fetchone()
        if row is None:
            return None, "unknown key"
        scope = TenantScope(db.conn, row["tenant_id"])
        if not keys.matches(secret, row["secret_hash"]):
            scope.audit(row["id"], "auth", None, "denied", "bad secret")
            return None, "bad secret"
        if row["revoked_at"]:
            scope.audit(row["id"], "auth", None, "denied", "revoked key")
            return None, "revoked key"
        db.conn.execute("UPDATE api_keys SET last_used_at = ? WHERE id = ?", (now(), row["id"]))
    return Principal(row["tenant_id"], row["id"], row["role"]), ""
