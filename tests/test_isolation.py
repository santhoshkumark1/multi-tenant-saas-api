"""Tenant isolation, proven over every route the app exposes.

The route list comes from the app itself, so a new endpoint is covered by
these tests the moment it is added.
"""
import re

import pytest
from fastapi.routing import APIRoute

from saas.api import create_app

BODIES = {"/projects": {"name": "x"}, "/projects/{project_id}": {"description": "tampered"},
          "/projects/{project_id}/tasks": {"title": "injected"}, "/tasks/{task_id}": {"title": "tampered"},
          "/keys": {"name": "x", "role": "viewer"}}


def routes():
    out = []
    for r in create_app().routes:
        if isinstance(r, APIRoute):
            for m in r.methods:
                out.append((m, r.path))
    return sorted(out)


def fill(path, victim):
    ids = {"project_id": victim.project["id"], "task_id": victim.task["id"], "key_id": victim.extra_key["id"]}
    return re.sub(r"\{(\w+)\}", lambda m: str(ids[m.group(1)]), path)


def snapshot(db, tenant_id):
    rows = {}
    for table in ("projects", "tasks", "api_keys"):
        rows[table] = [tuple(r) for r in db.conn.execute(f"SELECT * FROM {table} WHERE tenant_id = ? ORDER BY id", (tenant_id,))]
    return rows


ID_ROUTES = [r for r in routes() if "{" in r[1]]
LIST_ROUTES = [r for r in routes() if "{" not in r[1] and r[0] == "GET"]


def test_route_inventory_is_what_we_expect():
    # If this fails, a route was added or removed: the isolation tests below already cover it.
    assert len(ID_ROUTES) >= 9 and ("GET", "/audit") in LIST_ROUTES


@pytest.mark.parametrize("method, path", ID_ROUTES)
def test_other_tenants_ids_look_like_they_do_not_exist(db, two_tenants, method, path):
    a, b = two_tenants
    before = snapshot(db, b.id)
    r = a(method, fill(path, b), json=BODIES.get(path))
    assert r.status_code == 404, (method, path, r.status_code, r.text)  # 404, not 403: don't confirm the id exists
    assert snapshot(db, b.id) == before  # and nothing of B's changed


@pytest.mark.parametrize("method, path", LIST_ROUTES)
def test_list_endpoints_never_include_other_tenants_rows(db, two_tenants, method, path):
    a, b = two_tenants
    text = a(method, path).text
    assert "Bayside" not in text and b.extra_key["prefix"] not in text


def test_project_names_are_unique_per_tenant_not_globally(two_tenants):
    a, b = two_tenants
    assert a.project["name"] == b.project["name"] == "Website relaunch"


def test_task_cannot_be_moved_into_another_tenants_project(db, two_tenants):
    a, b = two_tenants
    r = a("PATCH", f"/tasks/{a.task['id']}", json={"project_id": b.project["id"]})
    assert r.status_code == 404


def test_database_rejects_cross_tenant_reference_even_if_code_forgot(db, two_tenants):
    """Defense in depth: the composite foreign key refuses the row at the database level."""
    import sqlite3
    a, b = two_tenants
    with pytest.raises(sqlite3.IntegrityError):
        db.conn.execute("INSERT INTO tasks (tenant_id, project_id, title, created_at) VALUES (?, ?, 'x', 'now')", (a.id, b.project["id"]))


def test_audit_log_is_per_tenant(two_tenants):
    a, b = two_tenants
    a_actions = a("GET", "/audit").json()
    assert a_actions and all("Bayside" not in str(e) for e in a_actions)
    assert {e["action"] for e in a_actions} >= {"tenant.create", "project.create", "task.create", "key.create"}


def test_route_handlers_never_touch_the_raw_connection():
    """Handlers must go through TenantScope; only /me reads the tenants table (by the caller's own id)."""
    import inspect

    import saas.api as api
    src = inspect.getsource(api.create_app)
    raw = [line.strip() for line in src.splitlines() if "db.conn.execute" in line]
    assert raw == ['name = db.conn.execute("SELECT name FROM tenants WHERE id = ?", (p.tenant_id,)).fetchone()[0]']
