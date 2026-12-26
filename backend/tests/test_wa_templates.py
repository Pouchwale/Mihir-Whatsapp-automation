"""Meta-approved WhatsApp templates: creating them, listing their approval state, deleting them.

The payload shapes here are asserted against what docs.wati.io documents, not against what this
project finds convenient - a field invented here would pass its own tests and be refused by Meta.
"""
from __future__ import annotations

import json

import pytest
import respx
from httpx import ASGITransport, AsyncClient, Response

from app import config
from app.config import get_settings
from app.main import app
from app.services.wati import wati

H = {"X-Admin-Key": "test-admin"}
BASE = "https://live-mt-server.wati.io/tenant123"
CREATE = f"{BASE}/api/v1/whatsapp-templates"
LIST = f"{BASE}/api/ext/v3/messagetemplates"


@pytest.fixture(autouse=True)
def fresh_catalogue():
    """The template list is cached for a minute; every test starts from WATI again."""
    from app.services import wa_send

    wa_send._cache.update(at=0.0, data=None)
    yield
    wa_send._cache.update(at=0.0, data=None)


@pytest.fixture
def live_wati():
    saved = config.overrides()
    config.apply_overrides({**saved, "wati_base_url": BASE, "wati_token": "tok123",
                            "wati_dry_run": False, "wati_api_version": "v1"})
    assert get_settings().wati_mocked is False
    yield
    config.apply_overrides(saved)


async def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


# ---------------- pure payload shape ----------------
def test_the_create_payload_matches_what_wati_documents():
    p = wati.template_payload("order_ready", "en", "Hi {{name}}, order {{so}} is ready.",
                              category="UTILITY", header="Order update", footer="Gujarat Printpack",
                              buttons=[{"type": "quick_reply", "text": "Thanks"}],
                              samples={"name": "Rajesh", "so": "45231"})
    assert p["type"] == "template"
    assert p["category"] == "UTILITY" and p["subCategory"] == "STANDARD"
    assert p["elementName"] == "order_ready" and p["language"] == "en"
    assert p["header"] == {"type": "TEXT", "text": "Order update"}
    assert p["buttonsType"] == "quick_reply"
    assert p["buttons"] == [{"type": "quick_reply", "parameter": {"text": "Thanks"}}]
    assert p["creationMethod"] == 0
    # Meta reviews the template with the examples filled in; an empty one reads as "{{name}}".
    assert p["customParams"] == [{"paramName": "name", "paramValue": "Rajesh"},
                                 {"paramName": "so", "paramValue": "45231"}]


def test_a_template_with_no_buttons_says_so_explicitly():
    assert wati.template_payload("x", "en", "body")["buttonsType"] == "NONE"


def test_link_and_call_buttons_get_the_fields_wati_needs():
    """WATI splits buttons into three kinds with different required fields; a link button with no
    url looks fine and does nothing."""
    p = wati.template_payload("x", "en", "body", buttons=[
        {"type": "url", "text": "Track", "url": "https://gpppl.example/track"},
        {"type": "call", "text": "Call us", "phone": "919876543210"}])
    assert p["buttonsType"] == "call_to_action"
    assert p["buttons"][0] == {"type": "url", "parameter": {
        "text": "Track", "url": "https://gpppl.example/track", "phoneNumber": "", "urlType": "static"}}
    assert p["buttons"][1] == {"type": "call", "parameter": {
        "text": "Call us", "phoneNumber": "919876543210", "url": "", "urlType": "none"}}


def test_mixing_button_kinds_is_declared_as_such():
    p = wati.template_payload("x", "en", "b", buttons=[
        {"type": "quick_reply", "text": "Yes"}, {"type": "url", "text": "Open", "url": "https://x.example"}])
    assert p["buttonsType"] == "quick_reply_and_call_to_action"


def test_a_media_header_carries_its_link():
    p = wati.template_payload("x", "en", "b", header={"type": "IMAGE", "link": "https://x.example/a.jpg"})
    assert p["header"]["type"] == "IMAGE" and p["header"]["link"] == "https://x.example/a.jpg"
    # a media header with no file is dropped rather than sent half-formed
    assert "header" not in wati.template_payload("x", "en", "b", header={"type": "IMAGE"})


def test_meta_variables_use_double_braces():
    """The bot's own messages use {name}; Meta uses {{name}}. Confusing the two is easy and silent."""
    assert wati.template_variables("Hi {{name}}, order {{so}} is {{status}}.") == ["name", "so", "status"]
    assert wati.template_variables("Hi {name}") == []


# ---------------- over the wire ----------------
@pytest.mark.asyncio
async def test_creating_a_template_posts_the_documented_shape(live_wati):
    async with await client() as c:
        with respx.mock() as mock:
            route = mock.post(CREATE).mock(return_value=Response(200, json={
                "ok": True, "result": {"newStatus": "PENDING", "waTemplateId": None, "feedback": ""}}))
            r = await c.post("/admin/api/wa-templates", headers=H, json={
                "name": "order_ready", "language": "en", "body": "Hi {{name}}, order {{so}} is ready.",
                "category": "UTILITY", "samples": {"name": "Rajesh", "so": "45231"}})
    assert r.json()["ok"] is True
    assert "Meta" in r.json()["detail"]  # the owner is told approval is not ours to give
    sent = json.loads(route.calls.last.request.content)
    assert sent["elementName"] == "order_ready" and sent["body"].startswith("Hi {{name}}")


@pytest.mark.asyncio
async def test_listing_shows_the_approval_state(live_wati):
    async with await client() as c:
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [
                {"id": "1", "name": "order_ready", "status": "APPROVED", "quality": "GREEN",
                 "category": "UTILITY", "language_option": {"key": "en_US"}, "body": "Hi {{name}}"},
                {"id": "2", "name": "promo", "status": "REJECTED", "category": "MARKETING",
                 "body": "Buy now", "feedback": "Too promotional"}]}))
            r = (await c.get("/admin/api/wa-templates", headers=H)).json()
    assert r["ok"] is True
    approved, rejected = r["templates"]
    assert approved["status"] == "APPROVED" and approved["quality"] == "GREEN"
    assert approved["language"] == "en_US"
    assert rejected["status"] == "REJECTED" and rejected["feedback"] == "Too promotional"


@pytest.mark.asyncio
async def test_a_wati_failure_is_reported_not_raised(live_wati):
    """The page must still render and say why, rather than showing a 500."""
    async with await client() as c:
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(403, text="Forbidden"))
            r = (await c.get("/admin/api/wa-templates", headers=H)).json()
    assert r["ok"] is False and r["templates"] == []
    assert "403" in r["detail"]


@pytest.mark.asyncio
async def test_deleting_without_a_waba_id_explains_what_is_missing(live_wati, monkeypatch):
    monkeypatch.setattr(get_settings(), "wati_waba_id", "")
    async with await client() as c:
        r = await c.delete("/admin/api/wa-templates/order_ready", headers=H)
    assert r.status_code == 400
    assert "WABA id" in r.json()["detail"]


@pytest.mark.asyncio
async def test_deleting_uses_the_documented_path(live_wati, monkeypatch):
    monkeypatch.setattr(get_settings(), "wati_waba_id", "waba-99")
    async with await client() as c:
        with respx.mock() as mock:
            route = mock.delete(f"{CREATE}/waba-99/order_ready").mock(return_value=Response(200, json={"ok": True}))
            r = await c.delete("/admin/api/wa-templates/order_ready", headers=H)
    assert r.status_code == 200 and route.call_count == 1


# ---------------- what we refuse before troubling Meta ----------------
@pytest.mark.asyncio
@pytest.mark.parametrize("body,expect", [
    ({"name": "Order Ready", "body": "hi"}, "not a usable template name"),
    ({"name": "ok_name", "body": ""}, "needs some text"),
    ({"name": "ok_name", "body": "hi", "category": "SOMETHING"}, "Category must be"),
    ({"name": "ok_name", "body": "Hi {name}"}, "double braces"),
    ({"name": "ok_name", "body": "hi", "buttons": [{"type": "quick_reply", "text": t} for t in "abcd"]},
     "at most 3"),
    ({"name": "ok_name", "body": "hi", "buttons": [{"type": "url", "text": "Go"}]}, "no address"),
    ({"name": "ok_name", "body": "hi", "buttons": [{"type": "call", "text": "Ring"}]}, "no phone number"),
    ({"name": "ok_name", "body": "hi", "header": {"type": "IMAGE"}}, "needs a public link"),
    ({"name": "ok_name", "body": "Hi {{name}}"}, "Give an example value"),
    ({"name": "ok_name", "body": "hi", "language": "klingon"}, "not a language code"),
])
async def test_obvious_mistakes_are_caught_before_sending(live_wati, body, expect):
    async with await client() as c:
        with respx.mock(assert_all_called=False) as mock:
            route = mock.post(CREATE).mock(return_value=Response(200, json={"ok": True}))
            r = (await c.post("/admin/api/wa-templates", headers=H,
                              json={"language": "en", **body})).json()
    assert r["ok"] is False and expect in r["detail"]
    assert route.call_count == 0, "a mistake we can see must not be sent to Meta"


@pytest.mark.asyncio
async def test_simulation_mode_shows_examples_and_says_so():
    async with await client() as c:
        r = (await c.get("/admin/api/wa-templates", headers=H)).json()
    assert r["ok"] is True and r["simulated"] is True and "EXAMPLE" in r["detail"]
    assert {t["name"] for t in r["templates"]} == {"order_update", "payment_reminder", "order_status_update", "order_status_digest", "order_updates_ready"}


@pytest.mark.asyncio
async def test_preview_lists_the_values_a_send_will_need():
    async with await client() as c:
        r = (await c.post("/admin/api/wa-templates/preview", headers=H,
                          json={"name": "x", "body": "Hi {{name}}, your order {{so}} is ready.",
                                "samples": {"name": "Rajesh", "so": "45231"}})).json()
    assert r["variables"] == ["name", "so"]
    # the owner sees the message as Meta will read it, not as a row of placeholders
    assert r["preview"] == "Hi Rajesh, your order 45231 is ready."


@pytest.mark.asyncio
async def test_the_admin_key_is_required():
    async with await client() as c:
        assert (await c.get("/admin/api/wa-templates")).status_code == 401


# ---------------- using the approved templates ----------------
V1_LIST = f"{BASE}/api/v1/getMessageTemplates"


def test_a_v1_template_is_read_with_its_values_header_and_buttons():
    from app.services.wa_send import summarise

    t = summarise({"id": "a1", "elementName": "dispatch_note", "status": "APPROVED", "category": "UTILITY",
                   "language": {"key": "English", "value": "en", "text": "English"},
                   "body": "Hi {{name}}, order {{so}} left today.",
                   "customParams": [{"paramName": "name", "paramValue": "Raj"}, {"paramName": "so", "paramValue": "1"}],
                   "header": {"typeString": "text", "text": "Dispatched"}, "footer": "PouchWale",
                   "buttons": [{"type": "url", "parameter": {"text": "Track", "url": "https://x.example"}}]})
    assert t["name"] == "dispatch_note" and t["language"] == "en"
    assert t["variables"] == ["name", "so"]
    assert t["header"] == {"type": "TEXT", "text": "Dispatched", "link": ""}
    assert t["buttons"] == [{"type": "url", "text": "Track", "url": "https://x.example", "phone": ""}]


@pytest.mark.asyncio
async def test_an_account_that_only_answers_v1_still_lists_its_templates(live_wati):
    async with await client() as c:
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(404, text="Not found"))
            mock.get(url__startswith=V1_LIST).mock(return_value=Response(200, json={
                "result": "success", "messageTemplates": [
                    {"id": "1", "elementName": "order_ready", "status": "APPROVED", "body": "Hi {{name}}"},
                    {"id": "2", "elementName": "old_promo", "status": "REJECTED", "body": "Sale"}]}))
            r = (await c.get("/admin/api/wa-templates/approved", headers=H)).json()
    assert r["ok"] is True
    assert [t["name"] for t in r["templates"]] == ["order_ready"], "only approved ones are offered"


@pytest.mark.asyncio
async def test_sending_one_template_fills_the_values_and_logs_it(live_wati):
    async with await client() as c:
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [
                {"id": "1", "name": "order_ready", "status": "APPROVED", "body": "Hi {{name}}, {{so}} is ready."}]}))
            send = mock.post(url__startswith=f"{BASE}/api/v1/sendTemplateMessage").mock(
                return_value=Response(200, json={"result": True}))
            r = await c.post("/admin/api/wa-templates/send", headers=H, json={
                "phone": "9876543210", "name": "order_ready", "params": {"name": "{customer_name}", "so": "45231"}})
    assert r.status_code == 200, r.text
    sent = json.loads(send.calls[0].request.content)
    assert send.calls[0].request.url.params["whatsappNumber"] == "919876543210"
    assert sent["template_name"] == "order_ready"
    # an unknown number has no customer record, so {customer_name} becomes empty - and "so" is kept
    assert {"name": "so", "value": "45231"} in sent["parameters"]


@pytest.mark.asyncio
async def test_a_template_is_not_sent_with_a_value_missing(live_wati):
    async with await client() as c:
        with respx.mock(assert_all_called=False) as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [
                {"id": "1", "name": "order_ready", "status": "APPROVED", "body": "Hi {{name}}"}]}))
            send = mock.post(url__startswith=f"{BASE}/api/v1/sendTemplateMessage")
            r = await c.post("/admin/api/wa-templates/send", headers=H,
                             json={"phone": "9876543210", "name": "order_ready", "params": {}})
    assert r.status_code == 400 and "{{name}}" in r.json()["detail"]
    assert send.call_count == 0


@pytest.mark.asyncio
async def test_only_approved_templates_can_be_sent(live_wati):
    async with await client() as c:
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [
                {"id": "2", "name": "promo", "status": "PENDING", "body": "Sale"}]}))
            r = await c.post("/admin/api/wa-templates/send", headers=H,
                             json={"phone": "9876543210", "name": "promo", "params": {}})
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_an_offline_broadcast_reaches_test_numbers_only(monkeypatch):
    """Simulated WATI: the broadcast runs for real, and the offline switch is what is checked."""
    import asyncio

    from app.services import bot_mode, wa_send

    monkeypatch.setattr(wa_send, "GAP_SECONDS", 0)
    monkeypatch.setitem(bot_mode._state, "mode", "offline")
    monkeypatch.setattr(get_settings(), "workflow_test_numbers", "919999999999")
    async with await client() as c:
        r = await c.post("/admin/api/wa-templates/broadcasts", headers=H, json={
            "name": "order_update", "params": {"name": "Sir", "order_no": "{phone}", "status": "ready"},
            "phones": ["9999999999", "8888888888", "not a number"]})
        assert r.status_code == 200, r.text
        bid = r.json()["id"]
        for _ in range(100):
            d = (await c.get(f"/admin/api/wa-templates/broadcasts/{bid}", headers=H)).json()
            if d["status"] != "running":
                break
            await asyncio.sleep(0.05)
    assert d["status"] == "done" and d["total"] == 3
    states = {x["phone"]: x["state"] for x in d["results"]}
    assert states["919999999999"] == "sent"
    assert states["918888888888"] == "skipped"
    assert states["not a number"] == "failed"


@pytest.mark.asyncio
async def test_a_customer_detail_that_is_empty_is_not_sent_blank():
    """{customer_name} for a number that is not a customer would read "Hi , ..." - refuse it, and say why."""
    from app.db import session_scope
    from app.services import wa_send

    tpl = wa_send.summarise(wa_send.EXAMPLES[0])
    async with session_scope() as db:
        r = await wa_send.send(db, "9999900077", tpl, {"name": "{customer_name}", "order_no": "1", "status": "x"},
                               broadcast="t", by_person=True)
    assert r["state"] == "failed" and "no customer name" in r["error"]


# ---------------- filling values from a customer's own order ----------------
NUMBERED = {"id": "9", "name": "status_update", "status": "APPROVED",
            "body": "Dear {{1}}, item {{2}} ({{3}}) is now {{4}}.",
            "customParams": [{"paramName": "name"}, {"paramName": "ItemCode"},
                             {"paramName": "ItemDescription"}, {"paramName": "OrderStatus"}]}
PICKED = {"1": "{customer_name}", "2": "{fg_item_code}", "3": "{fg_description}", "4": "{real_status}"}


def test_wati_names_for_numbered_values_are_labels_not_extra_values():
    from app.services.wa_send import summarise

    t = summarise(NUMBERED)
    assert t["variables"] == ["1", "2", "3", "4"]
    assert t["labels"] == {"1": "name", "2": "ItemCode", "3": "ItemDescription", "4": "OrderStatus"}


async def _order_of(phone: str):
    from app.db import session_scope
    from app.services import verify

    async with session_scope() as db:
        rows = await verify.customer_orders(db, await verify.find_customer(db, phone))
        return rows[0]


@pytest.mark.asyncio
async def test_a_template_is_filled_from_the_chosen_order(live_wati):
    from tests.flow import CUSTOMER_NAME, MEHTA

    row = await _order_of(MEHTA)
    async with await client() as c:
        mine = (await c.get(f"/admin/api/wa-templates/orders?phone={MEHTA[2:]}", headers=H)).json()
        assert mine["customer"]["name"] == CUSTOMER_NAME[MEHTA] and len(mine["orders"]) == 3
        fields = (await c.get("/admin/api/wa-templates/fields", headers=H)).json()
        assert {"real_status", "fg_item_code", "so_no"} <= {f["key"] for f in fields["order"]}
        with respx.mock() as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [NUMBERED]}))
            send = mock.post(url__startswith=f"{BASE}/api/v1/sendTemplateMessage").mock(
                return_value=Response(200, json={"result": True}))
            r = await c.post("/admin/api/wa-templates/send", headers=H, json={
                "phone": MEHTA, "name": "status_update", "params": PICKED, "order_id": row.id})
    assert r.status_code == 200, r.text
    assert f"SO {row.so_no}" in r.json()["detail"]
    sent = {p["name"]: p["value"] for p in json.loads(send.calls[0].request.content)["parameters"]}
    assert sent["1"] == sent["name"] == CUSTOMER_NAME[MEHTA]
    assert sent["2"] == sent["ItemCode"] == row.fg_item_code
    assert sent["4"] == sent["OrderStatus"] == row.real_status


@pytest.mark.asyncio
async def test_order_details_need_an_order_of_that_very_customer(live_wati):
    from tests.flow import MEHTA, SHREE

    someone_elses = await _order_of(SHREE)
    async with await client() as c:
        with respx.mock(assert_all_called=False) as mock:
            mock.get(url__startswith=LIST).mock(return_value=Response(200, json={"result": [NUMBERED]}))
            send = mock.post(url__startswith=f"{BASE}/api/v1/sendTemplateMessage")
            r = await c.post("/admin/api/wa-templates/send", headers=H, json={
                "phone": MEHTA, "name": "status_update", "params": PICKED, "order_id": someone_elses.id})
            assert r.status_code == 400 and "not this number's order" in r.json()["detail"]
            r = await c.post("/admin/api/wa-templates/send", headers=H, json={
                "phone": MEHTA, "name": "status_update", "params": PICKED})
            assert r.status_code == 400 and "which order" in r.json()["detail"]
    assert send.call_count == 0


@pytest.mark.asyncio
async def test_a_broadcast_about_order_lines_reaches_each_lines_customer(monkeypatch):
    import asyncio

    from app.services import bot_mode, wa_send
    from tests.flow import MEHTA, SHREE

    monkeypatch.setattr(wa_send, "GAP_SECONDS", 0)
    monkeypatch.setitem(bot_mode._state, "mode", "live")
    a, b = await _order_of(MEHTA), await _order_of(SHREE)
    params = {"1": "{customer_name}", "2": "{so_no}", "3": "{real_status}"}
    async with await client() as c:
        r = await c.post("/admin/api/wa-templates/broadcasts", headers=H, json={
            "name": "payment_reminder", "params": params, "phones": [MEHTA]})
        assert r.status_code == 400, "order details without order lines are refused"
        r = await c.post("/admin/api/wa-templates/broadcasts", headers=H, json={
            "name": "payment_reminder", "params": params, "orders": [a.id, b.id]})
        assert r.status_code == 200, r.text
        bid = r.json()["id"]
        for _ in range(100):
            d = (await c.get(f"/admin/api/wa-templates/broadcasts/{bid}", headers=H)).json()
            if d["status"] != "running":
                break
            await asyncio.sleep(0.05)
    got = {(x["phone"], x.get("so_no")) for x in d["results"] if x["state"] == "sent"}
    assert (MEHTA, a.so_no) in got and (SHREE, b.so_no) in got
