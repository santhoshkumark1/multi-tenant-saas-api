import pytest

from saas import keys
from saas.scope import TenantScope


def test_keys_are_hashed_and_shown_once(db, two_tenants):
    a, _ = two_tenants
    full = a.extra_key["key"]
    prefix, secret = keys.parse(full)
    stored = db.conn.execute("SELECT secret_hash FROM api_keys WHERE prefix = ?", (prefix,)).fetchone()[0]
    assert secret not in stored and keys.matches(secret, stored)
    listed = a("GET", "/keys").json()
    assert all("key" not in k and "secret_hash" not in k for k in listed)


@pytest.mark.parametrize("header", [None, "Bearer nope", "Bearer trl_abc_def", "Bearer trl__x"])
def test_bad_keys_are_401(client, two_tenants, header):
    headers = {"Authorization": header} if header else {}
    assert client.get("/projects", headers=headers).status_code == 401


def test_wrong_secret_for_real_prefix_is_401_and_audited(client, two_tenants):
    a, _ = two_tenants
    prefix, _secret = keys.parse(a.key)
    assert client.get("/projects", headers={"Authorization": f"Bearer trl_{prefix}_wrong"}).status_code == 401
    assert any(e["outcome"] == "denied" and e["detail"] == "bad secret" for e in a("GET", "/audit").json())


def test_x_api_key_header_also_works(client, two_tenants):
    a, _ = two_tenants
    assert client.get("/me", headers={"X-API-Key": a.key}).json()["tenant"] == "Copperleaf Studio"


def test_revoked_key_stops_working(two_tenants):
    a, _ = two_tenants
    member = a.new_key("member")
    kid = a("GET", "/me", key=member).json()["key_id"]
    assert a("DELETE", f"/keys/{kid}").status_code == 204
    assert a("GET", "/projects", key=member).status_code == 401


def test_cannot_revoke_own_key(two_tenants):
    a, _ = two_tenants
    me = a("GET", "/me").json()["key_id"]
    assert a("DELETE", f"/keys/{me}").status_code == 409


@pytest.mark.parametrize("role, method, path, expected", [
    ("viewer", "GET", "/projects", 200),
    ("viewer", "POST", "/projects", 403),
    ("member", "POST", "/projects", 201),
    ("member", "DELETE", "/projects/{pid}", 403),
    ("member", "GET", "/keys", 403),
    ("member", "GET", "/audit", 403),
    ("admin", "DELETE", "/projects/{pid}", 204),
])
def test_role_permissions(two_tenants, role, method, path, expected):
    a, _ = two_tenants
    key = a.key if role == "admin" else a.new_key(role)
    body = {"name": f"by {role}"} if method == "POST" else None
    r = a(method, path.format(pid=a.project["id"]), key=key, json=body)
    assert r.status_code == expected, r.text


def test_permission_denials_are_audited(two_tenants):
    a, _ = two_tenants
    viewer = a.new_key("viewer")
    a("POST", "/projects", key=viewer, json={"name": "nope"})
    denied = [e for e in a("GET", "/audit").json() if e["outcome"] == "denied"]
    assert denied and denied[-1]["action"] == "projects:write"


def test_scope_rejects_unknown_tables_and_columns(db):
    s = TenantScope(db.conn, 1)
    with pytest.raises(ValueError):
        s.list("tenants")
    with pytest.raises(ValueError):
        s.list("projects", tenant_id=2)  # can't override the tenant filter
    with pytest.raises(TypeError):
        TenantScope(db.conn, "1 OR 1=1")
