"""Messages the Pouchwale Mini shop hands over: who may hand them in, sending each one at most once, and
WATI's delivery reports. Every number and key here is made up."""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, func, select

from app import config
from app.db import session_scope
from app.jobs import retention
from app.main import app
from app.models import InboundQueue, MessageLog, PaidSend, WebhookLog, utcnow
from app.services import bot_mode, preflight, wa_send
from app.services.wati import wati
from app.shop import messages as shop_messages
from app.shop.models import ShopMessage

KEY = "shop-key-for-tests-only-0123456789abcdef"
H = {"Authorization": f"Bearer {KEY}"}
PHONE = "917777777777"
URL = "/api/shop/messages"
BASE = "https://live-mt-server.wati.io/tenant123"
SEND = f"{BASE}/api/v1/sendTemplateMessage"
HOOK = "/webhook/wati?token=test-hook"
TEMPLATES = [
    {"id": "1", "name": "mini_order_confirmed", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Hello {{1}}, your order number is {{2}} and the total is {{3}}. Thank you."},
    {"id": "2", "name": "order_status_update", "status": "APPROVED", "category": "UTILITY", "language": "en", "body": "Hi {{1}}."},
    {"id": "3", "name": "mini_waiting", "status": "PENDING", "category": "UTILITY", "language": "en", "body": "Hi {{1}}."},
]


@pytest_asyncio.fixture(autouse=True)
async def shop(monkeypatch):
    """The key is set, every customer is allowed, WATI is connected (and mocked by respx where it is called)."""
    saved = config.overrides()
    config.apply_overrides({**saved, "shop_api_key": KEY, "shop_audience": "everyone", "wati_base_url": BASE,
                            "wati_token": "tok123", "wati_dry_run": False})
    wa_send._cache.update(at=0.0, data=None)

    async def templates():
        return TEMPLATES
    monkeypatch.setattr(wati, "list_templates", templates)  # no test reaches WATI itself
    async with session_scope() as db:
        for t in (ShopMessage, MessageLog, PaidSend, InboundQueue, WebhookLog):
            await db.execute(delete(t))
    yield
    wa_send._cache.update(at=0.0, data=None)
    config.apply_overrides(saved)


def body(**over) -> dict:
    return {"id": str(uuid.uuid4()), "phone": PHONE, "template": "mini_order_confirmed", "language": "en",
            "params": {"1": "Asha", "2": "PWM-123456", "3": "₹6,844"},
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=24)).isoformat(), **over}


def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def hand_in(**over) -> str:
    b = body(**over)
    async with client() as c:
        r = await c.post(URL, json=b, headers=H)
    assert r.status_code == 202, r.text
    return b["id"]


async def row(mid: str) -> ShopMessage:
    async with session_scope() as db:
        return await db.get(ShopMessage, mid)


async def count(model) -> int:
    async with session_scope() as db:
        return await db.scalar(select(func.count()).select_from(model))


async def change(mid: str, **values) -> None:
    async with session_scope() as db:
        m = await db.get(ShopMessage, mid)
        for k, v in values.items():
            setattr(m, k, v)


# ---------------- who may hand in a message ----------------
@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": KEY},
                                     {"Authorization": "Bearer "}, {"X-Admin-Key": "test-admin"}])
@pytest.mark.parametrize("path", [URL, URL + "/status", "/api/shop/ping"])
async def test_only_the_shops_key_opens_these_addresses(headers, path):
    async with client() as c:
        r = await (c.get(path, headers=headers) if path.endswith("ping") else c.post(path, json=body(), headers=headers))
    assert r.status_code == 401
    assert await count(ShopMessage) == 0


async def test_without_a_key_on_the_server_everything_is_closed():
    config.apply_overrides({**config.overrides(), "shop_api_key": ""})
    async with client() as c:
        assert (await c.post(URL, json=body(), headers={"Authorization": "Bearer "})).status_code == 503
        assert (await c.get("/api/shop/ping", headers=H)).status_code == 503


async def test_guessing_keys_is_slowed_down_but_the_right_key_still_works():
    async with client() as c:
        codes = [(await c.get("/api/shop/ping", headers={"Authorization": f"Bearer guess{i}"})).status_code for i in range(40)]
        assert codes[0] == 401 and codes[-1] == 429
        assert (await c.get("/api/shop/ping", headers=H)).status_code == 200


async def test_a_good_message_is_kept_once():
    b = body()
    async with client() as c:
        first = await c.post(URL, json=b, headers=H)
        again = await c.post(URL, json=b, headers=H)
    assert (first.status_code, first.json()) == (202, {"id": b["id"], "state": "queued"})
    assert (again.status_code, again.json()) == (200, {"id": b["id"], "state": "queued", "error": None})
    m = await row(b["id"])
    assert m.phone_e164 == PHONE and json.loads(m.params) == b["params"]
    assert await count(ShopMessage) == 1


async def test_the_same_message_twice_at_the_same_moment_is_kept_once():
    b = body()
    async with client() as c:
        got = await asyncio.gather(*(c.post(URL, json=b, headers=H) for _ in range(4)))
    assert {r.status_code for r in got} <= {200, 202}
    assert await count(ShopMessage) == 1


@pytest.mark.parametrize("over, code, words", [
    ({"template": "order_status_update"}, 403, "mini_"),
    ({"template": "mini_unknown"}, 422, "mini_unknown"),
    ({"template": "mini_waiting"}, 422, "mini_waiting"),
    ({"params": {"1": "Asha", "2": "PWM-1"}}, 422, "{{3}}"),
    ({"params": {"1": "Asha", "2": "PWM-1", "3": " "}}, 422, "{{3}}"),
    ({"params": {"1": "a", "2": "b", "3": "c", "4": "d"}}, 422, "{{4}}"),
    ({"phone": "12345"}, 422, "phone"),
    ({"id": "not-an-id"}, 422, ""),
    ({"expires_at": "soon"}, 422, ""),
])
async def test_a_message_that_cannot_be_sent_is_refused_with_the_reason(over, code, words):
    async with client() as c:
        r = await c.post(URL, json=body(**over), headers=H)
    assert r.status_code == code and words in r.text
    assert await count(ShopMessage) == 0


async def test_when_wati_cannot_list_the_templates_the_shop_is_asked_to_try_later(monkeypatch):
    async def down(force=False):
        return {"ok": False, "templates": [], "detail": "x"}
    monkeypatch.setattr(wa_send, "catalogue", down)
    async with client() as c:
        assert (await c.post(URL, json=body(), headers=H)).status_code == 503


async def test_too_big_a_body_is_refused():
    async with client() as c:
        assert (await c.post(URL, json=body(params={"1": "x" * 20000}), headers=H)).status_code == 413


async def test_status_of_known_messages_only_and_at_most_100():
    mid = await hand_in()
    async with client() as c:
        r = await c.post(URL + "/status", json={"ids": [mid, str(uuid.uuid4())]}, headers=H)
        assert [(m["id"], m["state"], m["error"]) for m in r.json()["messages"]] == [(mid, "queued", None)]
        assert PHONE not in r.text
        assert (await c.post(URL + "/status", json={"ids": [str(uuid.uuid4())] * 101}, headers=H)).status_code == 422


async def test_ping_says_who_gets_messages():
    async with client() as c:
        assert (await c.get("/api/shop/ping", headers=H)).json() == {"ok": True, "audience": "everyone", "wati": True}


def test_a_short_key_stops_a_production_start():
    from tests.test_hardening import _prod

    assert any("SHOP_API_KEY" in p for p in preflight.fatal_problems(_prod(shop_api_key="short")))
    assert preflight.fatal_problems(_prod(shop_api_key=KEY)) == []


# ---------------- sending ----------------
@respx.mock
async def test_it_is_sent_once_and_written_down():
    seen = []

    async def answer(request):
        m = await row(mid)
        seen.append((m.state, dict(request.url.params), json.loads(request.content)))  # committed before WATI is called
        return Response(200, json={"result": True})
    respx.post(SEND).mock(side_effect=answer)
    mid = await hand_in()
    assert await shop_messages.run() == 1
    assert await shop_messages.run() == 0
    (state, query, sent), = seen
    assert state == "sending" and query == {"whatsappNumber": PHONE}
    assert sent["template_name"] == "mini_order_confirmed" and sent["broadcast_name"] == "pouchwale-mini"
    assert sent["parameters"] == [{"name": "1", "value": "Asha"}, {"name": "2", "value": "PWM-123456"}, {"name": "3", "value": "₹6,844"}]
    assert (await row(mid)).state == "sent"
    async with session_scope() as db:
        line = (await db.execute(select(MessageLog))).scalar_one()
        paid = (await db.execute(select(PaidSend))).scalar_one()
    assert line.direction == "out" and "PWM-123456" in line.text and paid.source == "pouchwale-mini"


@respx.mock
async def test_two_workers_at_once_send_it_once():
    route = respx.post(SEND).mock(return_value=Response(200, json={"result": True}))
    await hand_in()
    await asyncio.gather(shop_messages.run(), shop_messages.run())
    assert route.call_count == 1


@respx.mock
async def test_it_goes_out_while_the_bot_is_offline():
    route = respx.post(SEND).mock(return_value=Response(200, json={"result": True}))
    bot_mode._state["mode"] = "offline"
    mid = await hand_in()
    await shop_messages.run()
    assert route.call_count == 1 and (await row(mid)).state == "sent"
    assert bot_mode.may_send(PHONE) is False  # only the shop's message was let through


@respx.mock
@pytest.mark.parametrize("answer", [httpx.ConnectError("no route"), httpx.ConnectTimeout("slow"), Response(429, text="slow down")])
async def test_what_surely_did_not_go_out_is_tried_again_and_then_given_up(answer):
    route = respx.post(SEND).mock(**({"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}))
    mid = await hand_in()
    waits = []
    for _ in range(5):
        await change(mid, next_at=utcnow())
        await shop_messages.run()
        m = await row(mid)
        waits.append(round((m.next_at - utcnow()).total_seconds() / 60) if m.state == "queued" else m.state)
    assert waits == [1, 5, 15, 60, "failed"] and route.call_count == 5
    assert (await row(mid)).unsure is False


@respx.mock
@pytest.mark.parametrize("answer", [httpx.ReadTimeout("slow"), httpx.RemoteProtocolError("cut"), Response(500, text="oops"), ValueError("?")])
async def test_when_wati_gives_no_clear_answer_it_is_never_sent_again(answer):
    route = respx.post(SEND).mock(**({"side_effect": answer} if isinstance(answer, Exception) else {"return_value": answer}))
    mid = await hand_in()
    await shop_messages.run()
    await shop_messages.run()
    m = await row(mid)
    assert route.call_count == 1 and m.state == "failed" and m.unsure and "may have been sent" in m.error


@respx.mock
@pytest.mark.parametrize("answer", [Response(400, text="bad template"), Response(200, json={"result": False, "info": "bad template"})])
async def test_what_wati_refuses_is_failed_with_its_reason(answer):
    respx.post(SEND).mock(return_value=answer)
    mid = await hand_in()
    await shop_messages.run()
    m = await row(mid)
    assert m.state == "failed" and "bad template" in m.error and not m.unsure


@respx.mock
async def test_a_send_cut_off_by_a_restart_is_not_repeated():
    route = respx.post(SEND).mock(return_value=Response(200, json={"result": True}))
    mid = await hand_in()
    await change(mid, state="sending", claimed_at=utcnow() - timedelta(minutes=3))
    await shop_messages.run()
    m = await row(mid)
    assert route.call_count == 0 and m.state == "failed" and "may have been sent" in m.error


@respx.mock
async def test_a_late_message_is_dropped():
    route = respx.post(SEND).mock(return_value=Response(200, json={"result": True}))
    mid = await hand_in(expires_at=(datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat())
    await shop_messages.run()
    assert route.call_count == 0
    assert ((await row(mid)).state, (await row(mid)).error) == ("failed", "Too late to send.")


@respx.mock
async def test_test_mode_reaches_test_numbers_only():
    route = respx.post(SEND).mock(return_value=Response(200, json={"result": True}))
    config.apply_overrides({**config.overrides(), "shop_audience": "test", "workflow_test_numbers": "918888888888"})
    mine, stranger = await hand_in(phone="918888888888"), await hand_in()
    await shop_messages.run()
    assert route.call_count == 1
    assert (await row(mine)).state == "sent"
    assert (await row(stranger)).state == "skipped" and "test numbers" in (await row(stranger)).error


def test_the_servers_own_default_is_test_numbers_only():
    assert config.Settings.model_fields["shop_audience"].default == "test"
    assert config.Settings.model_fields["shop_api_key"].default == ""


async def test_old_finished_messages_are_cleaned_up_and_waiting_ones_stay():
    old = utcnow() - timedelta(days=400)
    done, waiting = await hand_in(), await hand_in()
    await change(done, state="read", created_at=old)
    await change(waiting, created_at=old)
    await retention.run()
    assert await row(done) is None and await row(waiting) is not None


# ---------------- WATI's delivery reports ----------------
def report(event: str, **over) -> dict:
    return {"eventType": event, "id": "wati-1", "whatsappMessageId": "wamid.1", "localMessageId": "local-1", "timestamp": "1767225600", **over}


def sent_report(**over) -> dict:
    return report("templateMessageSent_v2", statusString="SENT", waId=PHONE, templateName="mini_order_confirmed", **over)


DELIVERED = report("sentMessageDELIVERED_v2", statusString="Delivered")
READ = report("sentMessageREAD_v2", statusString="Read")
FAILED = report("templateMessageFailed", statusString="Failed", failedCode="131026", failedDetail="Message undeliverable")


async def sent_message() -> str:
    mid = await hand_in()
    await change(mid, state="sent", claimed_at=utcnow())
    return mid


async def tell(*reports) -> None:
    async with client() as c:
        for p in reports:
            r = await c.post(HOOK, json=p)
            assert r.status_code == 200


@pytest.mark.parametrize("reports, state", [
    ([sent_report()], "sent"),
    ([sent_report(), DELIVERED], "delivered"),
    ([sent_report(), DELIVERED, READ], "read"),
    ([sent_report(), READ, DELIVERED], "read"),
    ([sent_report(), READ, sent_report()], "read"),
    ([sent_report(), FAILED], "failed"),
    ([sent_report(), DELIVERED, FAILED], "delivered"),
    ([sent_report(), {**DELIVERED, "whatsappMessageId": None}], "delivered"),
    ([sent_report(), {**DELIVERED, "whatsappMessageId": "wamid.other", "localMessageId": "other"}], "sent"),
    ([sent_report(), {**DELIVERED, "whatsappMessageId": None, "localMessageId": None}], "sent"),
])
async def test_reports_move_a_message_forward_only(reports, state):
    mid = await sent_message()
    await tell(*reports)
    m = await row(mid)
    assert m.state == state and (m.error == "Message undeliverable (131026)" if state == "failed" else m.error is None)


async def test_reports_never_look_like_a_customers_message():
    await sent_message()
    await tell(sent_report(), DELIVERED, READ, FAILED, report("sentMessageREPLIED_v2", waId=PHONE, text="hi"))
    assert await count(InboundQueue) == 0 and await count(MessageLog) == 0 and await count(WebhookLog) == 0


async def test_an_unsure_message_becomes_sure_when_a_report_comes():
    mid = await hand_in()
    await change(mid, state="failed", unsure=True, error="WATI gave no clear answer. The message may have been sent.", claimed_at=utcnow())
    await tell(sent_report(), DELIVERED)
    m = await row(mid)
    assert (m.state, m.error, m.unsure) == ("delivered", None, False)


async def test_a_refused_message_is_not_revived_by_another_messages_report():
    mid = await hand_in()
    await change(mid, state="failed", error="wati refused", claimed_at=utcnow())
    await tell(sent_report())
    assert (await row(mid)).state == "failed"


@respx.mock
async def test_a_report_that_overtakes_the_answer_is_kept():
    async def answer(_request):
        await tell(sent_report(), DELIVERED)
        return Response(200, json={"result": True})
    respx.post(SEND).mock(side_effect=answer)
    mid = await hand_in()
    await shop_messages.run()
    assert (await row(mid)).state == "delivered"


async def test_each_report_goes_to_its_own_message():
    first, second = await sent_message(), await sent_message()
    await change(first, claimed_at=utcnow() - timedelta(seconds=30))
    await tell(sent_report(), sent_report(whatsappMessageId="wamid.2", localMessageId="local-2"),
               {**READ, "whatsappMessageId": "wamid.2", "localMessageId": "local-2"})
    assert ((await row(first)).state, (await row(second)).state) == ("sent", "read")


@pytest.mark.parametrize("over", [{"waId": "916666666666"}, {"templateName": "order_status_update"}])
async def test_the_bots_own_templates_are_left_alone(over):
    mid = await sent_message()
    await tell({**sent_report(), **over}, READ)
    assert (await row(mid)).state == "sent"


async def test_an_old_message_is_not_matched():
    mid = await sent_message()
    await change(mid, claimed_at=utcnow() - timedelta(minutes=11))
    await tell(sent_report(), READ)
    assert (await row(mid)).state == "sent"


async def test_trouble_while_saving_a_report_still_answers_200(monkeypatch):
    async def broken(*_a):
        raise RuntimeError("database away")
    monkeypatch.setattr(shop_messages, "apply_report", broken)
    await tell(DELIVERED)


# ---------------- found in review ----------------
async def test_the_same_message_again_also_says_why_it_failed():
    b = body()
    async with client() as c:
        await c.post(URL, json=b, headers=H)
        await change(b["id"], state="failed", unsure=True, error=shop_messages.UNSURE)
        again = await c.post(URL, json=b, headers=H)
    assert (again.status_code, again.json()) == (200, {"id": b["id"], "state": "failed", "error": shop_messages.UNSURE})


async def test_reports_at_the_same_moment_never_go_backwards():
    for i in range(12):
        mid = await sent_message()
        ids = {"whatsappMessageId": f"wamid.r{i}", "localMessageId": f"r{i}"}
        await tell(sent_report(**ids))
        async with client() as c:
            await asyncio.gather(*(c.post(HOOK, json={**p, **ids}) for p in (READ, DELIVERED, DELIVERED, READ, DELIVERED)))
        assert (await row(mid)).state == "read", i


async def test_a_sent_report_during_the_answer_is_not_lost():
    for i in range(12):
        mid = await hand_in()
        await change(mid, state="sending", claimed_at=utcnow())
        ids = {"whatsappMessageId": f"wamid.f{i}", "localMessageId": f"f{i}"}
        async with client() as c:
            await asyncio.gather(shop_messages._finish(mid, "sent"), c.post(HOOK, json=sent_report(**ids)))
        assert (await row(mid)).wati_msg_id == f"wamid.f{i}", i


@pytest.mark.parametrize("first, state", [(FAILED, "failed"), (DELIVERED, "delivered")])
async def test_a_report_without_a_sent_report_before_it_still_counts(first, state):
    mid = await sent_message()
    await tell({**first, "waId": PHONE, "templateName": "mini_order_confirmed"})
    assert (await row(mid)).state == state


async def test_a_report_belongs_to_the_message_that_surely_went_out():
    unsure, second = await hand_in(), await sent_message()
    await change(unsure, state="failed", unsure=True, error=shop_messages.UNSURE, claimed_at=utcnow() - timedelta(minutes=2))
    await tell(sent_report(), DELIVERED)
    assert ((await row(unsure)).state, (await row(second)).state) == ("failed", "delivered")


@respx.mock
async def test_a_number_without_whatsapp_is_failed():
    respx.post(SEND).mock(return_value=Response(200, json={"result": True, "validWhatsAppNumber": False}))
    mid = await hand_in()
    await shop_messages.run()
    assert ((await row(mid)).state, (await row(mid)).error) == ("failed", "This number is not on WhatsApp.")


async def test_a_report_that_cannot_be_written_still_answers_200(monkeypatch):
    await sent_message()

    async def late(db, _payload):
        m = (await db.execute(select(ShopMessage))).scalars().first()
        m.updated_at = "not a time"  # refused only when it is written
        return True
    monkeypatch.setattr(shop_messages, "apply_report", late)
    await tell(DELIVERED)


@respx.mock
async def test_registering_the_webhook_keeps_the_report_events():
    hooks = respx.route(path__regex=r".*/webhookEndpoints").mock(return_value=Response(200, json={"result": []}))
    config.apply_overrides({**config.overrides(), "wati_webhook_token": "a-long-enough-hook-token", "public_base_url": "https://bot.example.com"})
    async with client() as c:
        await c.post("/admin/api/wati/register-webhook", json={"phone_number": "919999999999"}, headers={"X-Admin-Key": "test-admin"})
    sent = json.loads(hooks.calls.last.request.content)
    assert set(shop_messages.REPORTS) | {"message"} == set(sent[0]["eventTypes"])


# ---------------- a module of its own ----------------
def test_the_bot_knows_the_shop_only_through_its_few_hooks():
    root = Path(config.__file__).parent
    users = {p.relative_to(root).as_posix() for p in root.rglob("*.py") if p.parent.name != "shop"
             and re.search(r"^\s*(from|import) .*\bshop\b", p.read_text("utf-8"), re.M)}
    assert users == {"db.py", "main.py", "jobs/retention.py", "jobs/scheduler.py", "routers/admin.py", "routers/webhook.py", "services/preflight.py"}


async def test_its_page_is_for_admins_only_and_the_shops_key_does_not_open_it():
    async with client() as c:
        for path in ("/admin/api/shop", "/admin/api/shop/messages"):
            assert (await c.get(path)).status_code == 401
            assert (await c.get(path, headers=H)).status_code == 401


async def test_its_page_shows_the_connection_templates_and_messages():
    sent, waiting = await sent_message(), await hand_in(phone="918888888888")
    async with client() as c:
        async def get(path):
            r = await c.get("/admin/api/shop" + path, headers={"X-Admin-Key": "test-admin"})
            assert r.status_code == 200, r.text
            return r.json()
        top = await get("")
        assert (top["connected"], top["audience"], top["wati"], top["week"]) == (True, "everyone", True, {"sent": 1, "queued": 1})
        assert top["templates"] and all(t["name"].startswith("mini_") for t in top["templates"])
        assert KEY not in json.dumps(top)
        assert {m["id"] for m in (await get("/messages"))["items"]} == {sent, waiting}
        assert [m["id"] for m in (await get("/messages?state=queued"))["items"]] == [waiting]
        assert [m["id"] for m in (await get("/messages?phone=%2B91 88888 88888"))["items"]] == [waiting]
        two = await get("/messages?page=2&page_size=1")
        assert (two["total"], len(two["items"])) == (2, 1)
        assert (await c.get("/admin/api/shop/messages?state=nonsense", headers={"X-Admin-Key": "test-admin"})).status_code == 422
