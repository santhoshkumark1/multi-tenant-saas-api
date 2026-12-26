"""TenantScope: the only way route code touches tenant data.

A scope is built from the authenticated API key and carries its tenant_id.
Every query it issues has `tenant_id = ?` added by construction, table and
column names come from an allow-list, and a row from another tenant is
indistinguishable from a row that doesn't exist. Routes never see the raw
connection, so "forgot the WHERE tenant_id" can't happen in a handler.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import nullcontext
from datetime import datetime, timezone

COLUMNS = {
    "projects": ("id", "name", "description", "created_at"),
    "tasks": ("id", "project_id", "title", "status", "created_at"),
    "api_keys": ("id", "prefix", "name", "role", "created_at", "last_used_at", "revoked_at"),
    "audit_log": ("id", "ts", "key_id", "action", "resource", "outcome", "detail"),
}
WRITABLE = {
    "projects": {"name", "description"},
    "tasks": {"project_id", "title", "status"},
    "api_keys": {"prefix", "secret_hash", "name", "role", "revoked_at"},
}


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class TenantScope:
    def __init__(self, conn: sqlite3.Connection, tenant_id: int, lock: threading.RLock | None = None):
        if not isinstance(tenant_id, int):
            raise TypeError("tenant_id must be an int")
        self._conn, self.tenant_id = conn, tenant_id
        self._lock = lock or nullcontext()

    def _exec(self, sql: str, args: tuple):
        with self._lock:
            return self._conn.execute(sql, args)

    @staticmethod
    def _check(table: str, cols) -> None:
        if table not in COLUMNS:
            raise ValueError(f"unknown table {table}")
        bad = set(cols) - set(COLUMNS[table]) - WRITABLE.get(table, set())
        if bad:
            raise ValueError(f"unknown columns {sorted(bad)} for {table}")

    def list(self, table: str, limit: int = 100, offset: int = 0, **filters) -> list[dict]:
        self._check(table, filters)
        where = "".join(f" AND {k} = ?" for k in filters)
        sql = f"SELECT {', '.join(COLUMNS[table])} FROM {table} WHERE tenant_id = ?{where} ORDER BY id LIMIT ? OFFSET ?"
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, (self.tenant_id, *filters.values(), limit, offset))]

    def get(self, table: str, row_id: int) -> dict:
        self._check(table, ())
        with self._lock:
            r = self._conn.execute(f"SELECT {', '.join(COLUMNS[table])} FROM {table} WHERE tenant_id = ? AND id = ?",
                                   (self.tenant_id, row_id)).fetchone()
        if r is None:
            raise NotFound(f"{table[:-1]} {row_id} not found")
        return dict(r)

    def insert(self, table: str, values: dict) -> dict:
        self._check(table, values)
        cols = ["tenant_id", *values, "created_at"]
        try:
            cur = self._exec(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                                     (self.tenant_id, *values.values(), now()))
        except sqlite3.IntegrityError as exc:
            raise Conflict(str(exc)) from exc
        return self.get(table, cur.lastrowid)

    def update(self, table: str, row_id: int, values: dict) -> dict:
        self._check(table, values)
        if not values:
            return self.get(table, row_id)
        sets = ", ".join(f"{k} = ?" for k in values)
        try:
            cur = self._exec(f"UPDATE {table} SET {sets} WHERE tenant_id = ? AND id = ?",
                                     (*values.values(), self.tenant_id, row_id))
        except sqlite3.IntegrityError as exc:
            raise Conflict(str(exc)) from exc
        if cur.rowcount != 1:
            raise NotFound(f"{table[:-1]} {row_id} not found")
        return self.get(table, row_id)

    def delete(self, table: str, row_id: int) -> None:
        self._check(table, ())
        cur = self._exec(f"DELETE FROM {table} WHERE tenant_id = ? AND id = ?", (self.tenant_id, row_id))
        if cur.rowcount != 1:
            raise NotFound(f"{table[:-1]} {row_id} not found")

    def audit(self, key_id: int | None, action: str, resource: str | None, outcome: str, detail: str = "") -> None:
        self._exec("INSERT INTO audit_log (tenant_id, ts, key_id, action, resource, outcome, detail) VALUES (?,?,?,?,?,?,?)",
                           (self.tenant_id, now(), key_id, action, resource, outcome, detail))
