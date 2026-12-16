"""Order auto-updates: the picked customer's update goes out by itself (a big refresh of other
customers' lines does not hold it), and only inside the sending hours, India time."""
from __future__ import annotations

from datetime import datetime

from app.models import OrderUpdate
from app.services import auto_updates
from app.services.wati import wati
from tests.flow import MEHTA, SHREE
from tests.test_auto_updates import H, auto, client, finish, refresh_with, templates_to, updates  # noqa: F401

NIGHT = datetime(2026, 12, 14, 14, 47)      # 8:17 PM India time (UTC + 5:30)
MORNING = datetime(2026, 12, 15, 3, 35)     # 9:05 AM India time, the next day
EARLY = datetime(2026, 12, 15, 0, 30)       # 6:00 AM India time


def at(monkeypatch, when: datetime) -> None:
    monkeypatch.setattr(auto_updates, "utcnow", lambda: when)


def hours_on():
    auto_updates._cfg.update({"hours_on": True, "hours_from": "09:00", "hours_to": "19:00"})


async def test_the_picked_customer_is_sent_to_at_once_whatever_else_changed(auto, monkeypatch):
    auto_updates._cfg.update({"audience": "selected", "customers": [SHREE], "max_batch": 1})
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},   # Shree: picked
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"},           # Mehta: not picked
                        ("45240", "FG-2002"): {"Real Status (PPC)": "Dispatched"}}, monkeypatch)
    rows = {(u.so_no, u.fg_item_code): u for u in await updates()}
    assert rows[("45231", "FG-1001")].status == "sent" and len(templates_to(SHREE)) == 1
    assert rows[("45240", "FG-2001")].status == "no_number" and templates_to(MEHTA) == []
    assert "picked" in rows[("45240", "FG-2001")].detail


async def test_outside_the_hours_it_waits_for_9_am_then_goes_by_itself(auto, monkeypatch):
    hours_on()
    at(monkeypatch, NIGHT)
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    [u] = await updates()
    assert u.status == "queued" and "goes out at 9:00 AM tomorrow" in u.detail and templates_to(SHREE) == []
    at(monkeypatch, EARLY)
    await auto_updates.run_hours_job()                       # still before 9: nothing
    assert templates_to(SHREE) == []
    at(monkeypatch, MORNING)
    await auto_updates.run_hours_job()
    await finish()
    [u] = await updates()
    assert u.status == "sent" and len(templates_to(SHREE)) == 1


async def test_a_line_that_changes_twice_at_night_gets_one_message_in_the_morning(auto, monkeypatch):
    hours_on()
    at(monkeypatch, NIGHT)
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    at(monkeypatch, MORNING)
    await auto_updates.release_queued()
    await finish()
    sent = templates_to(SHREE)
    assert len(sent) == 1 and sent[0]["params"]["4"] == "Ready for Dispatch"
    assert sorted(u.status for u in await updates()) == ["replaced", "sent"]


async def test_send_pressed_at_night_is_scheduled_for_the_morning(auto, monkeypatch):
    auto_updates._cfg["mode"] = "manual"
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    [u] = await updates()
    assert u.status == "held"
    hours_on()
    at(monkeypatch, NIGHT)
    wati.outbox.clear()
    async with client() as c:
        r = await c.post("/admin/api/auto-updates/send", headers=H, json={"ids": [u.id]})
    assert r.status_code == 200 and r.json()["scheduled_for"] == "9:00 AM tomorrow"
    [u] = await updates()
    assert u.status == "queued" and templates_to(SHREE) == []
    at(monkeypatch, MORNING)
    await auto_updates.run_hours_job()
    await finish()
    assert len(templates_to(SHREE)) == 1


async def test_the_hours_are_checked_when_saved(auto):
    _, errors = await auto_updates.save({"hours_on": True, "hours_from": "19:00", "hours_to": "09:00"}, "test")
    assert "before the end" in errors["hours"]
    _, errors = await auto_updates.save({"hours_on": True, "hours_from": "9", "hours_to": "19:00"}, "test")
    assert "hours" in errors
    _, errors = await auto_updates.save({"hours_on": True, "hours_from": "09:00", "hours_to": "19:00",
                                         "mode": "daily", "daily_time": "21:00"}, "test")
    assert "inside the sending hours" in errors["daily_time"]
    cfg, errors = await auto_updates.save({"hours_on": True, "hours_from": "9:30", "hours_to": "18:00"}, "test")
    assert not errors and cfg["hours_from"] == "09:30"


async def test_lines_held_by_the_old_count_are_sorted_out_at_startup(auto, monkeypatch):
    auto_updates._cfg.update({"audience": "selected", "customers": [SHREE], "max_batch": 1})
    from app.db import session_scope
    old = "943 lines changed in one go (the limit is 50), so nothing was sent. Check them and send or discard."
    async with session_scope() as db:
        for so, fg in (("45231", "FG-1001"), ("45240", "FG-2001")):
            db.add(OrderUpdate(so_no=so, fg_item_code=fg, customer_name="x", signature=f"old-{so}", status="held",
                               detail=old, changes='[{"field": "real_status", "label": "Status", "old": "A", "new": "B"}]'))
    wati.outbox.clear()
    await auto_updates.recheck_held()
    await finish()
    rows = {u.so_no: u for u in await updates()}
    assert rows["45240"].status == "no_number"           # Mehta was never picked: not sent, not waiting
    assert rows["45231"].status == "sent" and len(templates_to(SHREE)) == 1


async def test_a_line_that_changed_back_at_night_still_hears_its_latest_status_at_9(auto, monkeypatch):
    """The owner's choice: any line that changed overnight gets its current status in the morning, even
    when it came back to where it was (PPC sometimes flips a stage for one refresh)."""
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import OrderCache

    async with session_scope() as db:
        was = (await db.execute(select(OrderCache.real_status).where(
            OrderCache.so_no == "45231", OrderCache.fg_item_code == "FG-1001"))).scalars().first()
    hours_on()
    at(monkeypatch, NIGHT)
    wati.outbox.clear()
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": was}}, monkeypatch)
    at(monkeypatch, MORNING)
    await auto_updates.release_queued()
    await finish()
    sent = templates_to(SHREE)
    assert len(sent) == 1 and sent[0]["params"]["4"] == was
    assert sorted(u.status for u in await updates()) == ["replaced", "sent"]
