"""More than 10 orders (or items): WhatsApp shows 10 rows, and a typed number for one that did not
fit is still answered - checked against the customer's own orders only."""
from __future__ import annotations

import json
from pathlib import Path

from app.services.workflow import engine, schema
from tests.test_workflow_data import stub_rows

EXAMPLE = json.loads(Path("app/services/workflow/examples/order_status.json").read_text(encoding="utf-8"))
ORDERS = [{"so_no": str(45200 + i), "po_no": f"PO-{i}", "fg_item_code": f"FG-{i}", "fg_description": "Pouch",
           "real_status": "Printing", "customer_name": "T"} for i in range(12)]


def lookup_in(rows, asked):
    async def look(rule, value):
        asked.append((rule["source"], value))
        code = value.upper().replace("SO", "").replace("PO-", "").strip()
        field = {"so": "so_no", "po": "po_no", "fg": "fg_item_code"}[rule["source"]]
        hit = [r for r in rows if r[field].upper() in (value.upper().strip(), code)]
        if not hit:
            return None
        r = hit[0]
        return {"value": r[field], "status": r["real_status"], "so": r["so_no"], "po": r["po_no"],
                "items": r["fg_item_code"], "count": "1", "reply": f"*SO {r['so_no']}* - {r['real_status']}"}
    return look


async def test_an_order_left_out_of_the_list_can_be_typed():
    graph = schema.parse(EXAMPLE)
    first = await engine.start(graph, data=stub_rows(ORDERS))
    shown = [i.title for i in first.messages[0].options.items]
    assert len(shown) == 10 and first.messages[0].options.footer  # "Not listed? Type your SO number."
    missing = next(r["so_no"] for r in ORDERS if r["so_no"] not in shown)
    asked: list = []
    turn = await engine.advance(graph, first.state, f"SO {missing}", data=stub_rows(ORDERS), lookup=lookup_in(ORDERS, asked))
    assert turn.stopped != "not_understood"
    assert turn.state.vars["so"] == missing and asked[0][0] == "so"


async def test_a_number_that_is_not_theirs_is_asked_again():
    graph = schema.parse(EXAMPLE)
    first = await engine.start(graph, data=stub_rows(ORDERS))
    turn = await engine.advance(graph, first.state, "99999", data=stub_rows(ORDERS), lookup=lookup_in(ORDERS, []))
    assert turn.stopped == "not_understood" and turn.state.node == "pick_so"


async def test_an_item_left_out_of_an_order_can_be_typed():
    items = [{"so_no": "45300", "po_no": "", "fg_item_code": f"FGI-{i:02d}", "fg_description": "Pouch",
              "real_status": "Printing", "customer_name": "T"} for i in range(12)]
    graph = schema.parse(EXAMPLE)
    start = await engine.start(graph, data=stub_rows(items))
    first = await engine.advance(graph, start.state, "45300", data=stub_rows(items))  # the order, then its items
    item_list = next(m for m in first.messages if m.options)
    shown = [i.title for i in item_list.options.items]
    assert len(shown) == 10
    missing = next(r["fg_item_code"] for r in items if r["fg_item_code"] not in shown)
    asked: list = []
    turn = await engine.advance(graph, first.state, missing.lower(), data=stub_rows(items), lookup=lookup_in(items, asked))
    assert turn.stopped != "not_understood" and turn.state.vars["item"] == missing
    assert [a[0] for a in asked] == ["fg"]


async def test_an_item_of_another_order_is_not_taken_for_this_one():
    items = [{"so_no": "45300", "po_no": "", "fg_item_code": f"FGI-{i:02d}", "fg_description": "Pouch",
              "real_status": "Printing", "customer_name": "T"} for i in range(12)]
    other = [{"so_no": "45999", "po_no": "", "fg_item_code": "FGZ-1", "fg_description": "Pouch",
              "real_status": "Dispatched", "customer_name": "T"}]
    graph = schema.parse(EXAMPLE)
    start = await engine.start(graph, data=stub_rows(items))
    first = await engine.advance(graph, start.state, "45300", data=stub_rows(items))
    turn = await engine.advance(graph, first.state, "FGZ-1", data=stub_rows(items), lookup=lookup_in(items + other, []))
    assert turn.stopped == "not_understood" and turn.state.node == "pick_item"
