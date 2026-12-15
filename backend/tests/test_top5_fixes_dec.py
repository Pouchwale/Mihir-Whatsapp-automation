"""The top five from the December review of the live code."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.jobs import order_refresh
from app.services import settings_store
from app.services.intent import regex_parse

pytestmark = pytest.mark.asyncio


# 1. one long message froze every chat
async def test_a_long_message_after_a_keyword_is_parsed_at_once():
    for text in ("Hi, PO" + "=" * 4000 + "\nthanks", "so" + " ." * 3000, "item code" + ":" * 5000 + "x"):
        t = time.perf_counter()
        regex_parse(text)
        assert time.perf_counter() - t < 0.2, text[:20]
    cases = {"SO number is 45231": ("45231", None, None), "so no: 45231": ("45231", None, None),
             "PO nambar 7781": (None, "7781", None), "SO no. = 45231": ("45231", None, None),
             "po no is 7781": (None, "7781", None), "item code: FGLA16651": (None, None, "FGLA16651"),
             "SO 34366 FGLA17310": ("34366", None, "FGLA17310"), "sales order : 45231": ("45231", None, None)}
    for text, want in cases.items():
        p = regex_parse(text)
        assert (p.so_no, p.po_no, p.fg_code) == want, text


# 3. an admin could clear an owner-only key by sending it empty
async def test_clearing_a_saved_owner_only_key_is_an_owner_change(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "smtp_password", "saved-secret")
    assert settings_store.owner_changes({"smtp_password": ""}) == ["smtp_password"]
    assert settings_store.owner_changes({"smtp_password": None}) == []  # the form's "keep"
    monkeypatch.setattr(s, "smtp_password", "")
    assert settings_store.owner_changes({"smtp_password": ""}) == []  # nothing there to clear


# 4. a broken page, or a sharp drop, must not replace the orders with a part of them
async def test_an_unreadable_next_page_fails_the_whole_load(monkeypatch):
    from app.adapters.orders_http import HttpSource

    url = "https://reports.example.com/orders"
    page1 = {"rows": [{"SO No": "1"}], "nextOffset": 500}
    src = HttpSource(get_settings())
    monkeypatch.setattr(src, "_download", _fake_download(url, page1))
    with pytest.raises(RuntimeError, match="not the usual JSON"):
        await src._download_all(url)


def _fake_download(url, page1):
    async def download(address=None, offset=None):
        if offset is None:
            return json.dumps(page1).encode(), "application/json"
        return b"<html>slow down</html>", "text/html"
    return download


async def test_a_report_that_suddenly_halves_is_refused_until_it_repeats(monkeypatch):
    order_refresh._drops.clear()
    last = SimpleNamespace(sources=json.dumps([{"name": "open", "fetched": 1000}]))

    class _Db:
        async def scalar(self, q):
            return last

    class _Scope:
        async def __aenter__(self):
            return _Db()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(order_refresh, "session_scope", lambda: _Scope())
    low = [{"name": "open", "fetched": 300}]
    for _ in range(order_refresh.DROP_CONFIRM - 1):
        with pytest.raises(ValueError, match="down from 1000"):
            await order_refresh._check_drop(low)
    await order_refresh._check_drop(low)  # the same for 15 minutes: believed
    await order_refresh._check_drop([{"name": "open", "fetched": 900}])  # a normal day: fine
