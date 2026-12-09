"""Order-status chat with PPC-shaped data: status wording, a wrong SO, the first message kept,
numbers typed with spaces, one item listed twice, and item descriptions."""
from __future__ import annotations

import json

import pytest
from sqlalchemy import delete

from app.db import session_scope
from app.models import Customer, OrderCache, Session, utcnow
from app.services import status_names
from app.services.intent import regex_parse
from tests.flow import L, SHREE, open_menu, send, tap, titles

ME = "917777777777"  # an obvious test double, never a real customer
NAME = "Wording Test Co"
SOS = ("77100", "77200", "77300")


@pytest.mark.parametrize("raw,key,shown", [
    ("QUEUED|2026-11-24T05:02:34.498Z|2026-12-02T04:55:45.547Z", "QUEUED", "Queued"),
    ("DONE|Slitting", "DONE|Slitting", "Done - Slitting"),
    ("PRINTING_DONE_M|2026-12-01T10:00:00.000Z|2026-12-02T10:00:00.000Z", "PRINTING_DONE_M", "Printing done m"),
    ("WAITING", "WAITING", "Waiting"),
    ("", "", ""),
])
def test_status_key_drops_dates(raw, key, shown):
    assert status_names.status_key(raw) == key
    assert status_names.display(raw).lower() == shown.lower()


@pytest.fixture
async def wording():
    await status_names.save({"QUEUED": {"en": "In queue for production", "hi": "उत्पादन की कतार में"},
                             "DONE": {"en": "In production"}, "DONE|Pouching": {"en": "Pouching done"}})
    yield
    await status_names.save({})


def test_wording_in_each_language_with_fallbacks(wording):
    q = "QUEUED|2026-11-24T05:02:34.498Z|2026-12-02T04:55:45.547Z"
    assert status_names.display(q, "en") == "In queue for production"
    assert status_names.display(q, "hi") == "उत्पादन की कतार में"
    assert status_names.display(q, "gu") == "In queue for production"  # no Gujarati yet: English
    assert status_names.display("DONE|Pouching") == "Pouching done"  # its own wording
    assert status_names.display("DONE|Slitting") == "In production"  # falls back to DONE


@pytest.mark.parametrize("text,so,bare", [
    ("34 300", None, ["34300"]), ("34-300", None, ["34300"]), ("s.o. 34 300", "34300", []),
    ("SO-34300", "34300", []), ("34300 34301", None, ["34300", "34301"]),
])
def test_numbers_typed_with_a_space_or_dash(text, so, bare):
    p = regex_parse(text)
    assert p.so_no == so and p.bare_codes == bare


@pytest.fixture
async def ppc(clean_sessions, wording):
    def line(so, fg, status, desc=""):
        return OrderCache(so_no=so, fg_item_code=fg, customer_name=NAME, real_status=status, fetched_at=utcnow(),
                          extra=json.dumps({"fg_des": desc}) if desc else None)
    async with session_scope() as db:
        db.add_all([
            line("77100", "FGSL4102", "QUEUED|2026-11-24T05:02:34.498Z|2026-12-02T04:55:45.547Z"),
            line("77200", "FGPO7709", "DONE|Pouching"), line("77200", "FGPO7709", "HOLD"),
            line("77300", "FGPO5445", "WAITING", "Pouch 250g Front"), line("77300", "FGLA16651", "DONE|Slitting", "Label 250g"),
        ])
        await db.merge(Customer(phone_e164=ME, customer_name=NAME, imported_at=utcnow()))
    yield
    async with session_scope() as db:
        await db.execute(delete(OrderCache).where(OrderCache.so_no.in_(SOS)))
        await db.execute(delete(Customer).where(Customer.phone_e164 == ME))
        await db.execute(delete(Session).where(Session.phone_e164 == ME))  # the number is shared with other tests


@pytest.mark.asyncio
async def test_customer_reads_the_wording_not_the_raw_value(ppc):
    await open_menu(ME)
    r = await send(ME, "77100")
    assert r.outcome == "status_delivered"
    assert "In queue for production" in r.reply_text and "2026-11-24" not in r.reply_text


@pytest.mark.asyncio
async def test_one_item_listed_twice_answers_at_once_with_both_statuses(ppc):
    await open_menu(ME)
    r = await send(ME, "77200")
    assert r.outcome == "status_delivered", r.outcome  # not "SO has 1 items, pick the item"
    assert "Pouching done" in r.reply_text and "Hold" in r.reply_text


@pytest.mark.asyncio
async def test_items_show_their_description(ppc):
    await open_menu(ME)
    r = await send(ME, "77300")
    assert r.outcome == "ask_fg" and r.options["kind"] == "list"
    rows = {i["title"]: i["description"] for i in r.options["items"]}
    assert rows == {"FGPO5445": "Pouch 250g Front", "FGLA16651": "Label 250g"}
    r = await tap(ME, "FGPO5445")
    assert "FGPO5445 (Pouch 250g Front)" in r.reply_text


@pytest.mark.asyncio
async def test_someone_elses_so_is_not_found_and_the_chat_goes_on(ppc):
    await open_menu(ME)
    r = await send(ME, "45231")  # Shree's order
    assert r.outcome == "mismatch"
    assert "could not verify" not in r.reply_text.lower() and "45231" not in r.reply_text
    assert L("my_orders", "en") in titles(r)
    r = await send(ME, "77100")  # still talking: the next try just works
    assert r.outcome == "status_delivered"
    assert (await send(SHREE, "hi")).outcome == "ask_language"  # Shree's chat untouched


@pytest.mark.asyncio
@pytest.mark.parametrize("first", ["77100", "status of SO 77100", "77 100"])
async def test_order_in_the_first_message_is_answered_after_the_language(ppc, first):
    r = await send(ME, first)
    assert r.outcome == "ask_language"
    r = await tap(ME, "English")
    assert r.outcome == "status_delivered", r.outcome
    assert "SO 77100" in r.reply_text


@pytest.mark.asyncio
async def test_order_status_as_first_message_opens_the_order_list(ppc):
    await send(ME, "order status")
    r = await tap(ME, "हिंदी")
    assert r.outcome == "ask_so"
    assert "SO 77300" in titles(r)


@pytest.mark.asyncio
async def test_plain_hello_still_gets_the_menu(ppc):
    await send(ME, "hello")
    assert (await tap(ME, "English")).outcome == "menu"
