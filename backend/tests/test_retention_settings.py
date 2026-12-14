"""Keep-days from the settings, refresh history cleaned, and no nightly 'BACKUP FAILED' without Drive."""
from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.db import session_scope
from app.jobs import retention
from app.models import MessageLog, OrderUpdate, SyncRun, utcnow
from app.services import alerts, db_backup


@pytest.mark.asyncio
async def test_old_refresh_history_goes_but_the_newest_of_each_kind_stays():
    old = utcnow() - timedelta(days=400)
    ka, kb = "ra" + uuid.uuid4().hex[:8], "rb" + uuid.uuid4().hex[:8]
    async with session_scope() as db:
        db.add(SyncRun(kind=ka, started_at=old, ok=True))
        db.add(SyncRun(kind=ka, started_at=old + timedelta(minutes=5), ok=True))
        db.add(SyncRun(kind=kb, started_at=old, ok=True))  # the only one of its kind: kept
        db.add(SyncRun(kind=ka, started_at=utcnow(), ok=True))
    await retention.run()
    async with session_scope() as db:
        a = (await db.execute(select(SyncRun.started_at).where(SyncRun.kind == ka))).scalars().all()
        b = await db.scalar(select(func.count()).select_from(SyncRun).where(SyncRun.kind == kb))
    assert len(a) == 1 and a[0] > utcnow() - timedelta(days=1)
    assert b == 1


@pytest.mark.asyncio
async def test_settled_order_updates_go_but_waiting_ones_never_do():
    old = utcnow() - timedelta(days=400)
    so = "RT" + uuid.uuid4().hex[:8]
    async with session_scope() as db:
        for st in ("sent", "held", "queued", "failed"):
            db.add(OrderUpdate(so_no=so, signature=f"{so}-{st}", status=st, created_at=old))
    await retention.run()
    async with session_scope() as db:
        left = (await db.execute(select(OrderUpdate.status).where(OrderUpdate.so_no == so))).scalars().all()
    assert sorted(left) == ["held", "queued"]


@pytest.mark.asyncio
async def test_keep_days_come_from_settings_and_zero_keeps_forever(monkeypatch):
    s = get_settings()
    old = utcnow() - timedelta(days=50)
    async with session_scope() as db:
        db.add(MessageLog(direction="in", msg_type="text", phone_e164="910000000077", text="x", created_at=old))
    monkeypatch.setattr(s, "keep_chat_days", 0)
    gone = await retention.run()
    assert "messages" not in gone
    monkeypatch.setattr(s, "keep_chat_days", 40)
    await retention.run()
    async with session_scope() as db:
        n = await db.scalar(select(func.count()).select_from(MessageLog).where(MessageLog.phone_e164 == "910000000077"))
    assert n == 0


@pytest.mark.asyncio
async def test_no_drive_means_no_nightly_backup_alarm(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "gdrive_service_account", "")
    monkeypatch.setattr(s, "gdrive_folder_id", "")
    sent: list[str] = []

    async def fake_notify(subject, *a, **k):
        sent.append(subject)

    monkeypatch.setattr(alerts, "notify", fake_notify)
    row = await db_backup.run()  # the nightly schedule
    assert not row.ok and sent == []
    row = await db_backup.run(trigger="manual (dashboard)")  # pressing the button still says what is missing
    assert not row.ok and sent == ["BACKUP FAILED"]
