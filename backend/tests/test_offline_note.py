"""Bot OFFLINE: a customer gets one short "our team will reply" note per conversation window - by
name when they are on the customer list, the new-number version when not - and nothing else."""
from __future__ import annotations

import pytest

from app.config import get_settings
from app.db import session_scope
from app.models import MessageLog
from app.services import bot_mode
from app.services.wati import wati
from sqlalchemy import select
from tests.flow import CUSTOMER_NAME, SHREE, UNKNOWN, send

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def offline(clean_sessions):
    wati.outbox.clear()
    await bot_mode.set_mode("offline", "test")
    yield
    await bot_mode.set_mode("live", "test")
    bot_mode._reset_for_tests()
    get_settings().offline_reply = "send"


def _to(phone: str) -> list[dict]:
    return [m for m in wati.outbox if m["phone"] == phone and not m.get("blocked")]


async def test_a_customer_gets_one_note_by_name_and_no_more(offline):
    r = await send(SHREE, "hi")
    assert r.outcome == "bot_offline"
    sent = _to(SHREE)
    assert len(sent) == 1 and CUSTOMER_NAME[SHREE] in sent[0]["text"] and "Our team will reply" in sent[0]["text"]
    # the same rule as the too-many-messages reply: once, not for every message
    for text in ("hello?", "45231", "anyone there"):
        assert (await send(SHREE, text)).outcome == "bot_offline"
    assert len(_to(SHREE)) == 1
    async with session_scope() as db:
        outs = (await db.execute(select(MessageLog).where(MessageLog.phone_e164 == SHREE, MessageLog.direction == "out"))).scalars().all()
    assert [m.outcome for m in outs] == ["bot_offline"]


async def test_a_new_number_gets_the_new_number_note(offline):
    await send(UNKNOWN, "hi")
    sent = _to(UNKNOWN)
    assert len(sent) == 1 and "Welcome to" in sent[0]["text"] and "Our team will reply" in sent[0]["text"]


async def test_the_note_follows_the_language_they_write_in(offline):
    await send(SHREE, "मेरा ऑर्डर कहाँ है")
    assert "हमारी टीम" in _to(SHREE)[0]["text"]


async def test_silent_sends_nothing(offline):
    get_settings().offline_reply = "silent"
    assert (await send(SHREE, "hi")).outcome == "bot_offline"
    assert _to(SHREE) == []


async def test_the_note_never_moves_the_conversation_on(offline):
    await send(SHREE, "hi")
    await bot_mode.set_mode("live", "test")
    r = await send(SHREE, "hi")  # back Live: the normal greeting and language question
    assert r.outcome == "ask_language" and len(r.replies) == 2
