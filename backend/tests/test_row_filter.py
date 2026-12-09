"""Order rows kept by panel: Panels must include Front (the real pouch report's values)."""
from app.services import row_filter

PANELS = (["Front+Back"] * 24 + ["Front+Back+Gusset"] * 22 + ["Gusset"] * 15 + ["Back"] * 15
          + ["Roll Form"] * 14 + ["Front+Gusset"] * 8 + ["Front"] * 7)
ROWS = [{"SO No.": str(i), "Panels": p} for i, p in enumerate(PANELS)]


def test_front_keeps_every_row_that_has_front_and_hides_the_rest():
    f = row_filter.apply(ROWS + [{"SO No.": "x", "Panels": ""}, {"SO No.": "y"}], "Panels", "Front")
    assert f.kept == 61 and f.left_out == 46
    assert {r["Panels"] for r in f.rows} == {"Front+Back", "Front+Back+Gusset", "Front+Gusset", "Front"}
    assert f.left_out_by_value == {"Gusset": 15, "Back": 15, "Roll Form": 14, "(blank)": 2}
    assert "61 of 107 rows kept - Panels must include Front" in f.note()


def test_order_capitals_and_spaces_do_not_matter():
    rows = [{"panels": "back + FRONT"}, {"panels": " front "}, {"panels": "Frontier"}]
    assert row_filter.apply(rows, " Panels ", ["front"]).kept == 2


def test_any_and_all_of_several_ticked_parts():
    assert row_filter.apply(ROWS, "Panels", "Front, Roll Form").kept == 75
    assert row_filter.apply(ROWS, "Panels", "Front, Gusset", mode="all").kept == 30


def test_off_when_nothing_is_ticked_and_a_missing_column_is_an_error():
    assert row_filter.apply(ROWS, "Panels", "").kept == len(ROWS)
    assert not row_filter.apply(ROWS, "", "Front").on
    f = row_filter.apply(ROWS, "Panel type", "Front")
    assert f.error and "Panel type" in f.error and f.kept == len(ROWS)


def test_choices_list_the_parts_with_row_counts():
    c = row_filter.choices(ROWS + [{"SO No.": "z", "Panels": ""}])
    assert "SO No." not in c  # every value different: not a filter column
    got = {x["value"]: x["rows"] for x in c["Panels"]["parts"]}
    assert got == {"Front": 61, "Back": 61, "Gusset": 45, "Roll Form": 14, "": 1}
    whole = {x["value"]: x["rows"] for x in c["Panels"]["values"]}
    assert whole["Front+Back"] == 24 and whole["Roll Form"] == 14 and whole[""] == 1


# ---------------- through the real import ----------------
import json  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from sqlalchemy import func, select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.jobs import order_refresh  # noqa: E402
from app.models import OrderCache  # noqa: E402

GEN = Path(__file__).parent / "_generated"
ORIGINAL = GEN / "orders_dummy.json"


def _rel(p: Path) -> str:
    return p.relative_to(Path(__file__).parent.parent).as_posix()


async def _real_orders() -> int:
    async with session_scope() as db:
        return await db.scalar(select(func.count()).select_from(OrderCache).where(OrderCache.is_test.isnot(True)))


@pytest.fixture
async def panelled(monkeypatch):
    doc = json.loads(ORIGINAL.read_text(encoding="utf-8"))
    cycle = ["Front+Back", "Back", "", "Roll Form"]
    for i, r in enumerate(doc["data"]):
        r["Panels"] = cycle[i % 4]
    path = GEN / "orders_panels.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    s = get_settings()
    monkeypatch.setattr(s, "orders_source", "file")
    monkeypatch.setattr(s, "orders_file_path", _rel(path))
    yield len(doc["data"]), sum(1 for i in range(len(doc["data"])) if i % 4 == 0)
    monkeypatch.setattr(s, "orders_filter_values", "")
    monkeypatch.setattr(s, "orders_file_path", _rel(ORIGINAL))
    assert (await order_refresh.run()).ok


async def test_refresh_keeps_only_front_rows_and_says_so(panelled, monkeypatch):
    total, with_front = panelled
    s = get_settings()
    monkeypatch.setattr(s, "orders_filter_column", "Panels")
    monkeypatch.setattr(s, "orders_filter_values", "Front")
    run = await order_refresh.run()
    assert run.ok, run.error
    assert await _real_orders() == with_front
    assert f"{with_front} of {total} rows kept - Panels must include Front" in run.warnings

    p = await order_refresh.test_fetch(s.model_copy())
    assert p.ok and p.mapped == with_front and p.row_filter["left_out"] == total - with_front
    assert {c["value"] for c in p.column_choices["Panels"]["parts"]} == {"Front", "Back", "Roll Form", ""}


async def test_a_filter_that_leaves_nothing_keeps_the_last_good_orders(panelled, monkeypatch):
    s = get_settings()
    assert (await order_refresh.run()).ok
    before = await _real_orders()
    monkeypatch.setattr(s, "orders_filter_column", "Panels")
    monkeypatch.setattr(s, "orders_filter_values", "Gusset")
    run = await order_refresh.run()
    assert not run.ok and "left no rows" in run.error
    assert await _real_orders() == before


def test_blank_rows_can_be_kept_for_items_without_panels():
    rows = [{"Panels": "Front+Back"}, {"Panels": "Back"}, {"Panels": ""}, {"Panels": None}, {"Item": "label"}]
    off = row_filter.apply(rows, "Panels", "Front")
    assert off.kept == 1 and off.left_out_by_value["(blank)"] == 3
    on = row_filter.apply(rows, "Panels", "Front", keep_blank=True)
    assert on.kept == 4 and on.kept_blank == 3 and on.left_out_by_value == {"Back": 1}
    assert "or be blank (3 blank kept)" in on.note()
    assert row_filter.apply(rows, "Panels", "Front, Gusset", mode="all", keep_blank=True).kept == 3  # blanks only


async def test_refresh_keeps_front_rows_and_rows_without_panels(panelled, monkeypatch):
    total, with_front = panelled
    blank = sum(1 for i in range(total) if i % 4 == 2)
    s = get_settings()
    monkeypatch.setattr(s, "orders_filter_column", "Panels")
    monkeypatch.setattr(s, "orders_filter_values", "Front")
    monkeypatch.setattr(s, "orders_filter_blank", "keep")
    run = await order_refresh.run()
    assert run.ok, run.error
    assert await _real_orders() == with_front + blank
    monkeypatch.setattr(s, "orders_filter_blank", "leave_out")


def test_every_kept_row_is_traced_to_the_url_it_came_from():
    from app.adapters.orders_base import FetchResult, map_rows
    from app.adapters.orders_http import source_name
    from app.jobs.order_refresh import by_source

    pouch = [{"SO No.": "1", "Customer Name": "A", "Real Status (PPC)": "x", "Panels": "Front"},
             {"SO No.": "1", "Customer Name": "A", "Real Status (PPC)": "x", "Panels": "Back"},
             {"SO No.": "2", "Customer Name": "B", "Real Status (PPC)": "x", "Panels": "Front+Back"}]
    label = [{"SO No.": "3", "Customer Name": "C", "Real Status (PPC)": "x"},
             {"SO No.": "", "Customer Name": "C", "Real Status (PPC)": "x"},  # no SO: skipped
             {"SO No.": "4", "Customer Name": "D", "Real Status (PPC)": "x"}]
    url = "https://x.example/api/data?reportId="
    fr = FetchResult(pouch + label, "test", sources=[{"name": source_name(url + "bom-pouch-open"), "url": url, "rows": 3},
                                                    {"name": source_name(url + "bom-label-sleeve-open"), "url": url, "rows": 3}])
    flt = row_filter.apply(fr.raw_rows, "Panels", "Front", keep_blank=True)
    mr = map_rows(flt.rows, {"so_no": "SO No.", "customer_name": "Customer Name", "real_status": "Real Status (PPC)"})
    per, names = by_source(fr, flt, mr)
    assert per[0] == {"name": "bom-pouch-open", "url": url, "fetched": 3, "left_out": 1, "skipped": 0, "kept": 2, "so": 2}
    assert per[1] == {"name": "bom-label-sleeve-open", "url": url, "fetched": 3, "left_out": 0, "skipped": 1, "kept": 2, "so": 2}
    assert names == ["bom-pouch-open", "bom-pouch-open", "bom-label-sleeve-open", "bom-label-sleeve-open"]
    assert [r.so_no for r in mr.rows] == ["1", "2", "3", "4"]


def test_a_source_with_one_origin_is_one_line():
    from app.adapters.orders_base import FetchResult, map_rows
    from app.jobs.order_refresh import by_source
    rows = [{"SO No.": "1", "Customer Name": "A", "Real Status (PPC)": "x"}]
    fr = FetchResult(rows, "file orders.xlsx")
    flt = row_filter.apply(rows, "", "")
    mr = map_rows(flt.rows, {"so_no": "SO No.", "customer_name": "Customer Name", "real_status": "Real Status (PPC)"})
    per, names = by_source(fr, flt, mr, "file orders.xlsx")
    assert per[0]["name"] == "file orders.xlsx" and per[0]["kept"] == 1 and names == ["file orders.xlsx"]


def test_a_line_in_an_open_and_an_archived_report_is_kept_once_with_the_open_status():
    """SO 34477 / FGSL4185 sat in both label reports; the customer must get the current status."""
    from app.adapters.orders_base import FetchResult, map_rows
    from app.jobs.order_refresh import by_source, drop_older_copies

    cols = {"so_no": "SO No.", "customer_name": "Customer Name", "real_status": "Real Status (PPC)", "fg_item_code": "FG Item Code"}
    def row(so, fg, st):
        return {"SO No.": so, "Customer Name": "N", "FG Item Code": fg, "Real Status (PPC)": st}
    archived = [row("34477", "FGSL4185", "DONE|Printing"), row("30000", "FGSL1", "DONE|Cutting")]
    current = [row("34477", "FGSL4185", "Slitting"), row("34477", "FGSL4183", "Printing")]
    # archived listed FIRST on purpose: the open report must still win
    fr = FetchResult(archived + current, "t", sources=[{"name": "bom-label-sleeve-archived", "url": "", "rows": 2},
                                                       {"name": "bom-label-sleeve-open", "url": "", "rows": 2}])
    flt = row_filter.apply(fr.raw_rows, "", "")
    mr = map_rows(flt.rows, cols)
    per, names = by_source(fr, flt, mr)
    rows, names = drop_older_copies(mr.rows, names, per)
    assert [(r.so_no, r.fg_item_code, r.real_status) for r in rows] == [
        ("30000", "FGSL1", "DONE|Cutting"), ("34477", "FGSL4185", "Slitting"), ("34477", "FGSL4183", "Printing")]
    assert per[0]["older_copy"] == 1 and per[0]["kept"] == 1 and per[1]["older_copy"] == 0 and per[1]["kept"] == 2


def test_two_open_reports_keep_the_first_url_and_one_report_is_left_alone():
    from app.jobs.order_refresh import drop_older_copies
    from types import SimpleNamespace as R
    a, b = R(so_no="1", fg_item_code="X", real_status="old"), R(so_no="1", fg_item_code="X", real_status="new")
    per = [{"name": "one", "kept": 1, "so": 1}, {"name": "two", "kept": 1, "so": 1}]
    rows, _ = drop_older_copies([b, a], ["one", "two"], per)
    assert rows == [b]
    same = [{"name": "one", "kept": 2, "so": 1}]
    rows, _ = drop_older_copies([a, b], ["one", "one"], same)
    assert rows == [a, b]  # inside one report nothing is merged
