"""Order display: one place that says how an order reads, which workflow steps can follow."""
from __future__ import annotations

import json
from types import SimpleNamespace as R

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.db import session_scope
from app.main import app
from app.models import OrderCache, OrderUpdate, utcnow
from app.services import auto_updates
from app.services import status_names as sn
from app.services.workflow import engine, lookup, schema
from app.services.workflow.validate import validate_graph
from tests.test_workflow_data import ROWS, doc, stub_rows

H = {"X-Admin-Key": "test-admin"}
NL = chr(10)


@pytest.fixture
def opts():
    saved = sn.options()
    yield sn._options
    sn._options.clear()
    sn._options.update(saved)


def following(group="so", show="list"):
    d = doc()
    d["nodes"][0].update(group=group, display="global")
    d["nodes"][1]["input"] = {"kind": "data_list", "from": "orders", "display": "global", "show": show,
                              "button_text": {"en": "Choose"}}
    return d


async def test_a_list_of_orders_follows_order_display(opts):
    turn = await engine.start(schema.parse(following()), data=stub_rows(ROWS))
    items = turn.messages[0].options.items
    assert [i.title for i in items] == ["SO 45240", "SO 45239"]
    assert [i.description for i in items] == ["Printing", "Dispatched"]
    assert turn.state.vars["orders_list"] == "SO 45240: Printing" + NL + "SO 45239: Dispatched"
    assert [i.message for i in validate_graph(following()) if i.level == "fail"] == []

    opts.update(style="detailed")
    turn = await engine.start(schema.parse(following(group="line")), data=stub_rows(ROWS))
    items = turn.messages[0].options.items
    assert [i.title for i in items] == ["FG-2001", "FG-2002"]
    assert items[0].description == "Printing · Spice pouch 200g"  # status first: never cut off
    assert turn.state.vars["orders_list"].split(NL)[0] == "SO 45240 · FG-2001 (Spice pouch 200g): Printing"


async def test_a_picked_row_is_checked_by_what_names_it():
    asked: list[tuple] = []

    async def look(rule, value):
        asked.append((rule.get("source"), value))
        return {"value": value, "status": "Printing", "so": "45240", "po": "", "items": "FG-2001", "count": "1",
                "reply": "*SO 45240 · FG-2001* - Printing"}

    for group, expect in (("so", ("so", "45240")), ("line", ("fg", "FG-2001"))):
        asked.clear()
        graph = schema.parse(following(group=group))
        first = await engine.start(graph, data=stub_rows(ROWS))
        tapped = first.messages[0].options.items[0].title
        turn = await engine.advance(graph, first.state, tapped, data=stub_rows(ROWS), lookup=look)
        assert asked == [expect] and turn.stopped == "end"
        assert turn.state.vars["order_reply"] == "*SO 45240 · FG-2001* - Printing"


def test_the_ready_made_reply_leaves_out_what_is_empty(opts):
    rows = [R(so_no="45239", po_no="", fg_item_code="FG-2002", fg_description="Spice pouch 500g", real_status="DONE|Printing")]
    assert lookup._describe(rows, "45239")["reply"] == "*SO 45239 · FG-2002* - Done - Printing"
    opts.update(style="detailed")
    assert lookup._describe(rows, "45239", "hi")["reply"] == (
        "*SO 45239 · FG-2002*" + NL + "Spice pouch 500g" + NL + "स्टेटस: *Done - Printing*")
    two = rows + [R(so_no="45239", po_no="PO-1", fg_item_code="FG-2003", fg_description="x", real_status="HOLD")]
    reply = lookup._describe(two, "45239")["reply"]
    assert reply == NL.join(["*SO 45239*", "PO PO-1", "Status:", "*• FG-2002: Done - Printing*", "*• FG-2003: Hold*"])
    assert "PO " not in lookup._describe(rows, "45239")["reply"]  # no PO: no bare "PO"


def test_an_answer_offers_its_reply_to_later_steps():
    assert "so_reply" in schema.answer_extras({"store": "so", "validate": {"type": "lookup", "source": "so"}})


@pytest.mark.asyncio
async def test_hidden_to_shown_to_hidden_before_the_daily_send_tells_nothing(opts):
    opts.update(hidden=["DONE|Doctoring", "DONE|Slitting"])
    key = {"so_no": "880001", "po_no": "", "fg_item_code": "FGH1", "customer_name": "x"}
    ids = []
    async with session_scope() as db:
        for old, new in (("DONE|Doctoring", "DONE|Printing"), ("DONE|Printing", "DONE|Slitting")):
            u = OrderUpdate(**key, status="queued", is_new=False, signature=f"t-{old}",
                            changes=json.dumps([{"field": "real_status", "label": "Status", "old": old, "new": new}]),
                            created_at=utcnow())
            db.add(u)
            await db.flush()
            ids.append(u.id)
    try:
        await auto_updates.send_daily(by="test", only=ids)
        async with session_scope() as db:
            got = [(u.status, u.detail) for u in (await db.execute(
                OrderUpdate.__table__.select().where(OrderUpdate.so_no == "880001"))).all()]
        assert ("discarded", "It changed back to how it was before the daily send, so there was nothing to tell.") in [
            (g[0], g[1]) for g in got]
    finally:
        async with session_scope() as db:
            await db.execute(delete(OrderUpdate).where(OrderUpdate.so_no == "880001"))


@pytest.mark.asyncio
async def test_the_preview_reads_a_real_order_with_unsaved_choices(opts):
    async with session_scope() as db:
        db.add_all([OrderCache(so_no="880002", fg_item_code="FGP1", customer_name="P", real_status="DONE|Doctoring",
                               fetched_at=utcnow()),
                    OrderCache(so_no="880002", fg_item_code="FGP2", customer_name="P", real_status="DONE|Printing",
                               fetched_at=utcnow())])
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r = (await c.post("/admin/api/status-names/preview", headers=H, json={
                "so": "880002", "names": {"DONE|Printing": {"en": "Being printed"}},
                "options": {"style": "short", "hidden": ["DONE|Doctoring"]}})).json()
        en = r["langs"]["en"]
        assert r["found"] and "880002" in r["sos"]
        assert en["reply"] == NL.join(["*SO 880002*", "• FGP1: In production", "• FGP2: Being printed"])
        assert [x["title"] for x in en["item_rows"]] == ["FGP1", "FGP2"]
        assert sn.options()["hidden"] == [] and "DONE|Printing" not in sn.names()  # nothing was saved
    finally:
        async with session_scope() as db:
            await db.execute(delete(OrderCache).where(OrderCache.so_no == "880002"))


async def test_an_item_in_two_orders_gets_a_row_for_each(opts):
    rows = [dict(ROWS[0]), dict(ROWS[0], so_no="45111", real_status="Dispatched")] + [dict(r) for r in ROWS[1:]]
    turn = await engine.start(schema.parse(following(group="line")), data=stub_rows(rows))
    titles = [i.title for i in turn.messages[0].options.items]
    fg = ROWS[0]["fg_item_code"]
    assert f"SO 45240 · {fg}" in titles and f"SO 45111 · {fg}" in titles
    assert len(titles) == len(rows)


def test_an_item_checked_across_orders_names_each_order(opts):
    rows = [R(so_no="1", po_no="", fg_item_code="FG-1", fg_description="x", real_status="WAIT"),
            R(so_no="2", po_no="", fg_item_code="FG-1", fg_description="x", real_status="HOLD")]
    got = lookup._describe(rows, "FG-1")
    assert got["reply"] == NL.join(["*FG-1*", "• SO 1 · FG-1: Wait", "• SO 2 · FG-1: Hold"])
    opts.update(style="detailed")
    reply = lookup._describe(rows, "FG-1")["reply"]
    assert reply.startswith("*FG-1*") and "*SO 1" not in reply and "• SO 2 · FG-1: Hold" in reply


def test_a_long_detailed_line_keeps_its_status(opts):
    opts.update(style="detailed")
    row = {"so_no": "1", "fg_item_code": "A, B, C, D", "fg_description": "y" * 90, "real_status": "Printing"}
    assert sn.row_description(row, False).startswith("Printing · ")
    assert sn.row_description(row, True).startswith("Printing · ")
