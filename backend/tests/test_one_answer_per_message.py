"""One customer message gets ONE answer - never the bot's and a workflow's at the same time.

Seen on the test site (7 Dec): a new number sent "hii". WATI reported it twice in the same second -
as "newContactMessageReceived" (no text) and as "message" ("hii"). The extra event reached the
order-status bot, which sent its greeting and language question; "hii" started the published
workflow, which sent its own welcome. The customer got both.
"""
from __future__ import annotations

import uuid

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.config import get_settings
from app.db import session_scope
from app.jobs import queue_worker
from app.main import app
from app.models import MessageLog
from app.services.wati import wati
from tests.test_workflow_runtime import _clean, doc_of, en, publish  # noqa: F401 - _clean is an autouse fixture

pytestmark = pytest.mark.asyncio

HOOK = "/webhook/wati?token=test-hook"
TESTER = "919999999999"   # a test number, not on the customer list


def welcome() -> dict:
    return doc_of(
        [{"id": "hi", "type": "message", "text": en("Welcome to Pouchwale!")},
         {"id": "ask", "type": "question", "text": en("What would you like to do?"), "store": "want",
          "input": {"kind": "text"}},
         {"id": "end", "type": "end", "text": en("Thank you.")}],
        [("hi", "next", "ask"), ("ask", "next", "end")], "hi", triggers={"keywords": ["hii"]})


async def post(payload: dict) -> dict:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.post(HOOK, json=payload)
    assert r.status_code == 200, r.text
    return r.json()


async def drain() -> None:
    while (item := await queue_worker._claim()) is not None:
        await queue_worker._process(item)


def to(phone: str) -> list[str]:
    return [m["text"] for m in wati.outbox if m["phone"] == phone and not m.get("blocked")]


@pytest.fixture
def tester(monkeypatch):
    monkeypatch.setattr(get_settings(), "workflow_test_numbers", TESTER)
    wati.outbox.clear()


async def test_a_new_contacts_first_message_reported_twice_is_answered_once(tester):
    await publish("Welcome", welcome(), for_everyone=False)  # published: reaches the test numbers only
    wamid = f"wamid.{uuid.uuid4().hex}"
    # what WATI sent, in the order it sent it
    extra = await post({"id": uuid.uuid4().hex[:24], "eventType": "newContactMessageReceived", "waId": TESTER,
                        "senderName": "Tester", "type": "text", "text": None})
    real = await post({"id": uuid.uuid4().hex[:24], "whatsappMessageId": wamid, "eventType": "message",
                       "waId": TESTER, "senderName": "Tester", "type": "text", "text": "hii", "owner": False})
    assert extra["status"] == "ignored" and "empty" in extra["reason"]
    assert real["status"] == "queued"
    await drain()
    sent = to(TESTER)
    assert sent == ["Welcome to Pouchwale!", "What would you like to do?"], sent  # the workflow only - no bot greeting
    async with session_scope() as db:
        inbound = (await db.execute(select(MessageLog).where(MessageLog.phone_e164 == TESTER,
                                                             MessageLog.direction == "in"))).scalars().all()
    assert [m.outcome for m in inbound] == ["workflow"]


async def test_the_same_message_reported_under_two_ids_is_answered_once(tester):
    wamid = f"wamid.{uuid.uuid4().hex}"
    base = {"eventType": "message", "waId": TESTER, "type": "text", "text": "hi", "whatsappMessageId": wamid}
    assert (await post({**base, "id": "first-id"}))["status"] == "queued"
    assert (await post({**base, "id": "second-id"}))["status"] == "duplicate"
    await drain()
    assert len(to(TESTER)) == 1  # a number not on the list: the one new-number welcome, once


@pytest.fixture
def no_hold(monkeypatch):
    """The new-contact report waits 6 s for its twin; the tests do not."""
    from datetime import timedelta

    from app.routers import webhook

    monkeypatch.setattr(webhook, "NEW_CONTACT_HOLD", timedelta(0))


async def test_a_new_contact_report_with_text_under_another_id_is_dropped(tester, no_hold):
    """The same, when the new-contact report does carry the text: it waits, sees that "message"
    brought that number's message too, and is dropped - one answer."""
    await publish("Welcome", welcome(), for_everyone=False)
    extra = await post({"id": uuid.uuid4().hex[:24], "eventType": "newContactMessageReceived", "waId": TESTER,
                        "type": "text", "text": "hii"})
    real = await post({"id": uuid.uuid4().hex[:24], "whatsappMessageId": f"wamid.{uuid.uuid4().hex}",
                       "eventType": "message", "waId": TESTER, "type": "text", "text": "hii"})
    assert extra["status"] == real["status"] == "queued"
    await drain()
    assert to(TESTER) == ["Welcome to Pouchwale!", "What would you like to do?"]
    async with session_scope() as db:
        outcomes = sorted(m.outcome for m in (await db.execute(select(MessageLog).where(
            MessageLog.phone_e164 == TESTER, MessageLog.direction == "in"))).scalars())
    assert outcomes == ["duplicate", "workflow"]


async def test_a_new_contact_report_on_its_own_is_answered_after_the_wait(tester, monkeypatch):
    """Some accounts send only the new-contact event for a first-timer: it must still be answered."""
    from datetime import timedelta

    from app.models import InboundQueue, utcnow
    from app.routers import webhook

    r = await post({"id": uuid.uuid4().hex[:24], "eventType": "newContactMessageReceived", "waId": TESTER,
                    "type": "text", "text": "hi"})
    assert r["status"] == "queued"
    await drain()
    assert to(TESTER) == []  # still waiting for a twin
    async with session_scope() as db:
        item = await db.get(InboundQueue, r["queue_id"])
        item.hold_until = utcnow() - timedelta(seconds=1)  # the wait is over
    await drain()
    assert len(to(TESTER)) == 1


@pytest.mark.parametrize("payload, why", [
    ({"eventType": "ticketResolved", "text": "hi"}, "ticketResolved"),
    ({"eventType": "message", "type": "reaction", "text": "👍"}, "reaction"),
    ({"eventType": "message", "type": "text", "text": "   "}, "empty"),
])
async def test_things_that_are_not_a_message_get_no_answer(tester, payload, why):
    r = await post({"id": uuid.uuid4().hex, "waId": TESTER, **payload})
    assert r["status"] == "ignored" and why in r["reason"]
    await drain()
    assert to(TESTER) == []


async def test_a_message_without_an_event_type_is_still_answered(tester):
    """The simulator and older WATI payloads carry no eventType: still a customer message."""
    r = await post({"id": uuid.uuid4().hex, "waId": TESTER, "type": "text", "text": "hi"})
    assert r["status"] == "queued"
    await drain()
    assert to(TESTER)
