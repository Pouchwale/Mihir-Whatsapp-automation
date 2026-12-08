"""No reply twice, no reply lost, no customer silenced, no session dropped mid-conversation.

Review items 2-5: a slow WhatsApp made the queue re-run a message whose reply had already gone out;
a failed send let the conversation move on; the spam limit counted messages that arrived later; and a
reply that changed nothing in the session did not restart the idle clock.
"""
from __future__ import annotations

import asyncio
import json
from datetime import timedelta

import pytest
from sqlalchemy import delete

from app.config import get_settings
from app.db import session_scope
from app.jobs import queue_worker
from app.models import InboundQueue, MessageLog, Session, utcnow
from app.services import rate_limit
from app.services.processor import ReplyNotSent
from app.services.wati import WatiError, WatiRejected, wati
from tests.flow import MEHTA, SHREE, age_session, open_menu, tap

pytestmark = pytest.mark.asyncio


async def _item(phone: str = SHREE, attempts: int = 1) -> int:
    async with session_scope() as db:
        item = InboundQueue(message_log_id=None, phone_e164=phone, status="processing", attempts=attempts,
                            payload=json.dumps({"waId": phone, "type": "text", "text": "hi"}))
        db.add(item)
        await db.flush()
        return item.id


async def _row(item_id: int) -> InboundQueue:
    async with session_scope() as db:
        return await db.get(InboundQueue, item_id)


# ---------------- 2. a slow WhatsApp never makes the customer get a reply twice ----------------
async def test_a_timeout_after_a_reply_went_out_is_not_run_again(clean_sessions, monkeypatch):
    monkeypatch.setattr(get_settings(), "queue_item_timeout_sec", 1)

    async def _slow(db, payload, message_log_id=None):
        await wati.send_text(SHREE, "first part of the answer")  # reaches the customer
        await asyncio.sleep(30)  # then WhatsApp hangs on the next one

    monkeypatch.setattr(queue_worker, "process_payload", _slow)
    item_id = await _item(attempts=1)
    await asyncio.wait_for(queue_worker._process(await _row(item_id)), timeout=10)
    row = await _row(item_id)
    assert row.status == "done", row.error  # not queued again: that would send "first part" twice
    assert "already reached the customer" in row.error


async def test_a_timeout_before_anything_went_out_is_tried_again_later(clean_sessions, monkeypatch):
    monkeypatch.setattr(get_settings(), "queue_item_timeout_sec", 1)

    async def _hang(db, payload, message_log_id=None):
        await asyncio.sleep(30)

    monkeypatch.setattr(queue_worker, "process_payload", _hang)
    item_id = await _item(attempts=1)
    await asyncio.wait_for(queue_worker._process(await _row(item_id)), timeout=10)
    row = await _row(item_id)
    assert row.status == "queued" and row.hold_until is not None and row.hold_until > utcnow()


async def test_the_time_limit_leaves_room_for_one_slow_send_with_its_fallback():
    assert get_settings().queue_item_timeout_sec >= 150


# ---------------- 3. a reply that did not go out is retried, not forgotten ----------------
@pytest.mark.parametrize("error,status", [(WatiError("wati 500"), "queued"), (WatiRejected("wati 400"), "failed")])
async def test_an_unsent_reply_is_retried_or_reported(clean_sessions, monkeypatch, error, status):
    async def _down(db, payload, message_log_id=None):
        raise ReplyNotSent(error)

    monkeypatch.setattr(queue_worker, "process_payload", _down)
    item_id = await _item(attempts=1)
    await queue_worker._process(await _row(item_id))
    assert (await _row(item_id)).status == status


async def test_retries_stop_after_the_last_attempt(clean_sessions, monkeypatch):
    async def _down(db, payload, message_log_id=None):
        raise ReplyNotSent(WatiError("wati 500"))

    monkeypatch.setattr(queue_worker, "process_payload", _down)
    item_id = await _item(attempts=queue_worker.MAX_ATTEMPTS)
    await queue_worker._process(await _row(item_id))
    assert (await _row(item_id)).status == "failed"


# ---------------- 4. the spam limit never silences a customer completely ----------------
async def test_later_messages_do_not_block_earlier_ones(clean_sessions, monkeypatch):
    monkeypatch.setattr(get_settings(), "rate_limit_msgs", 20)
    async with session_scope() as db:
        await db.execute(delete(MessageLog).where(MessageLog.phone_e164 == MEHTA))
        now = utcnow()
        rows = [MessageLog(phone_e164=MEHTA, direction="in", msg_type="text", text=f"m{i}", created_at=now + timedelta(milliseconds=i))
                for i in range(25)]
        db.add_all(rows)
        await db.flush()
        got = [await rate_limit.check(db, MEHTA, upto=r) for r in rows]
    # a burst of 25 (or a backlog after the server woke): the first 20 are answered, the 21st gets
    # the "please slow down" note, the rest are quiet. Before, all 25 were blocked with no note.
    assert all(allowed for allowed, _ in got[:20])
    assert got[20] == (False, True)
    assert all(g == (False, False) for g in got[21:])


# ---------------- 5. a customer still talking is never sent back to the greeting ----------------
async def test_every_message_restarts_the_idle_clock(clean_sessions):
    await open_menu(MEHTA)
    timeout = get_settings().session_timeout_min
    await age_session(MEHTA, timeout - 1)  # one minute before the session would expire
    r = await tap(MEHTA, "Contact us")  # changes nothing else in the session
    assert r.outcome == "contact"
    async with session_scope() as db:
        s = await db.get(Session, MEHTA)
        assert (utcnow() - s.updated_at).total_seconds() < 60
    await age_session(MEHTA, 2)  # two more minutes: still well inside the window
    r = await tap(MEHTA, "Order status")
    assert r.outcome != "ask_language" and r.outcome != "greeting"
