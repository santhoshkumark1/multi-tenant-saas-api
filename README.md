# multi-tenant-saas-api

A FastAPI + SQLite starter for a B2B API. Every tenant's data is isolated in every query, and there are tests that **prove** no tenant can read or change another tenant's data. The example product is **Trellis**, a fictional project tracker. Tenants, people and data in the tests are made up.

- **Tenant isolation.** It's enforced in code by `TenantScope`, and again in the schema by composite foreign keys.
- **RBAC.** Each key has a role (`viewer`, `member` or `admin`), and routes declare the permission they need.
- **Per-tenant API keys.** Keys look like `trl_<prefix>_<secret>`. Only a SHA-256 of the secret is stored, the full key is shown once at creation, and keys can be revoked and track `last_used_at`.
- **Audit log, per tenant.** It records writes, key management, failed authentication and permission denials. Admins can read it with `GET /audit`.

## The design decision that matters most

**Route handlers never see the database connection. They get a `TenantScope` built from the API key.**

`TenantScope` adds `WHERE tenant_id = ?` to every query **by construction**. Table and column names come from an allow-list, so a filter like `tenant_id=2` is rejected. A row belonging to another tenant raises the same `NotFound` as a row that doesn't exist, so the API answers **404, not 403**, and doesn't confirm that someone else's id is real. "Forgot the tenant filter in one handler" isn't a mistake you can make, because handlers can't write SQL. A test checks that handler code contains no raw `db.conn.execute`, apart from one documented read of the caller's own tenant name.

There are two more layers behind it:
- **In the schema.** Tasks reference projects through `(tenant_id, project_id) → projects(tenant_id, id)`, so even buggy code can't attach a task to another tenant's project. There's a test that bypasses the API to show the database refusing it.
- **In the tests.** The isolation suite enumerates **every route the app exposes**. Each route is called as tenant A using tenant B's ids, and must return 404 and leave B's rows byte-for-byte unchanged. A new endpoint is covered the moment it's added.

I checked that the suite actually catches leaks by removing the tenant filter from `TenantScope.get()`. Five isolation tests failed immediately. In one of them, creating a task in B's project, the composite foreign key still stopped the write. That's the second layer doing its job.

## How it works

```mermaid
flowchart LR
    R[request + API key] --> A["authenticate: prefix lookup, constant-time hash compare, revoked?"]
    A -->|401 + audit| X[reject]
    A --> P["Principal(tenant_id, key_id, role)"]
    P --> Q{"role has permission?"}
    Q -->|403 + audit| X
    Q --> S["TenantScope(tenant_id): every query adds tenant_id = ?"]
    S --> H[route handler]
    H --> DB[("SQLite: composite FKs (tenant_id, id)")]
    H --> L[(audit_log, per tenant)]
```

| Role | Permissions |
|---|---|
| viewer | `projects:read`, `tasks:read` |
| member | viewer + `projects:write`, `tasks:write` |
| admin | member + `projects:delete`, `keys:manage`, `audit:read` |

| Method | Path | Permission |
|---|---|---|
| GET | `/me` | any valid key |
| GET, POST | `/projects` | `projects:read` / `projects:write` |
| GET, PATCH, DELETE | `/projects/{id}` | `projects:read` / `projects:write` / `projects:delete` |
| GET, POST | `/projects/{id}/tasks` | `tasks:read` / `tasks:write` |
| GET, PATCH, DELETE | `/tasks/{id}` | `tasks:read` / `tasks:write` |
| GET, POST, DELETE | `/keys`, `/keys/{id}` | `keys:manage` |
| GET | `/audit` | `audit:read` |

## Run it

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
pytest -q                                                   # 41 tests

python -m saas --db trellis.db create-tenant "Copperleaf Studio"     # prints the admin key once
python -m saas --db trellis.db serve --port 8000                     # docs at /docs
curl -H "Authorization: Bearer trl_..." localhost:8000/me
```

## Sample session

Two tenants on a live server; tenant B owns project 1:

```
$ curl -X POST localhost:8766/projects -H "Authorization: Bearer $B_KEY" -d '{"name":"Patient portal"}'
{"id":1,"name":"Patient portal","description":"","created_at":"2026-12-26T13:40:16+00:00"}

$ curl -i localhost:8766/projects/1 -H "Authorization: Bearer $A_KEY"
HTTP/1.1 404 Not Found

$ curl localhost:8766/me -H "Authorization: Bearer $A_KEY"
{"tenant":"Copperleaf Studio","key_id":1,"role":"admin","permissions":["audit:read","keys:manage", ...]}

$ curl -i localhost:8766/projects
HTTP/1.1 401 Unauthorized
```

## What the tests prove

- **Isolation** (`test_isolation.py`). Every id-based route, 9 of them, returns 404 for another tenant's ids and leaves their rows unchanged. List routes (`/projects`, `/keys`, `/audit`, `/me`) never include another tenant's data. A task can't be moved into another tenant's project. The database itself rejects cross-tenant references. Project names are unique per tenant, not globally.
- **Authentication.** Missing, malformed, unknown, wrong-secret and revoked keys all return 401, and a wrong secret for a real key is audited. Secrets are never stored or listed. A key can't revoke itself.
- **RBAC.** Each role gets what the table above says and no more, and denials are audited. `TenantScope` refuses unknown tables, unknown columns and a non-integer tenant id.

## Layout

```
saas/
  db.py        schema with tenant_id everywhere and composite foreign keys
  scope.py     TenantScope: the only data access path for handlers
  tenants.py   platform operations: create tenant + first key, authenticate a key
  keys.py      key format, generation, hashing, constant-time compare
  rbac.py      role -> permissions
  api.py       FastAPI routes
  __main__.py  create-tenant / serve
```

## Production notes

- **Postgres.** Keep `TenantScope`, and add Postgres **row-level security** as a third layer: `SET app.tenant_id` per request and add a policy on every table. Then even a raw query from a handler can't see other tenants. Composite foreign keys work the same way.
- **Platform admin.** Tenant creation is a CLI here on purpose. A real control plane would expose it on a separate, internally authenticated service, never on the tenant-facing API.
- **Keys.** Add expiry and scoped permissions per key, rate limits per key or tenant, and a key-rotation flow that overlaps old and new keys.
- **Audit.** Ship the audit log to append-only storage. The vendor-onboarding project in this portfolio shows hash chaining for tamper evidence.
- **Noisy neighbours.** Per-tenant quotas and pagination limits, which are already capped at 200 per page, matter as soon as one tenant is much larger than the rest.
