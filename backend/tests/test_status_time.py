"""What a customer reads for a raw PPC status: the wording, since when in India time, once per item."""
from types import SimpleNamespace as R

import pytest

from app.services import status_names as sn
from app.services.workflow.lookup import _describe


def test_a_raw_status_becomes_words_and_a_readable_india_time():
    assert sn.with_time("WAIT|2026-12-06T11:26:59.138Z") == "Wait (since 6 Dec 2026, 4:56 PM)"
    assert sn.with_time("DONE|Printing") == "Done - Printing"
    assert sn.with_time("QUEUED|2026-11-24T05:02:34.498Z|2026-12-02T04:55:45.547Z") == "Queued (since 2 Dec 2026, 10:25 AM)"
    assert sn.with_time("WAIT|2026-12-06T11:26:59.138Z", "hi") == "Wait (6 Dec 2026, 4:56 PM से)"
    assert sn.with_time("") == "" and sn.with_time("Printing") == "Printing"


def test_the_same_item_twice_is_told_once_by_its_newest_row():
    old = R(so_no="34544", fg_item_code="FGLA17235", real_status="WAIT|2026-10-10T04:45:39.091Z", po_no="")
    new = R(so_no="34544", fg_item_code="FGLA17235", real_status="WAIT|2026-12-06T11:26:59.138Z", po_no="")
    got = _describe([old, new], "FGLA17235")
    assert got["status"] == "Wait (since 6 Dec 2026, 4:56 PM)"
    assert got["count"] == "1" and got["items"] == "FGLA17235"


def test_several_items_are_one_line_each():
    a = R(so_no="1", fg_item_code="FGA", real_status="DONE|Printing", po_no="")
    b = R(so_no="1", fg_item_code="FGB", real_status="WAIT|2026-12-06T11:26:59.138Z", po_no="")
    assert _describe([a, b], "1")["status"] == "• FGA: Done - Printing\n• FGB: Wait (since 6 Dec 2026, 4:56 PM)"


def test_rows_without_a_time_are_all_kept():
    a = R(so_no="1", fg_item_code="X", real_status="DONE|Pouching", po_no="")
    b = R(so_no="1", fg_item_code="X", real_status="HOLD", po_no="")
    assert sn.newest_per_item([a, b]) == [a, b]


@pytest.fixture
def restore_options():
    saved = sn.options()
    yield
    sn._options.clear()
    sn._options.update(saved)


def test_the_owner_chooses_date_only_or_no_time(restore_options):
    raw = "WAIT|2026-12-06T11:26:59.138Z"
    sn._options.update(time="date")
    assert sn.with_time(raw) == "Wait (since 6 Dec 2026)"
    sn._options.update(time="off")
    assert sn.with_time(raw) == "Wait"


def test_an_item_listed_twice_is_always_told_once_by_its_newest_row(restore_options):
    old = R(so_no="1", fg_item_code="X", real_status="WAIT|2026-10-10T04:45:39.091Z", po_no="")
    new = R(so_no="1", fg_item_code="X", real_status="WAIT|2026-12-06T11:26:59.138Z", po_no="")
    assert sn.newest_per_item([old, new]) == [new]
    sn._options.update(repeats="all")  # an old saved "every row" choice is ignored now
    assert sn.newest_per_item([old, new]) == [new]


@pytest.mark.asyncio
async def test_options_are_saved_and_a_bad_value_falls_back(restore_options):
    await sn.save({}, {"time": "date", "style": "nonsense", "repeats": "all"})
    assert {k: sn.options()[k] for k in ("time", "style")} == {"time": "date", "style": "short"}
    assert "repeats" not in sn.options()
    await sn.save({})  # wording saved alone keeps the options
    assert sn.options()["time"] == "date"
    sn._options.clear()
    await sn.load()
    assert {k: sn.options()[k] for k in ("time", "style")} == {"time": "date", "style": "short"}
    await sn.save({}, {})  # back to the defaults for the other tests


def test_the_owner_writes_their_own_line_per_language(restore_options):
    raw = "WAIT|2026-12-06T11:26:59.138Z"
    sn._options.update(time="custom", format={"en": "{status} - updated on {date} at {time}", "hi": "{status} - {date} {time} को अपडेट"})
    assert sn.with_time(raw) == "Wait - updated on 6 Dec 2026 at 4:56 PM"
    assert sn.with_time(raw, "hi") == "Wait - 6 Dec 2026 4:56 PM को अपडेट"
    assert sn.with_time(raw, "gu") == "Wait - updated on 6 Dec 2026 at 4:56 PM"  # no Gujarati line: English one
    assert sn.with_time("DONE|Printing") == "Done - Printing"  # no date from PPC: just the status
    sn._options.update(format={"en": "updated {date}"})
    assert sn.with_time(raw) == "Wait updated 6 Dec 2026"  # a line without {status} still names it


@pytest.mark.asyncio
async def test_own_lines_are_cleaned_and_saved(restore_options):
    await sn.save({}, {"time": "custom", "format": {"en": "  {status}\n since {date}  ", "hi": "", "xx": "ignored"}})
    assert sn.options()["format"] == {"en": "{status} since {date}"}
    await sn.save({}, {"time": "custom", "format": {}})
    assert sn.options()["format"] == {"en": "{status} (since {date}, {time})"}
    await sn.save({}, {})
