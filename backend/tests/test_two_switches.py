"""The two switches in the top bar: the Bot (order-status bot) and the Workflow bot.

Bot off + Workflow bot on is "workflows only": the order-status bot never reaches a customer - not
for a voice note, not for an empty message, not when a workflow breaks.
"""
from __future__ import annotations

import json

import pytest

from app.config import get_settings
from app.db import session_scope
from app.models import AppSetting
from app.services import bot_mode
from app.services.workflow import engine, runtime
from tests.flow import SHREE, send, tap, titles
from tests.test_main_workflow import MENU, TOP_CUSTOMER, main, main_doc  # noqa: F401 - main is a fixture
from tests.test_workflow_runtime import _clean, publish  # noqa: F401 - _clean is an autouse fixture

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
async def _switches_back():
    yield
    bot_mode._reset_for_tests()
    async with session_scope() as db:
        row = await db.get(AppSetting, bot_mode.KEY)
        if row is not None:
            await db.delete(row)


async def bot_off():
    await bot_mode.set_mode("offline", "test", target="bot")


async def test_bot_off_leaves_only_the_main_workflow_answering(main):
    await bot_off()
    st = bot_mode.state()
    assert st["bot"] == "offline" and st["workflows"] == "live" and st["mode"] == "live"
    first = await send(SHREE, "hi")
    assert first.outcome == "workflow" and first.replies[-1] == "Please choose your language."
    menu = await tap(SHREE, "English")
    assert titles(menu) == TOP_CUSTOMER


async def test_bot_off_a_voice_note_opens_the_main_workflow_not_the_bot(main):
    await bot_off()
    r = await send(SHREE, audio=True)                      # no speech-to-text in tests: nothing to read
    assert r.outcome == "workflow", (r.outcome, r.replies)
    assert r.replies[-1] == "Please choose your language."
    await tap(SHREE, "English")
    again = await send(SHREE, audio=True)                  # at the menu: the menu again
    assert again.outcome == "workflow" and again.replies[-1] == MENU


async def test_bot_off_a_broken_workflow_gets_one_line_not_the_bot(main, monkeypatch):
    await bot_off()

    async def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "start", broken)
    r = await send(SHREE, "hi")
    assert r.outcome == "workflow_failed"
    assert r.replies == [runtime.FAILED_TEXT["en"]]


async def test_bot_off_with_no_main_workflow_sends_only_the_team_will_reply_note(monkeypatch):
    monkeypatch.setattr(get_settings(), "offline_reply", "send")
    await bot_off()
    r = await send(SHREE, "hi")                            # nothing live: no workflow, and no bot
    assert r.outcome == "bot_offline"
    assert r.replies and "team" in r.replies[0].lower()
    second = await send(SHREE, "hello?")
    assert second.outcome == "bot_offline" and not second.replies   # the note goes once


async def test_workflow_bot_off_gives_customers_the_bot_but_test_numbers_keep_workflows(main, monkeypatch):
    await bot_mode.set_mode("offline", "test", target="workflows")
    assert bot_mode.state()["workflows"] == "offline" and bot_mode.state()["bot"] == "live"
    r = await send(SHREE, "hi")
    assert not r.outcome.startswith("workflow")            # the order-status bot answered
    monkeypatch.setattr(get_settings(), "workflow_test_numbers", SHREE)
    from app.models import Session
    async with session_scope() as db:                      # start the test number afresh
        s = await db.get(Session, SHREE)
        if s is not None:
            await db.delete(s)
    t = await send(SHREE, "menu")
    assert t.outcome.startswith("workflow")


async def test_both_off_is_the_old_offline_and_one_back_on_leaves_the_other_off():
    await bot_mode.set_mode("offline", "test", target="bot")
    await bot_mode.set_mode("offline", "test", target="workflows")
    st = bot_mode.state()
    assert st["mode"] == "offline" and not bot_mode.may_answer("919999999999")
    await bot_mode.set_mode("live", "test", target="workflows")
    st = bot_mode.state()
    assert st["mode"] == "live" and st["workflows"] == "live" and st["bot"] == "offline"
    # the old master switch still sets both
    await bot_mode.set_mode("offline", "test")
    assert bot_mode.state()["bot"] == "offline" and bot_mode.state()["workflows"] == "offline"
    await bot_mode.set_mode("live", "test")
    assert bot_mode.state()["bot"] == "live" and bot_mode.state()["workflows"] == "live"


async def test_a_switch_saved_before_there_were_two_loads_as_both():
    async with session_scope() as db:
        db.add(AppSetting(key=bot_mode.KEY, value=json.dumps({"mode": "offline", "changed_at": None,
                                                              "changed_by": "old", "reason": None}),
                          is_secret=False))
    bot_mode._state.pop("bot", None)
    bot_mode._state.pop("workflows", None)
    bot_mode._state.update({"bot": "live", "workflows": "live"})
    await bot_mode.load()
    st = bot_mode.state()
    assert st["mode"] == "offline" and st["bot"] == "offline" and st["workflows"] == "offline"
