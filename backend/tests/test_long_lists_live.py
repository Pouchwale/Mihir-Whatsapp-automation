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
                       customer_name=CUSTOMER_NAME[GUJ], real_status=f"Stage {i}|2026-12-{i + 1:02d}T05:00:00Z", is_test=True)
            for i in range(10)]  # FGL-09 moved last; the two older items (FG-3001/2) have no time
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
    assert shown == [f"FGL-{i:02d}" for i in range(9, -1, -1)]   # the 10 that moved last, newest first
    got = _said(await send(GUJ, "fg-3002"))               # one that did not fit, typed in small letters
    assert "SO 45250 · FG-3002" in got and "Anything else?" in got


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


async def test_the_newest_orders_are_listed_first(main, many):  # noqa: F811
    first = await _to_order_list(MEHTA)
    assert titles(first) == [str(46000 + i) for i in range(10, 0, -1)]   # 46010 ... 46001; 46000 and 45240 cut


async def test_all_my_orders_shows_the_newest_ten_lines_and_says_so(main, many):  # noqa: F811
    await send(MEHTA, "hi")
    await tap(MEHTA, "English")
    await tap(MEHTA, "My orders")
    got = _said(await tap(MEHTA, "All my orders"))
    lines = [x for x in got.split("\n") if x.startswith("SO ")]
    assert [x.split(" ·")[0] for x in lines] == [f"SO {46000 + i}" for i in range(10, 0, -1)]
    assert "latest 10 of 14" in got


async def test_as_they_come_still_keeps_the_newest_ten(many):  # noqa: F811
    from app.db import session_scope as scope
    from app.services.workflow import lookup
    spec = {"source": "orders", "find": "so", "match": "45250", "group": "line", "limit": 10}
    async with scope() as db:
        as_is = await lookup.find_rows(db, GUJ, {**spec, "sort": "as_is"})
        newest = await lookup.find_rows(db, GUJ, {**spec, "sort": "newest"})
    assert len(as_is) == 12 and {r["fg_item_code"] for r in as_is[:10]} == {r["fg_item_code"] for r in newest[:10]}
    assert [r["fg_item_code"] for r in as_is[:10]] == [f"FGL-{i:02d}" for i in range(10)]  # in the order they came
    assert all("_when" not in r for r in as_is)


@pytest.fixture
async def reordered():
    """FG-2001 is on Mehta Foods' SO 45240 and, reordered, on SO 46005 too."""
    async with session_scope() as db:
        db.add(OrderCache(so_no="46005", fg_item_code="FG-2001", fg_description="Spice pouch 250g, matt", po_no="PO-NEW",
                          customer_name=CUSTOMER_NAME[MEHTA], real_status="Printing|2026-12-13T05:00:00Z", is_test=True))
    yield
    async with session_scope() as db:
        await db.execute(delete(OrderCache).where(OrderCache.so_no == "46005"))


async def test_an_item_picked_in_one_order_shows_that_order_only(main, reordered):  # noqa: F811
    await _to_order_list(MEHTA)
    await tap(MEHTA, "45240")
    got = _said(await tap(MEHTA, "FG-2001"))
    assert "SO 45240 · FG-2001" in got and "Ready for Dispatch" in got
    assert "46005" not in got and "Printing" not in got


async def test_an_item_on_two_orders_asks_which_then_answers_it(main, reordered):  # noqa: F811
    await _to_order_list(MEHTA)
    ask = await send(MEHTA, "fg-2001")
    assert ask.replies[0] == "*FG-2001* is in 2 of your orders."
    assert titles(ask) == ["46005", "45240"]                    # only those, newest first
    got = _said(await tap(MEHTA, "45240"))                      # straight to the item, no "which item?"
    assert "SO 45240 · FG-2001" in got and "Ready for Dispatch" in got and "Which item" not in got
    await _to_order_list(MEHTA)
    await send(MEHTA, "FG-2001")
    got = _said(await tap(MEHTA, "46005"))
    assert "SO 46005 · FG-2001" in got and "Printing" in got and "45240" not in got


async def test_an_item_on_one_order_still_goes_straight_to_it(main, reordered):  # noqa: F811
    await _to_order_list(MEHTA)
    got = _said(await send(MEHTA, "FG-2002"))
    assert "SO 45240 · FG-2002" in got and "your orders" not in got


# ---- the same item (or PO) on several orders: every status shown is one order's, never a mix ----
@pytest.fixture
async def nivea():
    """FGLA17310 is on SO 34366 and, reordered, on SO 34568; PO-7781 covers both orders."""
    n = CUSTOMER_NAME[MEHTA]
    async with session_scope() as db:
        db.add_all([
            OrderCache(so_no="34366", fg_item_code="FGLA17310", fg_description="Cocoa Butter 75ml Front", po_no="PO-7781",
                       customer_name=n, real_status="Lamination|2026-12-10T05:00:00Z", is_test=True),
            OrderCache(so_no="34366", fg_item_code="FGLA17311", fg_description="Cocoa Butter 75ml Back", po_no="PO-7781",
                       customer_name=n, real_status="Printing|2026-12-11T05:00:00Z", is_test=True),
            OrderCache(so_no="34568", fg_item_code="FGLA17310", fg_description="Cocoa Butter 75ml Front", po_no="PO-7781",
                       customer_name=n, real_status="Slitting|2026-12-12T05:00:00Z", is_test=True),
        ])
    yield
    async with session_scope() as db:
        await db.execute(delete(OrderCache).where(OrderCache.fg_item_code.like("FGLA%")))


def _only_34366(got: str) -> None:
    assert "SO 34366 · FGLA17310" in got and "Lamination" in got, got
    assert "34568" not in got and "Slitting" not in got, got


async def test_picking_the_item_in_34366_shows_34366_only(main, nivea):  # noqa: F811
    await _to_order_list(MEHTA)
    await tap(MEHTA, "34366")
    _only_34366(_said(await tap(MEHTA, "FGLA17310")))
    await _to_order_list(MEHTA)
    await tap(MEHTA, "34366")
    _only_34366(_said(await send(MEHTA, "fgla17310")))          # typed at the item list


async def test_the_order_and_item_typed_together_go_straight_to_it(main, nivea):  # noqa: F811
    for typed in ("SO 34366 FGLA17310", "34366 fgla17310"):
        await _to_order_list(MEHTA)
        _only_34366(_said(await send(MEHTA, typed)))


async def test_the_shared_item_typed_asks_which_order(main, nivea):  # noqa: F811
    await _to_order_list(MEHTA)
    ask = await send(MEHTA, "FGLA17310")
    assert ask.replies[0] == "*FGLA17310* is in 2 of your orders." and titles(ask) == ["34568", "34366"]
    _only_34366(_said(await tap(MEHTA, "34366")))


async def test_a_po_on_two_orders_asks_which_order(main, nivea):  # noqa: F811
    await _to_order_list(MEHTA)
    ask = await send(MEHTA, "PO-7781")
    assert ask.replies[0] == "*PO-7781* is in 2 of your orders." and titles(ask) == ["34568", "34366"]
    got = _said(await tap(MEHTA, "34366"))
    assert "Which item in SO 34366?" in got and "34568" not in got


async def test_an_item_list_over_several_orders_asks_which_for_a_shared_code():
    """An owner's own workflow listing every order line: a code on two of those lines is not mixed."""
    from app.services.workflow import engine, schema
    from tests.test_workflow_data import stub_rows
    rows = [{"so_no": "34366", "fg_item_code": "FGLA17310", "real_status": "Lamination", "po_no": "", "customer_name": "T"},
            {"so_no": "34568", "fg_item_code": "FGLA17310", "real_status": "Slitting", "po_no": "", "customer_name": "T"},
            {"so_no": "34600", "fg_item_code": "FGZ-1", "real_status": "Printing", "po_no": "", "customer_name": "T"}]
    graph = schema.parse({
        "schema": 1, "title": "Lines", "start": "find",
        "nodes": [{"id": "find", "type": "data", "source": "orders", "find": "all", "group": "line", "sort": "newest",
                   "limit": 10, "store": "lines"},
                  {"id": "pick", "type": "question", "store": "line", "text": {"en": "Which line?"},
                   "input": {"kind": "data_list", "from": "lines", "title_field": "fg_item_code", "display": "global"}},
                  {"id": "show", "type": "end", "text": {"en": "SO {line_so_no}: {line_status}"}},
                  {"id": "none", "type": "end", "text": {"en": "None."}}],
        "edges": [{"id": "a", "from": "find", "port": "found", "to": "pick"},
                  {"id": "b", "from": "find", "port": "none", "to": "none"},
                  {"id": "c", "from": "pick", "port": "next", "to": "show"}]})

    async def look(rule, value):
        hit = [r for r in rows if r["fg_item_code"] == value.upper() and (not rule.get("so") or r["so_no"] == rule["so"])]
        if not hit:
            return None
        return {"value": hit[0]["fg_item_code"], "status": hit[0]["real_status"], "so": hit[0]["so_no"], "po": "",
                "items": hit[0]["fg_item_code"], "sos": ", ".join(r["so_no"] for r in hit)}
    first = await engine.start(graph, data=stub_rows(rows))
    ask = await engine.advance(graph, first.state, "fgla17310", data=stub_rows(rows), lookup=look)
    assert ask.messages[0].text == "*FGLA17310* is in 2 of your orders."
    two = [i.title for i in ask.messages[-1].options.items]
    assert len(two) == 2 and all("FGLA17310" in t for t in two), two
    pick = next(t for t in two if "34366" in t)
    done = await engine.advance(graph, ask.state, pick, data=stub_rows(rows), lookup=look)
    assert [m.text for m in done.messages] == ["SO 34366: Lamination"]
