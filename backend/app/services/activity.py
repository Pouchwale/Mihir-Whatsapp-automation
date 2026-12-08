"""The activity trail: who did what, when, from where, and what changed.

Every row is written in its own transaction, so an action that fails is still on record. Rows are
never updated or deleted by the app, and each one carries a SHA-256 of its own content chained to the
row before it: change or remove a row directly in the database and `verify()` points at the break.

Secrets never reach the log - any field whose name looks like a password, key, token or code is
replaced by "***" before it is written.
"""
from __future__ import annotations

import asyncio
import contextvars
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import structlog
from sqlalchemy import desc, select

from ..db import session_scope
from ..models import ActivityLog, utcnow

log = structlog.get_logger(__name__)

GENESIS = "0" * 64
_SECRET_WORDS = ("password", "passwd", "secret", "token", "api_key", "apikey", "private_key", "otp", "code_hash",
                 "service_account", "authorization", "x-admin-key", "cookie", "sql_url", "database_url",
                 "refresh", "app_secret")
_SECRET_EXACT = {"code", "key", "pin"}


@dataclass
class Actor:
    id: int | None = None
    name: str = "system"
    role: str | None = None
    ip: str | None = None
    user_agent: str | None = None


# Set by the sign-in check for each dashboard request, so any service can record an action without
# being handed the person explicitly. Background jobs leave it at "system".
current: contextvars.ContextVar[Actor] = contextvars.ContextVar("activity_actor", default=Actor())


def mask(value: Any, depth: int = 0) -> Any:
    """A copy with every secret-looking field replaced by ***."""
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            name = str(k).lower()
            if name in _SECRET_EXACT or name.endswith("_key") or any(w in name for w in _SECRET_WORDS):
                out[k] = "***" if v not in (None, "") else v
            else:
                out[k] = mask(v, depth + 1)
        return out
    if isinstance(value, list):
        return [mask(v, depth + 1) for v in value[:200]]
    if isinstance(value, str) and len(value) > 4000:
        return value[:4000] + "…"
    return value


def _digest(prev: str, at: datetime, actor_id, actor: str, category: str, action: str, target, ok: bool, detail: str) -> str:
    canon = json.dumps([prev, at.isoformat(), actor_id, actor, category, action, target, ok, detail],
                       ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


# ---------------- the background writer ----------------
# Log lines (activity, email log, WATI status) are written by ONE background task, in order, after the
# request that caused them has finished with the database. Writing them inline from a second session
# while the request still holds its own write transaction makes SQLite wait ("database is locked"), and
# would serialise every request behind the audit trail on any database.
_queue: asyncio.Queue | None = None
_worker: asyncio.Task | None = None
_loop = None


async def _drain_forever() -> None:
    assert _queue is not None
    while True:
        job = await _queue.get()
        try:
            await job()
        except Exception as e:  # noqa: BLE001 - one bad line must not stop the writer
            log.error("log_write_failed", error=str(e))
        finally:
            _queue.task_done()


def submit_write(job) -> None:
    """Run `await job()` on the writer, after everything submitted before it."""
    global _queue, _worker, _loop
    loop = asyncio.get_running_loop()
    if _queue is None or _loop is not loop or _worker is None or _worker.done():
        _queue, _loop = asyncio.Queue(), loop
        _worker = loop.create_task(_drain_forever())
    _queue.put_nowait(job)


async def flush(timeout: float = 30.0) -> None:
    """Wait until every submitted line is written (tests, the activity page, shutdown). Never call it
    while holding an open write transaction on SQLite - the writer would wait for it."""
    if _queue is not None and _loop is asyncio.get_running_loop():
        try:
            await asyncio.wait_for(_queue.join(), timeout)
        except asyncio.TimeoutError:
            log.warning("log_flush_timeout", pending=_queue.qsize())


async def record(category: str, action: str, *, target: str | None = None, ok: bool = True,
                 detail: dict | None = None, actor: Actor | None = None) -> None:
    """Queue one entry; it is written moments later, in order. Never raises: losing an audit line must
    not fail the action itself - but it is logged loudly, because a gap in the trail is worth knowing."""
    who = actor or current.get()
    body = json.dumps(mask(detail or {}), ensure_ascii=False, default=str, sort_keys=True)
    at = utcnow().replace(microsecond=0)  # MySQL DATETIME keeps whole seconds; the hash must survive it

    async def write() -> None:
        try:
            async with session_scope() as db:
                prev = await db.scalar(select(ActivityLog.hash).order_by(desc(ActivityLog.id)).limit(1)) or GENESIS
                row = ActivityLog(at=at, actor_id=who.id, actor=(who.name or "system")[:120], role=who.role,
                                  ip=(who.ip or None) and who.ip[:45], user_agent=(who.user_agent or None) and who.user_agent[:255],
                                  category=category[:20], action=action[:80], target=(target or None) and str(target)[:255],
                                  ok=ok, detail=body, prev_hash=prev)
                row.hash = _digest(prev, at, row.actor_id, row.actor, row.category, row.action, row.target, ok, body)
                db.add(row)
        except Exception as e:  # noqa: BLE001
            log.error("activity_log_write_failed", action=action, error=str(e))

    try:
        submit_write(write)
    except RuntimeError:  # no event loop (a script): write now
        await write()


def to_dict(r: ActivityLog) -> dict:
    try:
        detail = json.loads(r.detail or "{}")
    except ValueError:
        detail = {"raw": r.detail}
    return {"id": r.id, "at": r.at.isoformat() if r.at else None, "actor_id": r.actor_id, "actor": r.actor,
            "role": r.role, "ip": r.ip, "user_agent": r.user_agent, "category": r.category, "action": r.action,
            "target": r.target, "ok": r.ok, "detail": detail, "hash": r.hash}


async def verify(limit: int = 100000) -> dict:
    """Walk the chain from the start. Returns {"ok", "checked", "broken_at"}."""
    async with session_scope() as db:
        rows = (await db.execute(select(ActivityLog).order_by(ActivityLog.id).limit(limit))).scalars().all()
    prev = GENESIS
    for r in rows:
        want = _digest(prev, r.at, r.actor_id, r.actor, r.category, r.action, r.target, r.ok, r.detail)
        if r.prev_hash != prev or r.hash != want:
            return {"ok": False, "checked": len(rows), "broken_at": r.id}
        prev = r.hash
    return {"ok": True, "checked": len(rows), "broken_at": None}
