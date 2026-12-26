import pytest
from fastapi.testclient import TestClient

from saas.api import create_app
from saas.db import Database
from saas.tenants import create_tenant


class Tenant:
    def __init__(self, client, tid, key):
        self.client, self.id, self.key = client, tid, key

    def __call__(self, method, url, key=None, **kw):
        return self.client.request(method, url, headers={"Authorization": f"Bearer {key or self.key}"}, **kw)

    def new_key(self, role):
        return self("POST", "/keys", json={"name": f"{role} key", "role": role}).json()["key"]


@pytest.fixture
def db():
    return Database()


@pytest.fixture
def client(db):
    return TestClient(create_app(db))


@pytest.fixture
def two_tenants(db, client):
    """Tenant A and tenant B, each with a project, a task and an extra key."""
    out = []
    for name in ("Copperleaf Studio", "Bayside Dental Group"):
        tid, key = create_tenant(db, name)
        t = Tenant(client, tid, key)
        t.project = t("POST", "/projects", json={"name": "Website relaunch", "description": f"{name} private"}).json()
        t.task = t("POST", f"/projects/{t.project['id']}/tasks", json={"title": f"{name} secret task"}).json()
        t.extra_key = t("POST", "/keys", json={"name": "ci", "role": "member"}).json()
        out.append(t)
    return out
