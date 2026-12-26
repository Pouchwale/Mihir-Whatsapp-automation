"""The night digest: during the sending hours each changed line goes out on its own; what changes
outside them reaches a digest customer as ONE order_status_digest at the digest time."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import delete, select, update

from app.db import session_scope
from app.models import MessageLog, OrderDigestItem
from app.services import auto_updates, order_digest
from app.services.wati import wati
from tests.flow import SHREE
from tests.test_auto_updates import H, auto, client, finish, refresh_with, templates_to, updates  # noqa: F401

NIGHT = datetime(2026, 12, 14, 14, 47)      # 8:17 PM India time
LATER = datetime(2026, 12, 14, 20, 0)       # 1:30 AM India time
OPENS = datetime(2026, 12, 15, 3, 31)       # 9:01 AM India time: the sending hours start
DIGEST = datetime(2026, 12, 15, 4, 30)      # 10:00 AM India time: the digest time
DAY = datetime(2026, 12, 15, 6, 0)          # 11:30 AM India time

DIGEST_ON = {"hours_on": True, "hours_from": "09:00", "hours_to": "19:00", "audience": "selected",
             "customers": [SHREE], "digest_on": True, "digest_customers": [SHREE],
             "digest_template": "order_status_digest", "digest_time": "10:00"}


def at(monkeypatch, when: datetime) -> None:
    monkeypatch.setattr(auto_updates, "utcnow", lambda: when)
    monkeypatch.setattr(order_digest, "utcnow", lambda: when)


async def digest_on():
    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
    cfg, errors = await auto_updates.save(DIGEST_ON, "test")
    assert not errors, errors


def digests() -> list[dict]:
    return [m for m in templates_to(SHREE) if m["template"] == "order_status_digest"]


def singles() -> list[dict]:
    return [m for m in templates_to(SHREE) if m["template"] == "order_status_update"]


async def test_night_changes_go_out_together_in_one_digest(auto, monkeypatch):
    await digest_on()
    wati.outbox.clear()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Packed"}}, monkeypatch)
    at(monkeypatch, LATER)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "QC Done"}}, monkeypatch)
    assert templates_to(SHREE) == []                         # nothing at night

    at(monkeypatch, OPENS)                                   # hours start: kept for the digest, not sent singly
    await auto_updates.run_hours_job()
    await finish()
    assert singles() == [] and digests() == []
    assert {u.status for u in await updates() if u.status not in ("replaced", "discarded")} == {"digest"}

    at(monkeypatch, DIGEST)
    await order_digest.run_job()
    [d] = digests()
    p = d["params"]
    assert p["1"] == "Shree Packaging Pvt Ltd" and p["2"] == "2"
    assert "\n" not in p["3"] and "1) SO 45231 · FG-1001" in p["3"] and "2) SO 45232 · FG-1002" in p["3"]
    assert "Ready for Dispatch" in p["3"] and "Packed" not in p["3"]   # the latest status, once
    live = [u for u in await updates() if u.status not in ("replaced", "discarded")]
    assert {u.status for u in live} == {"sent"} and all(u.broadcast_id for u in live)

    await order_digest.run_job()                              # never twice
    assert len(digests()) == 1


async def test_daytime_changes_still_go_out_one_by_one(auto, monkeypatch):
    await digest_on()
    wati.outbox.clear()
    at(monkeypatch, DAY)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    assert len(singles()) == 1 and digests() == []


async def test_a_customer_not_on_the_digest_list_gets_single_messages_in_the_morning(auto, monkeypatch):
    await digest_on()
    auto_updates._cfg["digest_customers"] = ["919000000001"]
    wati.outbox.clear()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    at(monkeypatch, OPENS)
    await auto_updates.run_hours_job()
    await finish()
    assert len(singles()) == 1 and digests() == []


async def test_night_lines_released_after_the_digest_time_do_not_wait_a_day(auto, monkeypatch):
    await digest_on()
    wati.outbox.clear()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    at(monkeypatch, DAY)                                      # the server slept through 9 and 10 AM
    await auto_updates.catch_up_daily()
    await finish()
    assert len(digests()) == 1 and singles() == []


async def test_a_long_list_fits_in_one_whatsapp_message():
    lines = [f"SO {40000 + i} · FGLA{17000 + i} – Ready for dispatch" for i in range(60)]
    text = order_digest.join_lines(lines, 600)
    assert len(text) <= 600 and text.startswith("1) SO 40000") and "more - reply My orders" in text
    assert order_digest.join_lines(["SO 1 · A – QC done"], 600) == "SO 1 · A – QC done"


async def test_digest_settings_are_checked(auto):
    _, errors = await auto_updates.save({**DIGEST_ON, "digest_time": "20:00"}, "test")
    assert "digest_time" in errors
    _, errors = await auto_updates.save({**DIGEST_ON, "digest_template": "no_such_template"}, "test")
    assert "digest_template" in errors
    _, errors = await auto_updates.save({**DIGEST_ON, "digest_params": {"1": "{customer_name}", "2": "{count}", "3": "x"}}, "test")
    assert "{lines}" in errors["digest_params"]
    _, errors = await auto_updates.save({**DIGEST_ON, "mode": "manual"}, "test")
    assert "digest_on" in errors


async def test_the_page_shows_what_each_customer_would_get(auto, monkeypatch):
    await digest_on()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    at(monkeypatch, OPENS)
    await auto_updates.run_hours_job()
    async with client() as c:
        r = await c.get("/admin/api/auto-updates/digest", headers=H)
    [w] = r.json()["waiting"]
    assert w["phone"] == SHREE and w["lines"] == 1 and "YOUR ORDER UPDATES:\nSO 45231 · FG-1001" in w["text"]


# ---------------- nothing changes for anyone until the digest is switched on ----------------
async def test_settings_saved_before_the_digest_existed_load_with_it_off(auto):
    from app.models import AppSetting

    old = {k: v for k, v in auto_updates.config().items() if not k.startswith("digest_")}  # as live has it today
    async with session_scope() as db:
        row = await db.get(AppSetting, auto_updates.KEY)
        row.value = __import__("json").dumps(old)
    for k in list(auto_updates._cfg):
        if k.startswith("digest_"):
            auto_updates._cfg.pop(k)
    auto_updates._cfg.update({k: v for k, v in auto_updates.DEFAULTS.items() if k.startswith("digest_")})
    await auto_updates.load()
    assert auto_updates.config()["digest_on"] is False and not order_digest.on()
    assert auto_updates.config()["template"] == "order_status_update"      # the current template is kept


async def test_an_old_page_saving_without_digest_fields_keeps_the_digest_as_it_was(auto):
    await digest_on()
    async with client() as c:   # the page as it was before: no digest_* fields at all
        r = await c.put("/admin/api/auto-updates", headers=H, json={
            "enabled": True, "watch": ["real_status"], "template": "order_status_update",
            "params": {"1": "{customer_name}", "2": "{fg_item_code}", "3": "{fg_description}", "4": "{real_status}"},
            "audience": "selected", "customers": [SHREE], "max_batch": 50, "mode": "auto",
            "hours_on": True, "hours_from": "09:00", "hours_to": "19:00"})
    assert r.json()["ok"], r.json()
    cfg = auto_updates.config()
    assert cfg["digest_on"] is True and cfg["digest_customers"] == [SHREE] and cfg["digest_template"] == "order_status_digest"


async def test_with_the_digest_off_night_changes_go_out_one_by_one_exactly_as_before(auto, monkeypatch):
    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
    _, errors = await auto_updates.save({**DIGEST_ON, "digest_on": False}, "test")   # set up, but off
    assert not errors, errors
    wati.outbox.clear()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "QC Done"}}, monkeypatch)
    assert templates_to(SHREE) == []
    assert {u.status for u in await updates()} == {"queued"}
    at(monkeypatch, OPENS)
    await auto_updates.run_hours_job()
    await finish()
    at(monkeypatch, DIGEST)
    await order_digest.run_job()                               # the digest job does nothing while off
    await finish()
    assert len(singles()) == 2 and digests() == []
    p = singles()[0]["params"]
    assert set(p) >= {"1", "2", "3", "4"} and p["1"] == "Shree Packaging Pvt Ltd"   # the same 4 values as before
    assert {u.status for u in await updates()} == {"sent"}
    async with session_scope() as db:
        assert (await db.execute(select(OrderDigestItem))).first() is None


async def test_with_the_digest_on_daytime_and_unticked_customers_keep_the_current_template(auto, monkeypatch):
    await digest_on()
    wati.outbox.clear()
    at(monkeypatch, DAY)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    [m] = templates_to(SHREE)
    assert m["template"] == "order_status_update" and m["params"]["4"] == "Ready for Dispatch"


# ---------------- a digest template with a "See my updates" button ----------------
BUTTON = {**DIGEST_ON, "digest_template": "order_updates_ready", "digest_params": {"1": "{customer_name}", "2": "{count}"}}


async def night_then_digest(monkeypatch):
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "QC Done"}}, monkeypatch)
    at(monkeypatch, DIGEST)
    await order_digest.run_job()
    await finish()


async def test_a_button_template_needs_no_lines_value_and_remembers_its_button(auto):
    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
    _, errors = await auto_updates.save(BUTTON, "test")
    assert not errors, errors
    assert auto_updates.config()["digest_button"] == "See my updates"


async def test_tapping_see_my_updates_lists_each_order_on_its_own_line(auto, monkeypatch):
    from tests.flow import tap

    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
    _, errors = await auto_updates.save(BUTTON, "test")
    assert not errors, errors
    wati.outbox.clear()
    await night_then_digest(monkeypatch)
    [d] = [m for m in templates_to(SHREE) if m["template"] == "order_updates_ready"]
    assert d["params"]["2"] == "2"
    await stamp_messages(DIGEST)
    r = await tap(SHREE, "See my updates")
    assert r.outcome == "digest_list"
    assert r.reply_text.split("\n") == ["YOUR ORDER UPDATES:", "1) SO 45231 · FG-1001 – Ready for Dispatch",
                                        "2) SO 45232 · FG-1002 – QC Done"]


async def button_ready():
    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
        await db.execute(delete(MessageLog).where(MessageLog.phone_e164 == SHREE))
    _, errors = await auto_updates.save(BUTTON, "test")
    assert not errors, errors


async def send_by_hand():
    """WhatsApp templates -> Send to one, with a number typed for {{2}}."""
    from app.services import wa_send

    tpl = await wa_send.find("order_updates_ready", "en")
    async with session_scope() as db:
        r = await wa_send.send(db, SHREE, tpl, {"1": "{customer_name}", "2": "74"}, broadcast="x", by_person=True)
    assert r["state"] == "sent", r


async def stamp_messages(when):
    async with session_scope() as db:
        await db.execute(update(MessageLog).where(MessageLog.phone_e164 == SHREE).values(created_at=when))


async def test_a_template_sent_by_hand_still_shows_last_nights_orders_and_starts_no_workflow(auto, monkeypatch):
    from tests.flow import tap

    await button_ready()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45240", "FG-2001"): {"Real Status (PPC)": "Dispatched"}}, monkeypatch)   # Mehta's
    at(monkeypatch, DAY)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"},
                        ("45232", "FG-1002"): {"Real Status (PPC)": "QC Done"}}, monkeypatch)      # daytime
    async with session_scope() as db:   # no digest is recorded for the number
        await db.execute(delete(OrderDigestItem))
    await send_by_hand()
    await stamp_messages(DAY)
    r = await tap(SHREE, "See my updates")
    assert r.outcome == "digest_list"
    assert r.reply_text.split("\n") == ["YOUR ORDER UPDATES:", "1) SO 45231 · FG-1001 – Ready for Dispatch"]
    assert "45240" not in r.reply_text and "45232" not in r.reply_text


async def test_a_tap_after_a_quiet_night_says_so_instead_of_starting_a_workflow(auto, monkeypatch):
    from tests.flow import tap

    await button_ready()
    at(monkeypatch, DAY)
    r = await tap(SHREE, "See my updates")
    assert r.outcome == "digest_list" and r.reply_text == order_digest.NOTHING_CHANGED


async def test_typed_words_unknown_numbers_and_a_workflows_own_button_go_on_as_before(auto, monkeypatch):
    from tests.flow import UNKNOWN, send, tap

    await button_ready()
    assert (await send(SHREE, "See my updates")).outcome != "digest_list"        # typed, not tapped
    assert (await tap(UNKNOWN, "See my updates")).outcome != "digest_list"       # not a customer
    async with session_scope() as db:                                           # a workflow offered it
        db.add(MessageLog(phone_e164=SHREE, direction="out", msg_type="buttons", text="?",
                          options='{"items": [{"title": "See my updates"}]}'))
    assert (await tap(SHREE, "See my updates")).outcome != "digest_list"


def test_last_night_is_the_night_that_ended_before_the_message(monkeypatch):
    monkeypatch.setitem(auto_updates._cfg, "hours_from", "09:00")
    monkeypatch.setitem(auto_updates._cfg, "hours_to", "19:00")
    night = (datetime(2026, 12, 14, 13, 30), datetime(2026, 12, 15, 3, 30))
    assert order_digest.last_night(DAY) == night                                 # 11:30 AM
    assert order_digest.last_night(datetime(2026, 12, 15, 16, 0)) == night       # 9:30 PM the same day
    assert order_digest.last_night(datetime(2026, 12, 16, 0, 30)) == night       # 6 AM the next day
    assert order_digest.last_night(datetime(2026, 12, 15, 3, 30)) == night       # 9:00 AM sharp


async def test_a_long_tap_reply_stays_within_whatsapp_limits():
    lines = [f"SO {40000 + i} · FGLA{17000 + i} – Ready for dispatch" for i in range(300)]
    text = order_digest.list_text(lines)
    assert len(text) <= 4096 and text.startswith("YOUR ORDER UPDATES:\n1) SO 40000") and "more - reply My orders" in text


async def test_hours_and_digest_starting_together_send_one_digest_and_the_tap_lists_it(auto, monkeypatch):
    """Digest time = start of the sending hours (9:00): both jobs fire at the same second."""
    import asyncio

    from tests.flow import tap

    nine = datetime(2026, 12, 15, 3, 30)
    async with session_scope() as db:
        await db.execute(delete(OrderDigestItem))
    _, errors = await auto_updates.save({**BUTTON, "digest_time": "09:00"}, "test")
    assert not errors, errors
    wati.outbox.clear()
    at(monkeypatch, NIGHT)
    await refresh_with({("45231", "FG-1001"): {"Real Status (PPC)": "Ready for Dispatch"}}, monkeypatch)
    at(monkeypatch, nine)
    await asyncio.gather(auto_updates.run_hours_job(), order_digest.run_job())
    await finish()
    assert [m["template"] for m in templates_to(SHREE)] == ["order_updates_ready"]
    await stamp_messages(nine)
    r = await tap(SHREE, "See my updates")
    assert r.outcome == "digest_list" and "1) SO 45231" in r.reply_text
