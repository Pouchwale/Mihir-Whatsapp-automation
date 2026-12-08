"""Real item codes (FGPO5445, FGLA16651): 4 letters before the number. A customer with a multi-item
order taps one and gets its status - before, the code was not read and the bot asked again."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db import session_scope
from app.models import OrderCache
from app.services.intent import regex_parse
from tests.flow import L, MEHTA, open_menu, send, tap, titles

REAL = ["FGPO5445", "FGLA16651", "FGPO7988"]


@pytest.mark.parametrize("text,code", [
    ("FGPO5445", "FGPO5445"), ("fgla16651", "FGLA16651"), ("item FGLA16651", "FGLA16651"),
    ("status of FGPO7988 please", "FGPO7988"), ("FG-2001", "FG-2001"),
])
def test_real_item_codes_are_read(text, code):
    p = regex_parse(text)
    assert p.intent == "check_status" and p.fg_code == code


def test_so_and_words_are_unchanged():
    assert regex_parse("SO 45231").so_no == "45231"
    assert regex_parse("45231").bare_codes == ["45231"]
    assert regex_parse("number").intent == "other"


@pytest.fixture
async def real_codes(clean_sessions):
    """Mehta's three-item SO 45240, with item codes shaped like the real ones."""
    async with session_scope() as db:
        rows = (await db.execute(select(OrderCache).where(OrderCache.so_no == "45240").order_by(OrderCache.id))).scalars().all()
        before = [(r.id, r.fg_item_code) for r in rows]
        for r, code in zip(rows, REAL):
            r.fg_item_code = code
    yield
    async with session_scope() as db:
        for rid, code in before:
            row = await db.get(OrderCache, rid)
            if row is not None:
                row.fg_item_code = code


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["tap", "type"])
async def test_customer_picks_a_real_item_code_and_gets_its_status(real_codes, how):
    await open_menu(MEHTA)
    await tap(MEHTA, L("order_status", "en"))
    r = await tap(MEHTA, "SO 45240")
    assert r.outcome == "ask_fg"
    assert "FGLA16651" in " ".join(titles(r))
    r = await (tap(MEHTA, "FGLA16651") if how == "tap" else send(MEHTA, "fgla16651"))
    assert r.outcome not in ("ask_fg", "ask_fg_retry", "not_found"), r.outcome
    assert "FGLA16651" in r.reply_text
