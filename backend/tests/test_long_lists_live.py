"""More than 10 items or orders, through the real bot: the PouchWale main menu, the Order status
workflow and the real lookup. A customer can type an item code (or SO / PO) that did not fit in the
WhatsApp list and still gets its status."""
from __future__ import annotations

import pytest
from sqlalchemy import delete

from app.db import session_scope
from app.models import OrderCache
from tests.flow import CUSTOMER_NAME, GUJ, MEHTA, send, tap, titles
from tests.test_main_workflow import main  # noqa: F401 - the fixture
from tests.test_workflow_runtime import _clean  # noqa: F401 - autouse

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def many():
    """Gujarat Polymers: SO 45250 grows to 12 items. Mehta Foods: 11 more orders, 12 in all."""
    rows = [OrderCache(so_no="45250", fg_item_code=f"FGL-{i:02d}", fg_description=f"Pouch {i}", po_no="PO-GUJ",
                       customer_name=CUSTOMER_NAME[GUJ], real_status=f"Stage {i}", is_test=True) for i in range(10)]
    rows += [OrderCache(so_no=str(46000 + i), fg_item_code=f"FGM-{i:02d}", fg_description="Label", po_no=f"PM-{i}",
                        customer_name=CUSTOMER_NAME[MEHTA], real_status=f"Step {i}", is_test=True) for i in range(11)]
    async with session_scope() as db:
        db.add_all(rows)
    yield
    async with session_scope() as db:
        await db.execute(delete(OrderCache).where(OrderCache.fg_item_code.like("FGL-%") | OrderCache.fg_item_code.like("FGM-%")))


async def _to_order_list(phone):
    await send(phone, "hi")
    await tap(phone, "English")
    await tap(phone, "My orders")
    return await tap(phone, "Order status")


def _said(r) -> str:
    return "\n".join(r.replies or [])


async def test_an_item_code_past_the_ten_shown_gets_its_status(main, many):  # noqa: F811
    items = await _to_order_list(GUJ)                     # one order: straight to its 12 items
    shown = titles(items)
    assert len(shown) == 10 and "FGL-09" not in shown
    got = _said(await send(GUJ, "fgl-09"))                # typed, in small letters
    assert "SO 45250 · FGL-09" in got and "Pouch 9" in got and "Stage 9" in got


async def test_typing_the_order_at_its_item_list_does_not_pick_the_first_item(main, many):  # noqa: F811
    await _to_order_list(GUJ)
    assert _said(await send(GUJ, "45250")) == "Which item in SO 45250?"


async def test_an_item_code_at_the_order_list_goes_straight_to_that_item(main, many):  # noqa: F811
    first = await _to_order_list(MEHTA)
    assert len(titles(first)) == 10 and "45240" not in titles(first)   # the oldest did not fit
    got = _said(await send(MEHTA, "FG-2002"))             # an item of that order, which has three
    assert "SO 45240 · FG-2002" in got and "Which item" not in got
    await _to_order_list(MEHTA)
    got = _said(await send(MEHTA, "FGM-00"))              # the only item of another order not shown
    assert "SO 46000 · FGM-00" in got and "Step 0" in got


async def test_an_so_or_po_not_listed_can_be_typed(main, many):  # noqa: F811
    await _to_order_list(MEHTA)
    assert _said(await send(MEHTA, "SO 45240")) == "Which item in SO 45240?"
    await _to_order_list(MEHTA)
    got = _said(await send(MEHTA, "PM-0"))                # a PO: answered with its own SO
    assert "SO 46000 · FGM-00" in got and "PM-0" not in got.split("\n")[0]


async def test_someone_elses_code_or_a_sentence_is_asked_again(main, many):  # noqa: F811
    for typed in ("FGL-05", "99999", "what are your prices"):  # FGL-05 is Gujarat Polymers'
        await _to_order_list(MEHTA)
        assert _said(await send(MEHTA, typed)) == "Which order would you like the status of?", typed
