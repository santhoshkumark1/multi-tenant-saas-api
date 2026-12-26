"""Roles map to permissions; routes declare the permission they need."""
from __future__ import annotations

PERMISSIONS = {
    "viewer": {"projects:read", "tasks:read"},
    "member": {"projects:read", "tasks:read", "projects:write", "tasks:write"},
    "admin": {"projects:read", "tasks:read", "projects:write", "tasks:write", "projects:delete",
              "keys:manage", "audit:read"},
}


def allowed(role: str, permission: str) -> bool:
    return permission in PERMISSIONS.get(role, set())
