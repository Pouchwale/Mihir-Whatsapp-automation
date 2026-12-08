"""The Pouchwale order-status workflow, against the two data sets it stands on.

The rule this covers: the customer is offered the orders BOTH sources agree on - an SO on their rows
in the SAP export that the PPC table also has under their name. An SO only SAP knows about has no
status to give; an SO only PPC knows about was never theirs.
"""
from __future__ import annotations

import io
import json
import pathlib

import pytest
from openpyxl import Workbook
from sqlalchemy import delete

from app.config import apply_overrides, overrides
from app.db import session_scope
from app.jobs import customer_sync, order_refresh
from app.models import Customer, OrderCache
from app.services.workflow import lookup, store
from app.services.workflow.validate import validate_graph
from app.services.wati import wati
from tests.flow import send
from tests.test_workflow_runtime import publish, run_of

PHONE = "918888888888"
BOTH = "33019"        # on their SAP rows AND in PPC under their name  -> offered
SAP_ONLY = "33020"    # on their SAP rows, PPC has not got it yet      -> not offered
PPC_OTHER = "33021"   # in PPC under another company                   -> never theirs
NAME_DIFFERS = "33022"  # on their rows, but PPC spells the name differently


def sheet(rows: list[list]) -> bytes:
    wb = Workbook()
    wb.active.append(["Contact", "Customer Name", "Customer Code", "SO No"])
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.fixture
async def pouchwale():
    before = overrides()
    apply_overrides({**before, "customers_col_so": "SO No", "customers_col_name": "Customer Name",
                     "customers_col_code": "Customer Code", "customers_col_contact": "Contact",
                     "orders_match_by": "name", "backup_dir": "", "so_menu_style": "list"})
    await customer_sync.run(sheet([[PHONE, "A S Enterprises", "C2376", BOTH],
                                   [PHONE, "A S Enterprises", "C2376", SAP_ONLY],
                                   [PHONE, "A S Enterprises", "C2376", NAME_DIFFERS]]), "test export")
    async with session_scope() as db:
        db.add(OrderCache(so_no=BOTH, customer_name="A S Enterprises", fg_item_code="FG-1",
                          fg_description="Pouch 500g", real_status="In Production"))
        db.add(OrderCache(so_no=BOTH, customer_name="A S Enterprises", fg_item_code="FG-2",
                          fg_description="Pouch 1kg", real_status="Printing"))
        db.add(OrderCache(so_no=PPC_OTHER, customer_name="Somebody Else", real_status="Dispatched"))
        db.add(OrderCache(so_no=NAME_DIFFERS, customer_name="A S Enterprises Ltd", real_status="Slitting"))
    yield
    apply_overrides(before)
    async with session_scope() as db:
        await db.execute(delete(OrderCache))
        await db.execute(delete(Customer))
    assert (await customer_sync.run()).ok
    assert (await order_refresh.run()).ok


def example() -> dict:
    """The owner's own exported workflow, kept here as test data - it is not shipped as an example."""
    path = pathlib.Path(__file__).parent / "data" / "pouchwale_order_status.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_workflow_is_ready_to_publish():
    issues = validate_graph(example())
    assert [i.message for i in issues if i.level == "fail"] == []
    assert any(n["type"] == "data" and n["store"] == "orders" for n in example()["nodes"])


async def test_the_step_offers_only_the_orders_both_sources_agree_on(pouchwale):
    """This is what the customer sees in "Which order" - nothing else is in the list."""
    spec = next(n for n in example()["nodes"] if n["id"] == "find_orders")
    async with session_scope() as db:
        rows = await lookup.find_rows(db, PHONE, spec)
    assert [r["so_no"] for r in rows] == [BOTH]
    assert all(SAP_ONLY not in json.dumps(r) and PPC_OTHER not in json.dumps(r) for r in rows)


async def test_a_number_that_is_not_a_customer_gets_nothing(pouchwale):
    async with session_scope() as db:
        rows = await lookup.find_rows(db, "917777777777", next(n for n in example()["nodes"] if n["id"] == "find_orders"))
    assert rows is None  # "no orders" exit, not somebody else's list


async def test_the_whole_conversation_ends_at_the_real_status(pouchwale):
    key = await publish("Pouchwale order status", example())
    try:
        assert (await send(PHONE, "pouchtest")).outcome == "workflow"
        await send(PHONE, "English")
        await send(PHONE, "Pouch")
        got = await send(PHONE, "Order status")
        titles = [i["title"] for i in (got.options or {}).get("items", [])]
        assert titles == [BOTH]  # the one order both sources know about

        got = await send(PHONE, BOTH)
        items = [i["title"] for i in (got.options or {}).get("items", [])]
        assert items == ["FG-1", "FG-2"]  # the items of that order

        await send(PHONE, "FG-1")  # the status and "anything else?" arrive as two messages
        said = " | ".join(o["text"] or "" for o in wati.outbox if o["phone"] == PHONE)
        assert "In Production" in said and f"SO {BOTH}" in said
        assert "Pouch 500g" in said or "FG-1" in said
    finally:
        await send(PHONE, "Done")
        await store.remove(key)


async def test_asking_for_an_order_that_is_not_theirs_gets_no_status(pouchwale):
    key = await publish("Pouchwale order status", example())
    try:
        await send(PHONE, "pouchtest")
        await send(PHONE, "English")
        await send(PHONE, "Pouch")
        await send(PHONE, "Order status")
        got = await send(PHONE, PPC_OTHER)  # typed, not tapped: somebody else's order
        assert "Dispatched" not in (got.reply_text or "")
        run = await run_of(PHONE)
        assert run is None or run.status != "done" or "Dispatched" not in (got.reply_text or "")
    finally:
        await store.remove(key)
