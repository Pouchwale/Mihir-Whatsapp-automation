"""Match the columns: every column optional, your own columns added, orders matched by name or code.

The one thing that must not loosen while everything else does: an order is only ever shown to the
customer it belongs to. A column taken away may cost the bot a feature; it may never make a blank
value something two records "share".
"""
from __future__ import annotations

import io
import json

import pytest
from openpyxl import Workbook
from sqlalchemy import delete

from app.adapters.orders_base import map_rows
from app.columns import ColumnError, clean_custom, read_extra
from app.config import DEFAULT_COLUMN_MAP, apply_overrides, get_settings, overrides
from app.db import session_scope
from app.jobs import customer_sync
from app.models import Customer, OrderCache
from app.services import settings_store as store
from app.services import verify
from app.services.replies import ReplyContext, render_text
from app.services.workflow import lookup, schema

PHONE_A, PHONE_B = "918888888888", "917777777777"
SO_A, SO_B = "SO-OPT-1", "SO-OPT-2"


@pytest.fixture(autouse=True)
async def _restore():
    before = overrides()
    yield
    apply_overrides(before)
    async with session_scope() as db:
        await db.execute(delete(OrderCache).where(OrderCache.so_no.in_([SO_A, SO_B, ""])))
        await db.execute(delete(Customer).where(Customer.phone_e164.in_([PHONE_A, PHONE_B])))


def setting(**values):
    apply_overrides({**overrides(), **values})


def xlsx(rows: list[list]) -> bytes:
    wb = Workbook()
    for r in rows:
        wb.active.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------- your own columns ----------------
def test_an_added_column_gets_a_name_a_workflow_can_use_and_keeps_it():
    got = clean_custom([{"label": "Delivery Date (planned)", "header": "Del Dt"}])
    assert got == [{"key": "delivery_date_planned", "label": "Delivery Date (planned)", "header": "Del Dt"}]
    renamed = clean_custom([{**got[0], "label": "Promised date"}])
    assert renamed[0]["key"] == "delivery_date_planned"  # a rename never breaks a workflow reading it


def test_an_added_column_cannot_take_a_name_the_bot_already_uses():
    got = clean_custom([{"label": "PO No", "header": "Cust PO"}, {"label": "Status", "header": "Stage"}])
    assert got[0]["key"] == "po_no_2" and got[1]["key"] == "status_2"


@pytest.mark.parametrize("columns,says", [
    ([{"label": "", "header": "A"}], "Give every column you add a name"),
    ([{"label": "Quantity", "header": " "}], "Choose which column"),
    ([{"label": "Qty", "header": "A"}, {"label": "qty", "header": "B"}], "both called"),
])
def test_an_added_column_that_cannot_work_is_refused_in_words(columns, says):
    with pytest.raises(ColumnError, match=says):
        clean_custom(columns)


def test_a_broken_setting_never_stops_the_app_starting():
    assert clean_custom("not json", strict=False) == []
    assert clean_custom([{"label": ""}, {"label": "Qty", "header": "Q"}], strict=False)[0]["key"] == "qty"


def test_values_of_a_removed_column_stop_being_readable_at_once():
    stored = json.dumps({"qty": "500", "gone": "x"})
    assert read_extra(stored, ("qty",)) == {"qty": "500"}


# ---------------- every column optional ----------------
def test_a_table_without_an_order_number_still_imports_and_says_what_that_costs():
    columns = {**{k: "" for k in DEFAULT_COLUMN_MAP}, "customer_name": "Customer Name", "real_status": "Stage"}
    mr = map_rows([{"Customer Name": "Mehta Foods", "Stage": "Printing", "Qty": 500}], columns,
                  [{"key": "qty", "label": "Quantity", "header": "Qty"}])
    assert not mr.missing and len(mr.rows) == 1
    assert mr.rows[0].so_no == "" and mr.rows[0].extra == {"qty": "500"}
    assert any("no order number column" in w for w in mr.warnings)


def test_a_column_named_but_not_in_the_table_is_still_a_typo_not_a_choice():
    """Silently importing it would blank that column for every customer."""
    mr = map_rows([{"SO": "1", "Customer Name": "A", "Real Status (PPC)": "x"}], DEFAULT_COLUMN_MAP)
    assert mr.missing == ["so_no"] and mr.rows == []


def test_an_added_column_missing_from_the_table_is_only_a_warning():
    mr = map_rows([{"SO No": "1", "Customer Name": "A", "Real Status (PPC)": "x"}], DEFAULT_COLUMN_MAP,
                  [{"key": "qty", "label": "Quantity", "header": "Qty"}])
    assert len(mr.rows) == 1 and any("'Quantity'" in w for w in mr.warnings)


async def test_the_dashboard_lets_any_column_go_except_the_whatsapp_number():
    assert await store.save({"orders_column_map": {"customer_name": "", "so_no": ""}}) == {}
    assert get_settings().orders_column_map["customer_name"] == ""
    assert "customers_col_contact" in await store.save({"customers_col_contact": ""})
    assert await store.save({"customers_col_name": "", "customers_col_code": ""}) == {}
    assert await store.save({"orders_custom_columns": [{"label": "Quantity", "header": "Qty"}]}) == {}
    assert get_settings().orders_custom_columns == [{"key": "quantity", "label": "Quantity", "header": "Qty"}]
    bad = await store.save({"customers_custom_columns": [{"label": "Region", "header": ""}]})
    assert "customers_custom_columns" in bad and "Region" in bad["customers_custom_columns"]
    await store.reset(["orders_column_map", "customers_col_name", "customers_col_code", "orders_custom_columns"])


# ---------------- whose order it is ----------------
async def _two_customers_and_their_orders(**customer_b):
    async with session_scope() as db:
        db.add(Customer(phone_e164=PHONE_A, customer_name="Alpha Pouches", customer_code="C-100"))
        db.add(Customer(phone_e164=PHONE_B, **{"customer_name": "", "customer_code": None, **customer_b}))
        db.add(OrderCache(so_no=SO_A, customer_name="Alpha Pouches", customer_code="c-100 ", real_status="Printing",
                          extra=json.dumps({"qty": "500"})))
        db.add(OrderCache(so_no=SO_B, customer_name="", customer_code=None, real_status="Slitting"))


async def test_matching_by_code_finds_the_customers_own_orders_and_nobody_elses():
    setting(orders_match_by="code")
    await _two_customers_and_their_orders(customer_code="C-200")
    async with session_scope() as db:
        a = await verify.find_customer(db, PHONE_A)
        b = await verify.find_customer(db, PHONE_B)
        assert [r.so_no for r in await verify.customer_orders(db, a)] == [SO_A]  # case and spaces ignored
        assert await verify.customer_orders(db, b) == []
        refused = await verify.lookup_orders(db, b, so_no=SO_A)
    assert refused.kind == "mismatch"  # another customer's SO number is refused, as by name


async def test_a_blank_name_or_code_is_never_a_match():
    """A list with no name column must not make every nameless order everybody's."""
    await _two_customers_and_their_orders()  # customer B: no name, no code; order B: the same
    async with session_scope() as db:
        b = await verify.find_customer(db, PHONE_B)
        assert await verify.customer_orders(db, b) == []
        assert (await verify.lookup_orders(db, b, so_no=SO_B)).kind == "mismatch"
    setting(orders_match_by="code")
    async with session_scope() as db:
        b = await verify.find_customer(db, PHONE_B)
        assert await verify.customer_orders(db, b) == []


async def test_workflows_read_the_added_columns_of_the_customers_own_orders():
    setting(orders_custom_columns=[{"key": "qty", "label": "Quantity", "header": "Qty"}])
    await _two_customers_and_their_orders()
    assert "qty" in schema.data_fields("orders")
    async with session_scope() as db:
        rows = await lookup.find_rows(db, PHONE_A, {"source": "orders", "find": "all"})
    assert rows and rows[0]["so_no"] == SO_A and rows[0]["qty"] == "500"
    assert "connection_status" not in rows[0]

    setting(orders_custom_columns=[])  # removed on the Data sources page
    assert "qty" not in schema.data_fields("orders")
    async with session_scope() as db:
        rows = await lookup.find_rows(db, PHONE_A, {"source": "orders", "find": "all"})
    assert "qty" not in rows[0]


# ---------------- the customer list ----------------
def test_a_customer_list_with_only_numbers_and_codes_imports_when_orders_match_by_code():
    s = get_settings().model_copy(update={
        "customers_col_name": "", "customers_col_code": "Code", "customers_col_contact": "Contact",
        "orders_match_by": "code", "customers_custom_columns": [{"key": "region", "label": "Region", "header": "Region"}]})
    body = xlsx([["Contact", "Code", "Region"], ["918888888888", "C-100", "West"], ["917777777777", "", "North"]])
    accepted, rejected, _, warnings = customer_sync.parse_customers(body, s)
    assert [(c.phone_e164, c.customer_code, c.customer_name) for c in accepted] == [(PHONE_A, "C-100", "")]
    assert json.loads(accepted[0].extra) == {"region": "West"}
    assert rejected[0]["reason"] == "empty customer code"  # the value its orders are found by


def test_a_customer_list_without_the_matching_column_still_imports_but_warns():
    s = get_settings().model_copy(update={"customers_col_name": "", "customers_col_code": "",
                                          "customers_col_contact": "Contact", "orders_match_by": "name"})
    accepted, _, _, warnings = customer_sync.parse_customers(xlsx([["Contact"], ["918888888888"]]), s)
    assert len(accepted) == 1 and any("no customer will see an order" in w for w in warnings)


def test_a_customer_without_a_name_is_greeted_without_a_gap():
    ctx = ReplyContext(support="x")
    assert render_text("Hello {customer_name}, how can we help you today?", "en", ctx) == \
        "Hello, how can we help you today?"
    assert render_text("Hello {customer_name}, hi", "en", ReplyContext(support="x", customer_name="Mehta")) == \
        "Hello Mehta, hi"


# ---------------- what was left out, and why ----------------
def test_a_skipped_row_says_which_row_and_what_is_missing():
    """A count alone ("200 skipped") cannot be acted on: the owner has to know which rows."""
    rows = [{"SO No": "45231", "Customer Name": "Alpha", "Real Status (PPC)": "Printing"},
            {"SO No": "", "Customer Name": "Beta", "Real Status (PPC)": "Printing"},
            {"SO No": "45240", "Customer Name": "", "Real Status (PPC)": "Printing"},
            {"SO No": "", "Customer Name": "", "Real Status (PPC)": ""}]
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert len(mr.rows) == 1 and mr.skipped == 3
    assert [(r["row"], r["reason"]) for r in mr.skipped_rows] == [
        (3, "no order number"), (4, "no customer name"), (5, "empty row")]
    assert mr.skipped_rows[1]["SO No"] == "45240"  # enough of the row to find it in the source
    assert mr.warnings[-1] == ("3 row(s) skipped: 1 without an order number, 1 without a customer name, 1 empty")


def test_the_summary_counts_every_skipped_row_even_when_only_50_are_listed():
    rows = [{"SO No": "", "Customer Name": "Beta", "Real Status (PPC)": "x"}] * 200
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert mr.skipped == 200 and len(mr.skipped_rows) == 50
    assert mr.warnings[-1] == "200 row(s) skipped: 200 without an order number (the first 50 are listed)"


def test_matching_by_code_says_the_code_is_what_is_missing():
    columns = {**DEFAULT_COLUMN_MAP, "customer_code": "Customer Code"}
    rows = [{"SO No": "45231", "Customer Code": "", "Customer Name": "Alpha", "Real Status (PPC)": "x"}]
    mr = map_rows(rows, columns, match_by="code")
    assert mr.skipped_rows[0]["reason"] == "no customer code"


async def test_the_test_button_and_the_import_history_both_carry_the_skipped_rows():
    from app.jobs import order_refresh

    s = get_settings().model_copy(update={
        "orders_source": "file", "orders_file_path": "fixtures/orders_dummy.json", "orders_format": "auto",
        "orders_column_map": {**DEFAULT_COLUMN_MAP, "customer_name": "Nothing Like This"}, "orders_custom_columns": []})
    preview = await order_refresh.test_fetch(s)
    assert preview.missing == ["customer_name"]  # a named column that is not there is still an error

    s = s.model_copy(update={"orders_column_map": DEFAULT_COLUMN_MAP})
    preview = await order_refresh.test_fetch(s)
    assert preview.ok and preview.skipped == 0 and preview.skipped_rows == []


def test_the_customer_import_also_says_how_many_it_skipped_and_why():
    s = get_settings().model_copy(update={"customers_col_name": "Name", "customers_col_code": "",
                                          "customers_col_contact": "Contact", "orders_match_by": "name"})
    body = xlsx([["Contact", "Name"], ["918888888888", "Alpha"], ["not a phone", "Beta"],
                 ["918888888888", "Alpha again"], ["917777777777", ""]])
    accepted, rejected, _headers, warnings = customer_sync.parse_customers(body, s)
    assert len(accepted) == 1 and len(rejected) == 3
    reasons = {r["reason"].split(" (")[0].split(":")[0] for r in rejected}
    assert reasons == {"invalid phone", "same number as the row for 'Alpha' but a different name",
                       "empty customer name"}
    assert warnings[-1].startswith("3 row(s) skipped: ")
