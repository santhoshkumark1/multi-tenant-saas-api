"""HTTP layer. Handlers receive a Ctx (principal + tenant scope), never the raw database."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import keys, rbac
from .db import Database
from .scope import Conflict, NotFound, TenantScope, now
from .tenants import Principal, authenticate


@dataclass
class Ctx:
    principal: Principal
    scope: TenantScope

    def audit(self, action: str, resource: str | None, outcome: str = "ok", detail: str = "") -> None:
        self.scope.audit(self.principal.key_id, action, resource, outcome, detail)


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""


class ProjectPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None


class TaskIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    status: Literal["todo", "doing", "done"] = "todo"


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    status: Literal["todo", "doing", "done"] | None = None
    project_id: int | None = None


class KeyIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    role: Literal["viewer", "member", "admin"]


def create_app(db: Database | None = None) -> FastAPI:
    db = db or Database()
    app = FastAPI(title="Trellis API (fictional multi-tenant starter)")
    app.state.db = db

    @app.exception_handler(NotFound)
    def _not_found(_: Request, exc: NotFound):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(Conflict)
    def _conflict(_: Request, exc: Conflict):
        return JSONResponse({"detail": "conflicts with an existing record"}, status_code=409)

    def principal(request: Request) -> Principal:
        auth = request.headers.get("authorization", "")
        presented = auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key")
        p, reason = authenticate(db, presented)
        if p is None:
            raise HTTPException(401, "invalid or missing API key", headers={"WWW-Authenticate": "Bearer"})
        return p

    def require(permission: str):
        def dep(p: Principal = Depends(principal)) -> Ctx:
            ctx = Ctx(p, TenantScope(db.conn, p.tenant_id, db.lock))
            if not rbac.allowed(p.role, permission):
                ctx.audit(permission, None, "denied", f"role {p.role}")
                raise HTTPException(403, f"role {p.role} lacks {permission}")
            return ctx
        return dep

    @app.get("/me")
    def me(p: Principal = Depends(principal)):
        with db.lock:
            name = db.conn.execute("SELECT name FROM tenants WHERE id = ?", (p.tenant_id,)).fetchone()[0]
        return {"tenant": name, "key_id": p.key_id, "role": p.role, "permissions": sorted(rbac.PERMISSIONS[p.role])}

    # ---- projects ------------------------------------------------------
    @app.get("/projects")
    def list_projects(limit: int = 50, offset: int = 0, ctx: Ctx = Depends(require("projects:read"))):
        return ctx.scope.list("projects", limit=min(limit, 200), offset=offset)

    @app.post("/projects", status_code=201)
    def create_project(body: ProjectIn, ctx: Ctx = Depends(require("projects:write"))):
        row = ctx.scope.insert("projects", body.model_dump())
        ctx.audit("project.create", f"project:{row['id']}")
        return row

    @app.get("/projects/{project_id}")
    def get_project(project_id: int, ctx: Ctx = Depends(require("projects:read"))):
        return ctx.scope.get("projects", project_id)

    @app.patch("/projects/{project_id}")
    def update_project(project_id: int, body: ProjectPatch, ctx: Ctx = Depends(require("projects:write"))):
        row = ctx.scope.update("projects", project_id, body.model_dump(exclude_none=True))
        ctx.audit("project.update", f"project:{project_id}", detail=",".join(body.model_dump(exclude_none=True)))
        return row

    @app.delete("/projects/{project_id}", status_code=204)
    def delete_project(project_id: int, ctx: Ctx = Depends(require("projects:delete"))):
        ctx.scope.delete("projects", project_id)
        ctx.audit("project.delete", f"project:{project_id}")

    # ---- tasks ---------------------------------------------------------
    @app.get("/projects/{project_id}/tasks")
    def list_tasks(project_id: int, ctx: Ctx = Depends(require("tasks:read"))):
        ctx.scope.get("projects", project_id)  # 404 for another tenant's project, not an empty list
        return ctx.scope.list("tasks", project_id=project_id)

    @app.post("/projects/{project_id}/tasks", status_code=201)
    def create_task(project_id: int, body: TaskIn, ctx: Ctx = Depends(require("tasks:write"))):
        ctx.scope.get("projects", project_id)
        row = ctx.scope.insert("tasks", {"project_id": project_id, **body.model_dump()})
        ctx.audit("task.create", f"task:{row['id']}")
        return row

    @app.get("/tasks/{task_id}")
    def get_task(task_id: int, ctx: Ctx = Depends(require("tasks:read"))):
        return ctx.scope.get("tasks", task_id)

    @app.patch("/tasks/{task_id}")
    def update_task(task_id: int, body: TaskPatch, ctx: Ctx = Depends(require("tasks:write"))):
        changes = body.model_dump(exclude_none=True)
        if "project_id" in changes:
            ctx.scope.get("projects", changes["project_id"])  # can't move a task into another tenant's project
        row = ctx.scope.update("tasks", task_id, changes)
        ctx.audit("task.update", f"task:{task_id}", detail=",".join(changes))
        return row

    @app.delete("/tasks/{task_id}", status_code=204)
    def delete_task(task_id: int, ctx: Ctx = Depends(require("tasks:write"))):
        ctx.scope.delete("tasks", task_id)
        ctx.audit("task.delete", f"task:{task_id}")

    # ---- keys and audit (admin) ----------------------------------------
    @app.get("/keys")
    def list_keys(ctx: Ctx = Depends(require("keys:manage"))):
        return ctx.scope.list("api_keys")

    @app.post("/keys", status_code=201)
    def create_key(body: KeyIn, ctx: Ctx = Depends(require("keys:manage"))):
        full, prefix, secret_hash = keys.generate()
        row = ctx.scope.insert("api_keys", {"prefix": prefix, "secret_hash": secret_hash, "name": body.name, "role": body.role})
        ctx.audit("key.create", f"key:{row['id']}", detail=f"role={body.role}")
        return {**row, "key": full, "note": "Store this key now; it cannot be shown again."}

    @app.delete("/keys/{key_id}", status_code=204)
    def revoke_key(key_id: int, ctx: Ctx = Depends(require("keys:manage"))):
        if key_id == ctx.principal.key_id:
            raise HTTPException(409, "refusing to revoke the key making this request")
        ctx.scope.update("api_keys", key_id, {"revoked_at": now()})
        ctx.audit("key.revoke", f"key:{key_id}")

    @app.get("/audit")
    def audit_log(limit: int = 100, ctx: Ctx = Depends(require("audit:read"))):
        rows = ctx.scope.list("audit_log", limit=10_000)
        return rows[-min(limit, 1000):]

    return app
