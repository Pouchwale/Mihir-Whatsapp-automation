"""Timing lines: one per WATI call, one per customer message (received -> handled -> sent)."""
import asyncio
import json
import time

import pytest
import respx
from httpx import Response

from app.config import get_settings
from app.db import session_scope
from app.jobs import queue_worker
from app.models import InboundQueue
from app.services import wati as wati_mod
from app.services.wati import WatiClient
from tests.flow import SHREE

BASE = "https://live-mt-server.wati.io/tenant123"


class _Lines:
    """Stands in for a module's logger: keeps every line (whatever logging other tests set up)."""

    def __init__(self):
        self.lines = []

    def _keep(self, event, **kw):
        self.lines.append({"event": event, **kw})

    info = warning = error = _keep


@pytest.fixture
def logs(monkeypatch):
    rec = _Lines()
    monkeypatch.setattr(wati_mod, "log", rec)
    monkeypatch.setattr(queue_worker, "log", rec)
    return rec.lines


@pytest.fixture
def live_wati(monkeypatch):
    monkeypatch.setenv("WATI_BASE_URL", BASE)
    monkeypatch.setenv("WATI_TOKEN", "tok123")
    monkeypatch.setenv("WATI_DRY_RUN", "false")
    get_settings.cache_clear()
    yield WatiClient()
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_each_wati_call_logs_its_time_with_the_phone_masked(live_wati, logs):
    calls = wati_mod.start_call_timing()
    with respx.mock() as mock:
        mock.post(f"{BASE}/api/v1/sendSessionMessage/919876543210").mock(return_value=Response(200, json={"ok": True, "result": "success"}))
        await live_wati.send_text("919876543210", "hi")
    line = next(e for e in logs if e["event"] == "wati_call")
    assert line["method"] == "POST" and line["status"] == 200 and isinstance(line["ms"], int)
    assert line["path"] == "/api/v1/sendSessionMessage/<phone>"
    assert "919876543210" not in json.dumps(line)
    assert calls == [line["ms"]]


@pytest.mark.asyncio
async def test_each_message_logs_queue_handling_and_wati_time(clean_sessions, monkeypatch, logs):
    async def _fake(db, payload, message_log_id=None):
        started = time.perf_counter()
        await asyncio.sleep(0.05)  # a WATI call that takes 50 ms
        wati_mod._timed("POST", "/api/v1/sendSessionMessage/919876543210", 200, started)

    monkeypatch.setattr(queue_worker, "process_payload", _fake)
    async with session_scope() as db:
        item = InboundQueue(message_log_id=None, phone_e164=SHREE, payload=json.dumps({"waId": SHREE, "type": "text", "text": "hi"}))
        db.add(item)
        await db.flush()
        item_id = item.id
    async with session_scope() as db:
        item = await db.get(InboundQueue, item_id)

    await queue_worker._process(item)
    line = next(e for e in logs if e["event"] == "message_timing")
    assert line["outcome"] == "done" and line["wati_calls"] == 1 and line["wati_ms"] >= 50
    assert line["handled_ms"] >= line["wati_ms"] and line["our_ms"] == line["handled_ms"] - line["wati_ms"]
    assert line["queued_ms"] is not None and line["total_ms"] >= line["handled_ms"]


@pytest.mark.asyncio
async def test_wati_sends_share_one_kept_open_connection(live_wati):
    """No new TLS handshake per message: every send goes through the same client, kept open 60 s."""
    await wati_mod.close_http()
    first = wati_mod._http()
    assert wati_mod._http() is first
    assert first._transport._pool._keepalive_expiry == wati_mod.KEEP_OPEN_SECONDS
    with respx.mock() as mock:
        route = mock.post(f"{BASE}/api/v1/sendSessionMessage/91").mock(return_value=Response(200, json={"ok": True, "result": "success"}))
        await live_wati.send_text("91", "one")
        await live_wati.send_text("91", "two")
    assert route.call_count == 2 and wati_mod._http() is first
    await wati_mod.close_http()
    assert first.is_closed and wati_mod._http() is not first  # closed at shutdown, reopened when needed
