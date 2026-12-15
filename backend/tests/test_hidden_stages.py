"""Stages the owner chose not to show customers read as one general wording instead."""
from __future__ import annotations

from types import SimpleNamespace as R

import pytest

from app.services import auto_updates
from app.services import status_names as sn
from app.services.workflow import lookup


@pytest.fixture
def hide():
    saved = sn.options()
    sn._options.update(hidden=["DONE|Doctoring", "QUEUED"])
    yield
    sn._options.clear()
    sn._options.update(saved)


def test_a_hidden_stage_reads_the_general_wording_without_its_date(hide):
    assert sn.with_time("DONE|Doctoring") == "In production"
    assert sn.with_time("QUEUED|2026-11-24T05:02:34.498Z", "hi") == "उत्पादन में"
    assert sn.with_time("DONE|Printing") == "Done - Printing"  # a shown stage is untouched
    sn._options.update(hidden_text={"en": "Being made"})
    assert sn.with_time("DONE|Doctoring", "gu") == "Being made"  # no Gujarati: the English wording


def test_an_order_reply_never_names_a_hidden_stage(hide):
    rows = [R(so_no="1", fg_item_code="A", real_status="DONE|Doctoring", po_no=""),
            R(so_no="1", fg_item_code="B", real_status="DONE|Printing", po_no="")]
    text = lookup._describe(rows, "1", "en")["status"]
    assert "Doctoring" not in text and "In production" in text and "Printing" in text


def test_moving_between_hidden_stages_sends_no_auto_update(hide):
    auto_updates._cfg["watch"] = ["real_status"]
    k = ("1", "", "A")
    row = lambda s: {"so_no": "1", "real_status": s, "customer_name": "x"}  # noqa: E731
    assert auto_updates.compare({k: row("QUEUED|2026-11-24")}, {k: row("DONE|Doctoring")}) == []
    assert len(auto_updates.compare({k: row("DONE|Doctoring")}, {k: row("DONE|Printing")})) == 1


@pytest.mark.asyncio
async def test_hidden_stages_are_saved_and_cleaned(hide):
    await sn.save({}, {"hidden": ["DONE|Doctoring|2026-12-01T10:00:00Z", "", "QUEUED"], "hidden_text": {"en": "  In   progress "}})
    got = sn.options()
    assert got["hidden"] == ["DONE|Doctoring", "QUEUED"] and got["hidden_text"] == {"en": "In progress"}
    await sn.save({}, {})
    assert sn.options()["hidden"] == [] and sn.options()["hidden_text"]["en"] == "In production"


# ---- stages that send no auto-update, and hidden stages that show no status at all ----
def _row(s):
    return {"so_no": "1", "real_status": s, "customer_name": "x"}


def test_a_quiet_stage_sends_no_auto_update_but_still_shows(hide):
    auto_updates._cfg["watch"] = ["real_status"]
    sn._options.update(quiet=["DONE|Slitting"])
    k = ("1", "", "A")
    assert auto_updates.compare({k: _row("DONE|Printing")}, {k: _row("DONE|Slitting|2026-12-01")}) == []
    assert len(auto_updates.compare({k: _row("DONE|Slitting")}, {k: _row("DONE|Pouching")})) == 1  # out of it: sent
    assert sn.with_time("DONE|Slitting") == "Done - Slitting"  # asked for, it is shown as usual


def test_a_hidden_stage_can_show_no_status_at_all(hide):
    auto_updates._cfg["watch"] = ["real_status"]
    sn._options.update(hidden_text={})
    assert sn.with_time("DONE|Doctoring|2026-12-01T10:00:00Z") == "" and sn.with_time("QUEUED", "hi") == ""
    rows = [R(so_no="1", fg_item_code="A", real_status="DONE|Doctoring", po_no=""),
            R(so_no="1", fg_item_code="B", real_status="DONE|Printing", po_no="")]
    assert lookup._describe(rows, "1", "en")["status"] == "• A\n• B: Done - Printing"
    assert sn.order_reply("1", "A", "", "", "", "en") == "*SO 1 · A*"
    k = ("1", "", "A")  # a shown stage going quiet-and-blank tells the customer nothing: not sent
    assert auto_updates.compare({k: _row("DONE|Printing")}, {k: _row("DONE|Doctoring")}) == []
    assert len(auto_updates.compare({k: _row("DONE|Doctoring")}, {k: _row("DONE|Printing")})) == 1


def test_the_built_in_reply_drops_its_status_line_when_there_is_none():
    from app.services.replies import ReplyContext, render_text
    text = "Order: SO {so_no}\nReal Status: {real_status}\n\nThanks"
    assert render_text(text, "en", ReplyContext(so_no="1", real_status="")) == "Order: SO 1\n\nThanks"
    assert "Real Status: Wait" in render_text(text, "en", ReplyContext(so_no="1", real_status="Wait"))


@pytest.mark.asyncio
async def test_quiet_and_no_status_are_saved(hide):
    await sn.save({}, {"quiet": ["DONE|Slitting|2026-12-01", ""], "hidden_text": {"en": "", "hi": " ", "gu": ""}})
    got = sn.options()
    assert got["quiet"] == ["DONE|Slitting"] and got["hidden_text"] == {} and sn.hidden_text("en") == ""
    await sn.save({}, {"hidden_text": {"en": "", "hi": "बन रहा है", "gu": ""}})
    assert sn.hidden_text("hi") == "बन रहा है" and sn.hidden_text("en") == "In production"  # one box left: the rest default
    await sn.save({}, {})
    assert sn.options()["quiet"] == [] and sn.hidden_text("en") == "In production"
