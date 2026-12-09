"""The display choices an owner makes: their own row lines in a data list, and one date style everywhere."""
from __future__ import annotations

from datetime import datetime

import pytest

from app.services import status_names as sn
from app.services.workflow import engine, schema
from app.services.workflow.validate import validate_graph
from tests.test_workflow_data import ROWS, doc, stub_rows


@pytest.fixture
def restore_options():
    saved = sn.options()
    yield
    sn._options.clear()
    sn._options.update(saved)


def own_lines(title="SO {so_no} · {fg_item_code}", description="{fg_description} - {real_status}", show="list"):
    d = doc()
    d["nodes"][1]["input"].update(title_field="", title_line=title, description_line=description, show=show)
    return d


async def test_rows_read_the_owners_own_lines():
    turn = await engine.start(schema.parse(own_lines()), data=stub_rows(ROWS))
    items = turn.messages[0].options.items
    assert [i.title for i in items] == ["SO 45240 · FG-2001", "SO 45239 · FG-2002"]
    assert [i.description for i in items] == ["Spice pouch 200g - Printing", "Spice pouch 500g - Dispatched"]
    assert [i.message for i in validate_graph(own_lines()) if i.level == "fail"] == []


async def test_a_row_picked_by_its_own_line_is_checked_by_its_item_code():
    asked: list[tuple] = []

    async def spy(rule, value):
        asked.append((rule.get("source"), value))
        return {"value": value, "status": "Printing", "so": "45240", "po": "", "items": value, "count": "1"}

    graph = schema.parse(own_lines())
    first = await engine.start(graph, data=stub_rows(ROWS))
    turn = await engine.advance(graph, first.state, "SO 45240 · FG-2001", data=stub_rows(ROWS), lookup=spy)
    assert asked == [("fg", "FG-2001")]
    assert turn.stopped == "end"


def test_own_lines_are_checked():
    bad = own_lines(title="SO {so_no} {secret_margin}")
    assert any("secret_margin" in i.message for i in validate_graph(bad) if i.level == "fail")
    same = own_lines(title="{fg_description}")
    assert any("cannot tell them apart" in i.message for i in validate_graph(same) if i.level == "warn")


def test_one_date_style_for_every_date(restore_options):
    t = datetime(2026, 12, 6, 16, 56)
    assert sn.date_text(t) == "6 Dec 2026"
    sn._options.update(date="slash")
    assert sn.date_text(t) == "06/12/2026"
    assert sn.with_time("WAIT|2026-12-06T11:26:59.138Z") == "Wait (since 06/12/2026, 4:56 PM)"
    sn._options.update(date="dash")
    assert sn.date_text(t) == "06-12-2026"
    sn._options.update(date="custom", date_format="{d} {month}, {yy}")
    assert sn.date_text(t) == "6 December, 26"
    assert sn.now_date()  # {sys.date} follows the same style


@pytest.mark.asyncio
async def test_the_date_style_is_saved(restore_options):
    await sn.save({}, {"date": "custom", "date_format": "  {dd}.{mm}.{yyyy} "})
    assert (sn.options()["date"], sn.options()["date_format"]) == ("custom", "{dd}.{mm}.{yyyy}")
    await sn.save({}, {"date": "sideways"})
    assert sn.options()["date"] == "text"
    await sn.save({}, {})


def test_own_row_lines_are_not_mistaken_for_blank_values():
    got = [i.message for i in validate_graph(own_lines())]
    assert not [m for m in got if "would come out blank" in m], got


# ---------------- bugs found in review ----------------
async def test_a_whole_order_row_titled_with_its_items_is_checked_by_its_so():
    rows = [dict(ROWS[0], fg_item_code="FG-2001, FG-2002")]
    asked: list[tuple] = []

    async def look(rule, value):
        asked.append((rule.get("source"), value))
        return {"value": value, "status": "Printing", "so": value, "po": "", "items": "FG-2001, FG-2002", "count": "2"}

    d = own_lines(title="SO {so_no} · {fg_item_code}", show="auto")
    graph = schema.parse(d)
    first = await engine.start(graph, data=stub_rows(rows))
    tapped = first.messages[0].options.items[0].title
    turn = await engine.advance(graph, first.state, tapped, data=stub_rows(rows), lookup=look)
    assert asked == [("so", "45240")] and turn.stopped == "end"
    assert any("lists whole orders" in i.message for i in validate_graph(d) if i.level == "warn")


def test_bold_around_a_status_of_several_lines_is_marked_on_each_line():
    state = engine.RunState(vars={"so_status": "• A: Done - Printing\n• B: Wait"})
    assert engine.render("Status: *{so_status}*", state) == "Status: *• A: Done - Printing*\n*• B: Wait*"
    state.vars["so_status"] = "Wait"
    assert engine.render("Status: *{so_status}*", state) == "Status: *Wait*"
    assert engine.render("_{missing}_ {so_status}", state) == "_{missing}_ Wait"


@pytest.mark.parametrize("today, written, op, expect", [
    ("9 Dec 2026", "09/12/2026", "eq", True),
    ("09/12/2026", "9 December 2026", "eq", True),
    ("9 Dec 2026", "2026-12-10", "lt", True),
    ("09-12-2026", "08/12/26", "gt", True),
    ("9 Dec 2026", "10/12/2026", "eq", False),
])
def test_sys_date_compares_as_a_date_in_any_style(today, written, op, expect):
    state = engine.RunState(vars={"sys.date": today})
    assert engine._test({"var": "sys.date", "op": op, "value": written}, state) is expect


def test_a_customers_own_answer_is_never_filled_in_again():
    state = engine.RunState(vars={"note": "line one\n{sys.phone}", "sys.phone": "910000000000"})
    assert engine.render("*{note}*", state) == "*line one*\n*{sys.phone}*"
