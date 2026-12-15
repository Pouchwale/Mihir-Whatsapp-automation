"""WATI credits page: the balance WATI reports, and proof of the paid messages this site sent."""
from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.config import get_settings
from app.db import session_scope
from app.models import OrderUpdate, PaidSend, WatiCredit, utcnow
from app.services import wati as wati_mod
from app.services import wati_credits as wc

H = {"X-Admin-Key": "test-admin"}


def _client():
    from app.main import app

    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def clean():
    saved = wc.config()
    async with session_scope() as db:
        await db.execute(delete(WatiCredit))
        await db.execute(delete(PaidSend))
    yield
    async with session_scope() as db:
        await db.execute(delete(WatiCredit))
        await db.execute(delete(PaidSend))
    wc._cfg.clear()
    wc._cfg.update(saved)
    wc._good_url = None


@pytest.fixture
def real_wati(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "wati_dry_run", False)
    monkeypatch.setattr(s, "wati_token", "tok")
    monkeypatch.setattr(s, "wati_base_url", "https://live-mt-server.wati.io/123456")
    wc._good_url = None
    yield
    wc._good_url = None


async def test_the_balance_is_read_wherever_it_sits_in_the_answer():
    body = {"credit": 812.5, "welcomeCredit": 0, "remainingFreeConversationsCount": 3, "currency": "INR",
            "autoChargeEnabled": False}
    for data in (body, {"data": body}, {"result": body}):
        got = wc.parse(data)
        assert got == {"credit": 812.5, "welcome_credit": 0.0, "free_left": 3, "currency": "INR", "auto_charge": False}
    assert wc.parse({"ok": True}) is None


async def test_the_bare_server_and_the_tenant_address_are_both_tried(real_wati, monkeypatch):
    asked = []

    def answer(req: httpx.Request) -> httpx.Response:
        asked.append(str(req.url))
        if "/123456/" in str(req.url):
            return httpx.Response(200, json={"credit": 99.0, "currency": "INR"})
        return httpx.Response(404, text="nope")

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(wati_mod, "_http", lambda: client)
    got = await wc.fetch()
    assert got["ok"] and got["credit"] == 99.0
    assert asked == ["https://live-mt-server.wati.io/api/ext/v3/account/credits",
                     "https://live-mt-server.wati.io/123456/api/ext/v3/account/credits"]
    asked.clear()
    await wc.fetch()  # the address that answered goes first from then on
    assert asked == ["https://live-mt-server.wati.io/123456/api/ext/v3/account/credits"]


async def test_a_refusal_says_why_and_keeps_no_reading(real_wati, monkeypatch, clean):
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(403)))
    monkeypatch.setattr(wati_mod, "_http", lambda: client)
    got = await wc.check()
    assert not got["ok"] and "403" in got["error"] and "accountv3:read" in got["error"]
    assert "API keys & agents" in got["error"]  # says where to make the key that can
    async with session_scope() as db:
        assert (await db.execute(select(WatiCredit))).first() is None


async def test_a_low_balance_warns(real_wati, monkeypatch, clean):
    from app.services import alerts

    sent = []

    async def notify(key, title, detail="", **kw):
        sent.append((key, title, detail))
        return True

    monkeypatch.setattr(alerts, "notify_throttled", notify)
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"credit": 40, "currency": "INR"})))
    monkeypatch.setattr(wati_mod, "_http", lambda: client)
    await wc.save({"rates": {}, "low_alert": 100})
    got = await wc.check()
    assert got["ok"] and sent and sent[0][0] == "wati_credits_low" and "40.00" in sent[0][2]
    async with session_scope() as db:
        assert (await db.execute(select(WatiCredit.credit))).scalar_one() == 40


async def test_every_template_sent_is_written_down(real_wati, monkeypatch, clean):
    async def fake_call(self, method, path, **kw):
        return {"result": True}

    monkeypatch.setattr(wati_mod.WatiClient, "_call", fake_call)
    await wati_mod.wati.send_template_message("919800000001", "order_update", {"1": "x"}, "dashboard-7")
    async with session_scope() as db:
        rows = (await db.execute(select(PaidSend))).scalars().all()
    assert [(r.phone, r.template, r.source) for r in rows] == [("919800000001", "order_update", "dashboard-7")]


async def test_the_report_puts_the_sites_spending_next_to_the_balance(clean):
    now = utcnow()
    async with session_scope() as db:
        for mins, credit in ((180, 100.0), (120, 99.0), (60, 98.4), (30, 598.4)):  # spent 1.6, topped up 500
            db.add(WatiCredit(at=now - timedelta(minutes=mins), credit=credit, currency="INR"))
        db.add(PaidSend(at=now - timedelta(minutes=100), phone="919800000001", template="order_update",
                        category="UTILITY", source="dashboard-424242"))
        db.add(PaidSend(at=now - timedelta(minutes=90), phone="919800000001", template="offer", category="MARKETING",
                        source="dashboard-offer"))
        db.add(PaidSend(at=now - timedelta(minutes=80), phone="919800000002", template="code", category="",
                        source="admin-otp"))
        db.add(OrderUpdate(so_no="1", signature="credits-test", status="sent", broadcast_id=424242))
    await wc.save({"rates": {"UTILITY": 0.2, "MARKETING": 0.8}})
    async with session_scope() as db:
        rep = await wc.report(db, now - timedelta(minutes=150), now + timedelta(minutes=1))
        await db.execute(delete(OrderUpdate).where(OrderUpdate.signature == "credits-test"))
    assert rep["now"]["credit"] == 598.4
    assert rep["check"] == {"spent": 1.6, "topped_up": 500.0, "estimated": 1.2, "outside": 0.4}
    assert [(r["phone"], r["paid"], r["cost"]) for r in rep["per_number"]] == [("919800000001", 2, 1.0), ("919800000002", 1, 0.2)]
    assert {i["template"]: i["source"] for i in rep["items"]} == {"order_update": "Order auto-update", "offer": "Sent by hand",
                                                                  "code": "Sign-in code"}


async def test_without_rates_nothing_is_priced(clean):
    await wc.save({"rates": {}})
    async with session_scope() as db:
        db.add(PaidSend(phone="919800000003", template="t", category="UTILITY", source="dashboard-1"))
    async with session_scope() as db:
        rep = await wc.report(db, utcnow() - timedelta(hours=1), utcnow() + timedelta(minutes=1))
    assert rep["check"]["estimated"] is None and rep["per_number"][0]["cost"] is None and rep["items"][0]["cost"] is None


async def test_the_page_settings_and_csv(clean):
    async with session_scope() as db:
        db.add(PaidSend(phone="919800000004", template="=HYPERLINK(1)", category="UTILITY", source="workflow-x"))
    async with _client() as c:
        r = await c.put("/admin/api/wati-credits/settings", headers=H,
                        json={"rates": {"UTILITY": 0.15, "BOGUS": 9, "MARKETING": -1}, "low_alert": 250})
        assert r.json() == {"rates": {"UTILITY": 0.15}, "low_alert": 250.0}
        page = (await c.get("/admin/api/wati-credits?days=7", headers=H)).json()
        assert page["paid"] == 1 and page["items"][0]["source"] == "Workflow" and page["items"][0]["cost"] == 0.15
        csv = (await c.get("/admin/api/wati-credits/export.csv?days=7", headers=H)).text
        assert "'=HYPERLINK(1)" in csv  # never run as a formula in Excel
        assert (await c.get("/admin/api/wati-credits/balance", headers=H)).json()["low_alert"] == 250.0
        assert (await c.get("/admin/api/wati-credits")).status_code in (401, 403)  # owners and admins only
        assert (await c.get("/admin/api/wati-credits?from=2026-13-01", headers=H)).status_code == 400


async def test_the_credits_key_is_used_when_set(real_wati, monkeypatch):
    seen = []

    def answer(req: httpx.Request) -> httpx.Response:
        seen.append(req.headers.get("authorization"))
        return httpx.Response(200, json={"credit": 5})

    client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    monkeypatch.setattr(wati_mod, "_http", lambda: client)
    monkeypatch.setattr(get_settings(), "wati_credits_token", "scoped-key")
    assert (await wc.fetch())["ok"] and seen == ["Bearer scoped-key"]
    from app.services import settings_store

    assert "wati_credits_token" in settings_store.OWNER_ONLY and "wati_credits_token" in settings_store.SECRET_KEYS
