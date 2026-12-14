"""Several customers are answered at the same time; one customer's messages still go one by one, in order."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from sqlalchemy import delete, select

from app.db import session_scope
from app.jobs import queue_worker
from app.models import InboundQueue

PHONES = [f"9190000003{i:02d}" for i in range(20)]


async def _clear():
    async with session_scope() as db:
        await db.execute(delete(InboundQueue).where(InboundQueue.phone_e164.in_(PHONES)))


@pytest.fixture
async def empty_queue():
    await _clear()
    yield
    await _clear()


@pytest.mark.asyncio
async def test_a_customer_waits_while_their_earlier_message_is_handled(empty_queue):
    a, b = PHONES[0], PHONES[1]
    async with session_scope() as db:
        db.add_all([InboundQueue(phone_e164=a, payload="{}"), InboundQueue(phone_e164=a, payload="{}"),
                    InboundQueue(phone_e164=b, payload="{}")])
    first = await queue_worker._claim()
    second = await queue_worker._claim()
    assert (first.phone_e164, second.phone_e164) == (a, b)  # a's second message is not taken yet
    assert await queue_worker._claim() is None
    async with session_scope() as db:
        row = await db.get(InboundQueue, first.id)
        row.status = "done"
    third = await queue_worker._claim()
    assert third.phone_e164 == a and third.id > first.id  # now it is, and in order


@pytest.mark.asyncio
async def test_many_workers_answer_customers_side_by_side_in_order(empty_queue, monkeypatch):
    """40 messages from 20 customers, each taking 0.5 s of 'WATI'. One worker: 20 s. Eight: about 2.5 s plus the
    database's own time (slow on SQLite on Windows; a few ms per message on Postgres)."""
    handled: list[tuple[str, int]] = []
    running = {"now": 0, "most": 0}

    async def fake(db, payload, message_log_id=None):
        running["now"] += 1
        running["most"] = max(running["most"], running["now"])
        await asyncio.sleep(0.5)
        handled.append((payload["waId"], payload["n"]))
        running["now"] -= 1

    monkeypatch.setattr(queue_worker, "process_payload", fake)
    monkeypatch.setattr(queue_worker, "worker_count", lambda: 8)
    async with session_scope() as db:
        for n in range(2):
            for p in PHONES:
                db.add(InboundQueue(phone_e164=p, payload=json.dumps({"waId": p, "n": n})))
    queue_worker._stop.clear()
    started = time.perf_counter()
    task = asyncio.create_task(queue_worker.run_forever())
    try:
        for _ in range(600):
            await asyncio.sleep(0.05)
            async with session_scope() as db:
                left = (await db.execute(select(InboundQueue.id).where(
                    InboundQueue.phone_e164.in_(PHONES), InboundQueue.status != "done"))).all()
            if not left:
                break
        took = time.perf_counter() - started
    finally:
        queue_worker.stop()
        await asyncio.wait_for(task, timeout=10)
        queue_worker._stop.clear()
        queue_worker.wake.clear()
    assert len(handled) == 40
    assert running["most"] > 1, "only one customer was answered at a time"
    assert took < 10, took  # one worker needs 20 s
    for p in PHONES:  # each customer's two messages: first, then second
        assert [n for ph, n in handled if ph == p] == [0, 1]
