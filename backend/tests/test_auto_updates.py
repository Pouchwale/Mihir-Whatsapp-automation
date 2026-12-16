"""Order auto-updates: a changed order line sends its customer an approved WhatsApp template."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select

from app.config import get_settings
from app.db import session_scope
from app.jobs import order_refresh
from app.main import app
from app.models import OrderUpdate
from app.services import auto_updates, wa_send
from app.services.wati import wati
from tests.flow import MEHTA, SHREE

pytestmark = pytest.mark.asyncio

H = {"X-Admin-Key": "test-admin"}
GEN = Path(__file__).parent / "_generated"
ORIGINAL = GEN / "orders_dummy.json"
PARAMS = {"1": "{customer_name}", "2": "{fg_item_code}", "3": "{fg_description}", "4": "{real_status}"}


def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.fixture
async def auto(monkeypatch):
    """Auto-updates on, for test numbers only, with SHREE as the one test number."""
    monkeypatch.setattr(wa_send, "GAP_SECONDS", 0)
    monkeypatch.setattr(get_settings(), "workflow_test_numbers", SHREE)
    keep = auto_updates.config()
    async with session_scope() as db:
        await db.execute(delete(OrderUpdate))
    cfg, errors = await auto_updates.save({"enabled": True, "watch": ["real_status"], "template": "order_status_update",
                                           "params": PARAMS, "audience": "test", "max_batch": 50}, "test")
    assert not errors, errors
    yield
    auto_updates._cfg.clear()
    auto_updates._cfg.update(keep)
    monkeypatch.setattr(get_settings(), "orders_file_path", _rel(ORIGINAL))
    assert (await order_refresh.run()).ok


def _rel(p: Path) -> str:
    return p.relative_to(Path(__file__).parent.parent).as_posix()


async def refresh_with(changes: dict[tuple[str, str], dict], monkeypatch) -> None:
    """Run the order refresh on a copy of the dummy orders with some cells changed."""
    rows = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    for r in rows["data"]:
        r.update(changes.get((r["SO No"], r["FG Item Code"]), {}))
    path = GEN / "orders_changed.json"
    path.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "orders_file_path", _rel(path))
    run = await order_refresh.run()
    assert run.ok, run.error
    await finish()


async def finish() -> None:
    for task in list(wa_send._running.values()):
        await asyncio.wait_for(task, 10)


async def updates() -> list[OrderUpdate]:
    async with session_scope() as db:
        return list((await db.execute(select(OrderUpdate).order_by(OrderUpdate.id))).scalars())


def templates_to(phone: str) -> list[dict]:
    return [m["detail"] for m in wati.outbox if m["phone"] == phone and m["kind"] == "template_send"]


async def test_a_status_change_sends_the_template_to_that_customer(auto, monkeypatch):
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"},           # Mehta: not a test number
                        ("45232", "FG-1002"): {"FG Description": "A new description"}},     # not watched
                       monkeypatch)
    sent = templates_to(SHREE)
    assert len(sent) == 1 and sent[0]["template"] == "order_status_update"
    p = sent[0]["params"]
    assert p["1"] == "Shree Packaging Pvt Ltd" and p["2"] == "FG-1001" and p["4"] == "Ready for Dispatch"
    assert p["OrderStatus"] == "Ready for Dispatch"  # WATI's own name for {{4}} goes too
    assert templates_to(MEHTA) == []
    rows = {u.so_no: u for u in await updates()}
    assert set(rows) == {"45231", "45240"}
    assert rows["45231"].status == "sent" and json.loads(rows["45231"].changes)[0]["old"] == "In Production"
    assert rows["45240"].status == "no_number" and "test numbers only" in rows["45240"].detail


async def test_nothing_is_sent_when_switched_off_or_nothing_changed(auto, monkeypatch):
    wati.outbox.clear()
    await refresh_with({}, monkeypatch)
    assert await updates() == []
    auto_updates._cfg["enabled"] = False
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Dispatched"}}, monkeypatch)
    assert await updates() == [] and templates_to(SHREE) == []


async def test_the_first_import_never_sends():
    after = {("1", "", "A"): {"so_no": "1", "real_status": "x"}}
    assert auto_updates.compare({}, after) == []


async def test_the_same_change_is_not_sent_twice(auto, monkeypatch):
    change = {("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}
    await refresh_with(change, monkeypatch)
    await refresh_with({}, monkeypatch)        # back to "In Production": a change, sent
    await refresh_with(change, monkeypatch)    # "Packed" again within a day: not sent again
    assert [u.status for u in await updates()] == ["sent", "sent", "repeat"]


async def test_too_many_changes_are_held_until_a_person_sends_them(auto, monkeypatch):
    auto_updates._cfg["max_batch"] = 1
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Held A"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "Held B"}}, monkeypatch)
    rows = await updates()
    assert [u.status for u in rows] == ["held", "held"] and templates_to(SHREE) == []
    async with client() as c:
        d = (await c.get("/admin/api/auto-updates", headers=H)).json()
        assert d["held"] == 2 and {i["status"] for i in d["items"]} == {"held"}
        r = await c.post("/admin/api/auto-updates/send", headers=H, json={"ids": [rows[0].id]})
        assert r.status_code == 200, r.text
        await finish()
        r = await c.post("/admin/api/auto-updates/discard", headers=H, json={"ids": [rows[1].id]})
        assert r.json()["count"] == 1
        d = (await c.get("/admin/api/auto-updates", headers=H)).json()
    by_id = {i["id"]: i for i in d["items"]}
    assert by_id[rows[0].id]["status"] == "sent" and by_id[rows[0].id]["sends"][0]["state"] == "sent"
    assert by_id[rows[1].id]["status"] == "discarded"
    assert [p["params"]["4"] for p in templates_to(SHREE)] == ["Held A"]


async def test_everyone_reaches_a_customer_who_is_not_a_test_number(auto, monkeypatch):
    auto_updates._cfg["audience"] = "everyone"
    wati.outbox.clear()
    await refresh_with({("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}}, monkeypatch)
    assert [p["params"]["4"] for p in templates_to(MEHTA)] == ["Dispatched"]


async def test_a_new_order_line_is_sent_only_when_asked_for(auto, monkeypatch):
    rows = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    extra = dict(rows["data"][0], **{"SO No": "45299", "FG Item Code": "FG-9", "Real Status (PPC)": "Order received"})
    path = GEN / "orders_new_line.json"
    path.write_text(json.dumps({"data": rows["data"] + [extra]}, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(get_settings(), "orders_file_path", _rel(path))
    assert (await order_refresh.run()).ok
    assert await updates() == []
    monkeypatch.setattr(get_settings(), "orders_file_path", _rel(ORIGINAL))
    assert (await order_refresh.run()).ok
    auto_updates._cfg["new_lines"] = True
    wati.outbox.clear()
    monkeypatch.setattr(get_settings(), "orders_file_path", _rel(path))
    assert (await order_refresh.run()).ok
    await finish()
    rows = await updates()
    assert len(rows) == 1 and rows[0].is_new and rows[0].status == "sent"
    assert [p["params"]["4"] for p in templates_to(SHREE)] == ["Order received"]


async def test_changing_a_test_order_sends_like_a_real_change(auto):
    tester = "916666666666"
    wati.outbox.clear()
    async with client() as c:
        try:
            assert (await c.post("/admin/api/test-data/customers", headers=H,
                                 json={"phone": tester, "name": "Auto Tester"})).status_code == 200
            r = await c.post("/admin/api/test-data/orders", headers=H, json={
                "phone": tester, "so_no": "99501", "fg_item_code": "FG-A", "fg_description": "Test pouch",
                "real_status": "In printing"})
            oid = r.json()["id"]
            assert await updates() == []  # a new line, and new lines are off
            r = await c.put(f"/admin/api/test-data/orders/{oid}", headers=H, json={
                "phone": tester, "so_no": "99501", "fg_item_code": "FG-A", "fg_description": "Test pouch",
                "real_status": "Dispatched"})
            assert r.status_code == 200, r.text
            await finish()
        finally:
            await c.delete(f"/admin/api/test-data/customers/{tester}", headers=H)
    rows = await updates()
    assert len(rows) == 1 and rows[0].source == "test data" and rows[0].status == "sent"
    assert [p["params"]["4"] for p in templates_to(tester)] == ["Dispatched"]  # a Test data customer counts as a test number


async def test_settings_are_checked_before_they_are_saved(auto):
    async with client() as c:
        r = await c.put("/admin/api/auto-updates", headers=H, json={
            "enabled": True, "watch": ["so_no"], "template": "no_such_template", "params": {}, "audience": "x",
            "max_batch": 0})
        e = r.json()["errors"]
        assert set(e) == {"watch", "template", "audience", "max_batch"}
        r = await c.put("/admin/api/auto-updates", headers=H, json={
            "enabled": True, "watch": ["real_status"], "template": "order_status_update", "params": {"1": "{customer_name}"}})
        assert "params" in r.json()["errors"]
        d = (await c.get("/admin/api/auto-updates", headers=H)).json()
    assert d["config"]["params"] == PARAMS  # nothing was stored
    assert {w["key"] for w in d["watchable"]} >= {"real_status", "fg_description"}
    assert not {"so_no", "po_no", "fg_item_code"} & {w["key"] for w in d["watchable"]}


# ---------------- when to send: manual / once a day ----------------
async def test_manual_mode_waits_for_a_person(auto, monkeypatch):
    auto_updates._cfg["mode"] = "manual"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    [u] = await updates()
    assert u.status == "held" and "manual" in u.detail and templates_to(SHREE) == []
    async with client() as c:
        assert (await c.get("/admin/api/auto-updates", headers=H)).json()["waiting"][0]["id"] == u.id
        assert (await c.post("/admin/api/auto-updates/send", headers=H, json={"ids": [u.id]})).status_code == 200
    await finish()
    assert [p["params"]["4"] for p in templates_to(SHREE)] == ["Packed"]


async def test_daily_mode_sends_once_with_the_latest_details(auto, monkeypatch):
    auto_updates._cfg["mode"] = "daily"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "Printing"}}, monkeypatch)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)  # 45232 back
    assert templates_to(SHREE) == [] and {u.status for u in await updates()} == {"queued"}
    async with client() as c:
        d = (await c.get("/admin/api/auto-updates", headers=H)).json()
        assert d["queued"] == 4
    await auto_updates.send_daily()
    await finish()
    rows = await updates()
    by = [(u.so_no, u.status) for u in rows]
    # 45231: two changes -> one message with the latest; 45232: changed and changed back -> nothing
    assert by == [("45231", "replaced"), ("45232", "replaced"), ("45231", "sent"), ("45232", "discarded")], by
    sent = [u for u in rows if u.status == "sent"][0]
    assert json.loads(sent.changes) == [{"field": "real_status", "label": json.loads(sent.changes)[0]["label"],
                                         "old": "In Production", "new": "Ready for Dispatch"}]
    assert [p["params"]["4"] for p in templates_to(SHREE)] == ["Ready for Dispatch"]


async def test_daily_send_does_nothing_when_switched_off(auto, monkeypatch):
    auto_updates._cfg["mode"] = "daily"
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    auto_updates._cfg["enabled"] = False
    assert await auto_updates.send_daily() is None
    assert [u.status for u in await updates()] == ["queued"]


async def test_a_missed_daily_send_goes_out_at_startup(auto, monkeypatch):
    from datetime import timedelta
    from sqlalchemy import update as sql_update
    from app.models import utcnow
    auto_updates._cfg["mode"] = "daily"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    await auto_updates.catch_up_daily()  # queued after the last daily time: not due yet
    assert [u.status for u in await updates()] == ["queued"]
    async with session_scope() as db:
        await db.execute(sql_update(OrderUpdate).values(created_at=utcnow() - timedelta(days=2)))
    await auto_updates.catch_up_daily()
    await finish()
    assert [u.status for u in await updates()] == ["sent"] and len(templates_to(SHREE)) == 1


async def test_daily_time_is_checked_and_india_time_is_used(auto):
    cfg, errors = await auto_updates.save({**auto_updates.config(), "mode": "daily", "daily_time": "25:00"}, "t")
    assert "daily_time" in errors
    cfg, errors = await auto_updates.save({**auto_updates.config(), "mode": "daily", "daily_time": "9:30"}, "t")
    assert not errors and cfg["daily_time"] == "09:30"
    from datetime import datetime
    # 09:30 India time is 04:00 UTC: at 05:00 UTC the last due time is today 04:00
    assert auto_updates.last_daily_time(datetime(2026, 1, 2, 5, 0)) == datetime(2026, 1, 2, 4, 0)
    assert auto_updates.last_daily_time(datetime(2026, 1, 2, 3, 0)) == datetime(2026, 1, 1, 4, 0)


async def test_send_now_on_the_daily_queue_still_sends_one_message_per_line(auto, monkeypatch):
    auto_updates._cfg["mode"] = "daily"
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    ids = [u.id for u in await updates()]
    async with client() as c:
        r = await c.post("/admin/api/auto-updates/send", headers=H, json={"ids": ids})
        assert r.status_code == 200, r.text
    await finish()
    assert [u.status for u in await updates()] == ["replaced", "sent"]
    assert [p["params"]["4"] for p in templates_to(SHREE)] == ["Ready for Dispatch"]


async def test_a_send_whatsapp_refused_shows_failed_and_may_be_tried_again(auto, monkeypatch):
    real = wati.send_template_message

    async def refuse(*a, **k):
        raise RuntimeError("template refused")
    monkeypatch.setattr(wati, "send_template_message", refuse)
    change = {("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}
    await refresh_with(change, monkeypatch)
    async with client() as c:
        d = (await c.get("/admin/api/auto-updates", headers=H)).json()
    assert d["items"][0]["status"] == "failed" and d["items"][0]["sends"][0]["state"] == "failed"
    monkeypatch.setattr(wati, "send_template_message", real)
    wati.outbox.clear()
    await refresh_with({}, monkeypatch)       # back to In Production (sent)
    await refresh_with(change, monkeypatch)   # Packed again: the first one never arrived, so not a repeat
    assert [u.status for u in await updates()][-1] == "sent"
    assert [p["params"]["4"] for p in templates_to(SHREE)][-1] == "Packed"


async def test_only_the_picked_customers_get_updates(auto, monkeypatch):
    cfg, errors = await auto_updates.save({**auto_updates.config(), "audience": "selected", "customers": []}, "t")
    assert "customers" in errors
    cfg, errors = await auto_updates.save({**auto_updates.config(), "audience": "selected", "customers": [MEHTA[2:]]}, "t")
    assert not errors and cfg["customers"] == [MEHTA]
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"},        # Shree: a test number, not picked
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}},   # Mehta: picked
                       monkeypatch)
    assert templates_to(SHREE) == [] and [p["params"]["4"] for p in templates_to(MEHTA)] == ["Dispatched"]
    rows = {u.so_no: u for u in await updates()}
    assert rows["45240"].status == "sent"
    assert rows["45231"].status == "no_number" and "picked" in rows["45231"].detail


async def test_never_send_wins_over_everyone_and_over_picked(auto, monkeypatch):
    cfg, errors = await auto_updates.save({**auto_updates.config(), "audience": "everyone", "blocked": ["not a number"]}, "t")
    assert "blocked" in errors
    cfg, errors = await auto_updates.save({**auto_updates.config(), "audience": "everyone", "blocked": [MEHTA[2:]]}, "t")
    assert not errors and cfg["blocked"] == [MEHTA]
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"},        # Shree: still gets it
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}},   # Mehta: never send
                       monkeypatch)
    assert templates_to(MEHTA) == [] and [p["params"]["4"] for p in templates_to(SHREE)] == ["Packed"]
    rows = {u.so_no: u for u in await updates()}
    assert rows["45240"].status == "no_number" and "Never send" in rows["45240"].detail
    # ticked under "only the customers I pick" as well: never send still wins
    cfg, errors = await auto_updates.save({**auto_updates.config(), "audience": "selected", "customers": [MEHTA]}, "t")
    assert not errors
    wati.outbox.clear()
    await refresh_with({("45240", "FG-2001"): {"Real Status (PPC)": "Delivered"}}, monkeypatch)
    assert templates_to(MEHTA) == []


async def test_taking_a_customer_off_never_send_lets_updates_through_again(auto, monkeypatch):
    await auto_updates.save({**auto_updates.config(), "audience": "everyone", "blocked": [MEHTA]}, "t")
    cfg, errors = await auto_updates.save({**auto_updates.config(), "blocked": []}, "t")
    assert not errors and cfg["blocked"] == []
    wati.outbox.clear()
    await refresh_with({("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}}, monkeypatch)
    assert [p["params"]["4"] for p in templates_to(MEHTA)] == ["Dispatched"]


# From the December review of the live code
# 2. the hold limit counted every customer's lines, not the ones anyone would be told about
async def test_lines_nobody_would_be_told_about_do_not_hold_back_the_rest(auto, monkeypatch):
    auto_updates._cfg["max_batch"] = 1
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},  # SHREE: test number
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}},         # Mehta: not one
                       monkeypatch)
    rows = {u.so_no: u for u in await updates()}
    assert rows["45240"].status == "no_number"  # recorded, but not counted against the limit of 1
    assert rows["45231"].status == "sent" and len(templates_to(SHREE)) == 1


# 5. a WATI hiccup marked every update "failed" for good
async def test_updates_stay_waiting_when_wati_does_not_answer(auto, monkeypatch):
    async def down(force=False):
        return {"ok": False, "simulated": False, "templates": [], "detail": "WATI 503"}

    monkeypatch.setattr(wa_send, "catalogue", down)
    sent_alerts: list[str] = []

    async def alert(key, title, *a, **k):
        sent_alerts.append(title)
        return True

    monkeypatch.setattr(auto_updates.alerts, "notify_throttled", alert)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    u = {x.so_no: x for x in await updates()}["45231"]
    # kept, and tried again by itself at the next refresh - nobody has to press Send
    assert u.status == "queued" and "WATI did not answer" in (u.detail or "") and "tried again" in u.detail
    assert sent_alerts == ["Order auto-updates are waiting for WATI"]


async def test_replaced_or_discarded_updates_can_be_sent_after_all(monkeypatch):
    from sqlalchemy import delete as _del

    from app.models import OrderUpdate as OU
    from app.services import auto_updates as au

    sent: list[list[int]] = []

    async def fake_send(ids, by):
        sent.append(sorted(ids))
        return 77

    monkeypatch.setattr(au, "_send", fake_send)
    async with session_scope() as db:
        rows = [OU(so_no="RS1", signature=f"rs-{i}", status=s) for i, s in enumerate(("replaced", "discarded", "sent", "no_number"))]
        db.add_all(rows)
        await db.flush()
        ids = [r.id for r in rows]
    n, bid = await au.resend(ids, by="tester")
    async with session_scope() as db:
        states = [(await db.get(OU, i)).status for i in ids]
        await db.execute(_del(OU).where(OU.so_no == "RS1"))
    assert (n, bid) == (2, 77) and sent == [sorted(ids[:2])]
    assert states == ["held", "held", "sent", "no_number"]  # only the finished-unsent ones; the rest untouched
