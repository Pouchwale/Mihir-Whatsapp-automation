"""A SAP export with one row per order: the same number and name repeated, each row carrying an SO.

The whole point is that those rows are ONE customer with several orders. They must not be skipped as
duplicates, the customer is offered exactly the SO numbers on their own rows, and a number they were
never given is refused - even when PPC has it.
"""
from __future__ import annotations

import io

import pytest
from openpyxl import Workbook
from sqlalchemy import delete

from app.config import apply_overrides, get_settings, overrides
from app.db import session_scope
from app.jobs import customer_sync, order_refresh
from app.models import Customer, OrderCache
from app.services import menus, verify
from app.services.state_machine import get_or_create_session, step
from app.services.intent import regex_parse

PHONE = "918888888888"          # Alpha Pouches, three rows in the export
OTHER = "917777777777"          # Beta Foods, one row
SOS = ["45231", "45232", "45233"]
NOT_THEIRS = "45999"            # in PPC, under Beta Foods, never on Alpha's rows


def sheet(rows: list[list]) -> bytes:
    wb = Workbook()
    wb.active.append(["Contact", "Customer Name", "Customer Code", "SO No"])
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


EXPORT = [[PHONE, "Alpha Pouches", "C-100", SOS[0]],
          [PHONE, "Alpha Pouches", "C-100", SOS[1]],
          [PHONE, "Alpha Pouches", "C-100", SOS[2]],
          [OTHER, "Beta Foods", "C-200", NOT_THEIRS]]


@pytest.fixture
async def imported():
    """The export above in the customer list, and a PPC table that knows some of those orders."""
    before = overrides()
    apply_overrides({**before, "customers_col_so": "SO No", "customers_col_code": "Customer Code",
                     "customers_col_name": "Customer Name", "customers_col_contact": "Contact",
                     "orders_match_by": "name", "backup_dir": "", "so_menu_style": "list"})
    await customer_sync.run(sheet(EXPORT), "test export")
    async with session_scope() as db:
        db.add(OrderCache(so_no=SOS[0], customer_name="Alpha Pouches", real_status="In Production",
                          fg_item_code="FG-1", po_no="PO-1"))
        db.add(OrderCache(so_no=SOS[1], customer_name="Alpha Pouches Ltd", real_status="Printing"))  # name differs
        db.add(OrderCache(so_no=NOT_THEIRS, customer_name="Beta Foods", real_status="Dispatched"))
        # SOS[2] is on their rows but PPC has not got it yet
    yield
    # Put the suite's own data back: this test replaced BOTH tables, and every other test reads them.
    apply_overrides(before)
    async with session_scope() as db:
        await db.execute(delete(OrderCache))
        await db.execute(delete(Customer))
    assert (await customer_sync.run()).ok
    assert (await order_refresh.run()).ok


async def customer(phone: str = PHONE) -> Customer:
    async with session_scope() as db:
        return await verify.find_customer(db, phone)


# ---------------- the import ----------------
async def test_repeated_rows_are_one_customer_with_all_their_orders(imported):
    async with session_scope() as db:
        rows = list((await db.execute(__import__("sqlalchemy").select(Customer))).scalars())
    assert sorted(c.phone_e164 for c in rows) == sorted([OTHER, PHONE])  # three rows, one customer
    alpha = next(c for c in rows if c.phone_e164 == PHONE)
    assert verify.listed_orders(alpha) == SOS
    assert alpha.customer_name == "Alpha Pouches"


def test_the_same_number_under_a_different_name_is_still_refused():
    """Merging those would hand one company's orders to another."""
    s = get_settings().model_copy(update={"customers_col_so": "SO No", "customers_col_name": "Customer Name",
                                          "customers_col_code": "Customer Code", "customers_col_contact": "Contact"})
    body = sheet([[PHONE, "Alpha Pouches", "C-100", "45231"], [PHONE, "Gamma Films", "C-300", "45240"]])
    accepted, rejected, _headers, _warnings = customer_sync.parse_customers(body, s)
    assert len(accepted) == 1 and verify.listed_orders(accepted[0]) == ["45231"]
    assert "different name" in rejected[0]["reason"]


def test_the_test_result_says_how_many_orders_it_found():
    s = get_settings().model_copy(update={"customers_col_so": "SO No", "customers_col_name": "Customer Name",
                                          "customers_col_code": "Customer Code", "customers_col_contact": "Contact"})
    _a, _r, _h, warnings = customer_sync.parse_customers(sheet(EXPORT), s)
    assert any("4 order number(s) across 2 customer(s)" in w for w in warnings)


# ---------------- what a workflow offers ----------------
async def test_an_order_ppc_has_not_got_yet_is_still_offered(imported):
    """It is theirs according to SAP; PPC simply has no status for it yet."""
    assert SOS[2] in verify.listed_orders(await customer())


# ---------------- what they may ask about ----------------
async def test_an_so_on_their_rows_and_in_ppc_gives_the_status(imported):
    async with session_scope() as db:
        found = await verify.lookup_orders(db, await verify.find_customer(db, PHONE), so_no=SOS[0])
    assert found.kind == "ok" and found.rows[0].real_status == "In Production"


async def test_a_workflow_refuses_an_so_that_is_not_on_their_rows(imported):
    """listed_only is the workflow rule: both data sets have to agree."""
    async with session_scope() as db:
        found = await verify.lookup_orders(db, await verify.find_customer(db, PHONE), so_no=NOT_THEIRS,
                                           listed_only=True)
    assert found.kind == "not_found" and found.rows == []


async def test_the_built_in_bot_still_works_the_way_it_always_did(imported):
    """Bot messages: the PPC table under their name decides, with no reference to the export's SOs."""
    async with session_scope() as db:
        customer = await verify.find_customer(db, PHONE)
        mine = await verify.customer_orders(db, customer)
        assert [r.so_no for r in mine] == [SOS[0]]  # PPC has one row under exactly their name
        someone_elses = await verify.lookup_orders(db, customer, so_no=NOT_THEIRS)
    assert someone_elses.kind == "mismatch"  # refused on the name, as before


async def test_an_so_on_their_rows_whose_ppc_name_differs_is_refused(imported):
    """The chosen rule: the SO must be on their rows AND the PPC row must match the name."""
    async with session_scope() as db:
        found = await verify.lookup_orders(db, await verify.find_customer(db, PHONE), so_no=SOS[1],
                                           listed_only=True)
    assert found.kind == "mismatch"


async def test_an_so_on_their_rows_that_ppc_has_not_got_says_not_found(imported):
    async with session_scope() as db:
        found = await verify.lookup_orders(db, await verify.find_customer(db, PHONE), so_no=SOS[2],
                                           listed_only=True)
    assert found.kind == "not_found"


async def test_a_workflows_order_list_is_cut_to_what_the_export_lists(imported):
    async with session_scope() as db:
        rows = await verify.customer_orders(db, await verify.find_customer(db, PHONE), listed_only=True)
    assert [r.so_no for r in rows] == [SOS[0]]  # 45232 fails the name check, 45999 is not theirs


# ---------------- the conversation, end to end ----------------
async def test_the_bot_lists_what_ppc_holds_under_their_name_and_gives_the_status(imported):
    """Bot messages, unchanged: the list comes from the PPC table, not from the export."""
    async with session_scope() as db:
        session = await get_or_create_session(db, PHONE)
        await step(db, session, regex_parse("hi"), from_audio=False)          # greeting + language
        await step(db, session, regex_parse("English"), from_audio=False)     # main menu
        out = await step(db, session, regex_parse("order status"), from_audio=False)
        assert [i.title for i in out[-1].options.items] == [f"SO {SOS[0]}"]

        out = await step(db, session, regex_parse(f"SO {SOS[0]}"), from_audio=False)
        assert out[-1].code == "status_delivered"
        assert out[-1].ctx.real_status == "In Production"


async def test_asking_the_bot_for_somebody_elses_order_gets_nothing(imported):
    async with session_scope() as db:
        session = await get_or_create_session(db, PHONE)
        await step(db, session, regex_parse("hi"), from_audio=False)
        await step(db, session, regex_parse("English"), from_audio=False)
        await step(db, session, regex_parse("order status"), from_audio=False)
        out = await step(db, session, regex_parse(f"SO {NOT_THEIRS}"), from_audio=False)
    assert out[-1].code in ("not_found", "mismatch")  # refused either way; never their status
    assert "Dispatched" not in (out[-1].template or "")


async def test_without_an_so_column_nothing_changes(imported):
    """The export that has no SO column keeps working exactly as before: PPC under their name."""
    apply_overrides({**overrides(), "customers_col_so": ""})
    await customer_sync.run(sheet([[PHONE, "Alpha Pouches", "C-100", SOS[0]]]), "no so column")
    alpha = await customer()
    assert verify.listed_orders(alpha) == []
    async with session_scope() as db:
        rows = await verify.customer_orders(db, await verify.find_customer(db, PHONE))
    assert [r.so_no for r in rows] == [SOS[0]]  # matched on the name, as before


# ---------------- Browse data ----------------
async def test_browse_data_shows_every_order_number_and_can_search_one(imported):
    from httpx import ASGITransport, AsyncClient

    from app.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        rows = (await c.get("/admin/api/customers", headers={"X-Admin-Key": "test-admin"})).json()
        found = (await c.get("/admin/api/customers", params={"q": SOS[2]},
                             headers={"X-Admin-Key": "test-admin"})).json()

    alpha = next(r for r in rows if r["phone"] == PHONE)
    assert alpha["listed_so"] == SOS  # all three, not a sample
    assert alpha["so_numbers"] == [SOS[0]]  # and separately, what PPC confirms under their name
    assert [r["phone"] for r in found] == [PHONE]  # searching an SO number finds its customer


async def test_a_column_the_owner_added_collects_every_rows_value(imported):
    """Their export has one row per order. An added column must show all of them, not the first row's."""
    s = get_settings().model_copy(update={
        "customers_col_so": "", "customers_col_name": "Customer Name", "customers_col_code": "Customer Code",
        "customers_col_contact": "Contact",
        "customers_custom_columns": [{"key": "so_no", "label": "SO No", "header": "SO No"}]})
    accepted, _rejected, _headers, _warnings = customer_sync.parse_customers(sheet(EXPORT), s)
    alpha = next(c for c in accepted if c.phone_e164 == PHONE)
    import json as _json

    assert _json.loads(alpha.extra)["so_no"] == ", ".join(SOS)


def test_hundreds_of_orders_are_all_kept_and_never_cut_in_half():
    """A real export has hundreds of rows for one customer: "33565, 335" is not an answer."""
    import json as _json

    many = [[PHONE, "Alpha Pouches", "C-100", str(31560 + i)] for i in range(300)]
    base = {"customers_col_name": "Customer Name", "customers_col_code": "Customer Code",
            "customers_col_contact": "Contact"}

    mapped = get_settings().model_copy(update={**base, "customers_col_so": "SO No", "customers_custom_columns": []})
    accepted, _r, _h, _w = customer_sync.parse_customers(sheet(many), mapped)
    assert verify.listed_orders(accepted[0]) == [str(31560 + i) for i in range(300)]

    added = get_settings().model_copy(update={
        **base, "customers_col_so": "",
        "customers_custom_columns": [{"key": "so_no", "label": "SO No", "header": "SO No"}]})
    accepted, _r, _h, _w = customer_sync.parse_customers(sheet(many), added)
    values = _json.loads(accepted[0].extra)["so_no"].split(", ")
    assert len(values) == 300 and values[-1] == "31859"
    assert all(len(v) == 5 for v in values)  # every one whole, none cut by a length limit
