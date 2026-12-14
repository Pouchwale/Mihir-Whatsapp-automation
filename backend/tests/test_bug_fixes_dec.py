"""The seven bugs found outside the customer chat (Dec 2026 review)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from app.db import session_scope
from app.jobs import scheduler
from app.main import app
from app.models import OrderCache, SyncRun, utcnow
from app.security import require_owner
from app.services import alerts, auto_updates, recovery, wa_send
from app.services.wati import wati
from tests.flow import SHREE
from tests.test_auto_updates import auto, finish, refresh_with, templates_to, updates  # noqa: F401 - fixture


# 1. only the owner may restore: a backup holds the user accounts
def test_restoring_a_backup_is_owner_only():
    paths = {"/admin/api/system/backups/restore", "/admin/api/system/backups/restore-upload"}
    found = set()
    for r in app.routes:
        if getattr(r, "path", "") in paths:
            calls = {d.call for d in r.dependant.dependencies}
            assert require_owner in calls, r.path
            found.add(r.path)
    assert found == paths


# 2. the customer import time is India time, not the server's (UTC on Render)
def test_customer_import_runs_on_india_time():
    t = scheduler._customer_trigger("10 6 * * *")
    nxt = t.get_next_fire_time(None, datetime(2026, 12, 14, 0, 0, tzinfo=timezone.utc))
    assert nxt.astimezone(timezone.utc).replace(tzinfo=None) == datetime(2026, 12, 14, 0, 40)  # 06:10 IST


def test_last_due_is_the_latest_fire_time_before_now():
    t = scheduler._customer_trigger("10 6 * * *")
    assert scheduler.last_due(t, datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)) == datetime(2026, 12, 14, 0, 40)
    assert scheduler.last_due(t, datetime(2026, 12, 14, 0, 30, tzinfo=timezone.utc)) == datetime(2026, 12, 13, 0, 40)


# 3. jobs that fell due while the server slept run at startup
@pytest.mark.asyncio
async def test_startup_catches_up_missed_imports(monkeypatch):
    ran: list[str] = []

    async def fake(kind):
        async def go(trigger="schedule"):
            ran.append(kind)
        return go

    monkeypatch.setattr(recovery, "run_orders", await fake("orders"))
    monkeypatch.setattr(recovery, "run_customers", await fake("customers"))
    from app.jobs import retention

    async def no_cleanup():
        ran.append("clean-up")
    monkeypatch.setattr(retention, "run", no_cleanup)
    async with session_scope() as db:
        await db.execute(delete(SyncRun).where(SyncRun.kind.in_(("orders", "customers"))))
        db.add(SyncRun(kind="customers", started_at=utcnow() - timedelta(days=5), ok=True))
        db.add(SyncRun(kind="orders", started_at=utcnow() - timedelta(hours=3), ok=True))
    await scheduler.catch_up()
    assert ran[:2] == ["orders", "customers"] and ran[-1] == "clean-up"

    ran.clear()
    async with session_scope() as db:
        db.add(SyncRun(kind="customers", started_at=utcnow(), ok=True))
        db.add(SyncRun(kind="orders", started_at=utcnow(), ok=True))
    await scheduler.catch_up()
    assert ran == ["clean-up"]  # both fresh: nothing to catch up


# 4. after the retries are used up, a failing refresh does not email every 5 minutes
@pytest.mark.asyncio
async def test_a_failing_import_does_not_email_at_every_refresh(monkeypatch):
    sent: list[str] = []

    async def fake_notify(title, *a, **k):
        sent.append(title)

    monkeypatch.setattr(alerts, "notify", fake_notify)
    monkeypatch.setattr(recovery, "_schedule_retry", lambda kind, wait: None)
    alerts.reset_throttle()
    recovery._state["orders"] = recovery._fresh()
    bad = SimpleNamespace(ok=False, error="source down", accepted=0)
    for _ in range(len(recovery.delays()) + 1):  # the first failure + every retry
        await recovery.after("orders", bad, trigger="retry")
    assert [t.split(":")[0] for t in sent] == ["FAILED", "STILL FAILING"]
    for _ in range(10):  # ten more scheduled refreshes, still failing
        await recovery.after("orders", bad, trigger="schedule")
    assert len(sent) == 3  # one reminder (then at most every 6 hours), not ten emails
    await recovery.after("orders", SimpleNamespace(ok=True, error=None, accepted=5), trigger="schedule")
    assert sent[-1].startswith("RECOVERED")
    recovery._state["orders"] = recovery._fresh()
    alerts.reset_throttle()


# 5. a send that crosses an order refresh still finds its lines
@pytest.mark.asyncio
async def test_a_send_finds_the_line_again_after_a_refresh():
    async with session_scope() as db:
        row = OrderCache(so_no="77001", po_no="PO-1", fg_item_code="FG-77", customer_name="X", real_status="A")
        db.add(row)
        await db.flush()
        old_id, key = row.id, wa_send.line_key(row)
    async with session_scope() as db:  # the refresh: deleted and written again, new id
        await db.execute(delete(OrderCache).where(OrderCache.id == old_id))
        db.add(OrderCache(so_no="77001", po_no="PO-1", fg_item_code="FG-77", customer_name="X", real_status="B"))
    async with session_scope() as db:
        new_id = await wa_send.current_line(db, old_id, key)
        line = await db.get(OrderCache, new_id)
        assert line is not None and line.real_status == "B"
        assert await wa_send.current_line(db, 10_000_000, ("NOPE", "", "")) == -1
        await db.execute(delete(OrderCache).where(OrderCache.so_no == "77001"))


# 6. two people pressing Send together: one message
async def test_pressing_send_twice_at_once_sends_once(auto, monkeypatch):  # noqa: F811
    auto_updates._cfg["mode"] = "manual"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    [u] = await updates()
    await asyncio.gather(auto_updates.send([u.id], by="a"), auto_updates.send([u.id], by="b"))
    await finish()
    assert len(templates_to(SHREE)) == 1
    assert await auto_updates.discard([u.id], by="c") == 0  # already sent: nothing to discard


# 7. switching away from "once a day": the queue waits for a person and the daily send does nothing
async def test_switching_from_daily_to_manual_holds_the_queue(auto, monkeypatch):  # noqa: F811
    auto_updates._cfg["mode"] = "daily"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    [u] = await updates()
    assert u.status == "queued"
    cfg, errors = await auto_updates.save({**auto_updates.config(), "mode": "manual"}, "t")
    assert not errors
    assert await auto_updates.send_daily() is None
    async with session_scope() as db:
        assert (await db.scalar(select(type(u).status).where(type(u).id == u.id))) == "held"
    assert templates_to(SHREE) == []
