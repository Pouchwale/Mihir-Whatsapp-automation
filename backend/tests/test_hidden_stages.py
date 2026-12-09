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
