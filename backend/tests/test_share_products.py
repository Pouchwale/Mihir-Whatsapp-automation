"""Pouches, labels & sleeves: the owner picks which kinds of product customers are told about."""
from sqlalchemy import func, select

from app.adapters.orders_base import FetchResult
from app.config import get_settings
from app.db import session_scope
from app.jobs import order_refresh
from app.models import OrderCache
from app.services import products
from app.services import settings_store as store

URL = "https://x.example/api/data?reportId="
POUCH = [{"SO No.": "1", "Customer Name": "A", "FG Item Code": "P1", "Real Status (PPC)": "Printing"},
         {"SO No.": "2", "Customer Name": "B", "FG Item Code": "P2", "Real Status (PPC)": "Lamination"}]
LABEL = [{"SO No.": "3", "Customer Name": "C", "FG Item Code": "L1", "Real Status (PPC)": "Slitting"}]


class _Two:
    """A source with a pouch report and a labels & sleeves report, like the real four URLs."""

    def describe(self):
        return "http GET 2 URLs"

    async def fetch(self):
        return FetchResult(POUCH + LABEL, "http GET 2 URLs", raw=b"[]", suffix=".json",
                           sources=[{"name": "bom-pouch-open", "url": URL + "bom-pouch-open", "rows": 2},
                                    {"name": "bom-label-sleeve-open", "url": URL + "bom-label-sleeve-open", "rows": 1}])


async def _cached() -> dict[str, int]:
    async with session_scope() as db:
        rows = (await db.execute(select(OrderCache.source_name, func.count()).where(OrderCache.is_test.isnot(True))
                                 .group_by(OrderCache.source_name))).all()
    return {n: c for n, c in rows}


def test_the_kind_is_read_from_the_report_name():
    assert products.kind_of("bom-pouch-archived") == "pouch"
    assert products.kind_of("bom-label-sleeve-open") == "label_sleeve"
    assert products.kind_of("bom-sleeve-open") == "label_sleeve"
    assert products.kind_of("file orders.xlsx") == ""  # unknown: always shared


async def test_only_the_ticked_kind_reaches_the_cache(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(order_refresh, "get_source", lambda _s: _Two())
    monkeypatch.setattr(s, "orders_column_map", {"so_no": "SO No.", "customer_name": "Customer Name",
                                                 "fg_item_code": "FG Item Code", "real_status": "Real Status (PPC)"})
    monkeypatch.setattr(s, "orders_filter_column", "")

    monkeypatch.setattr(s, "orders_skip_products", "")
    assert (await order_refresh.run()).ok
    assert await _cached() == {"bom-pouch-open": 2, "bom-label-sleeve-open": 1}

    monkeypatch.setattr(s, "orders_skip_products", "label_sleeve")  # pouches only
    run = await order_refresh.run()
    assert run.ok, run.error
    assert await _cached() == {"bom-pouch-open": 2}
    assert "Not shared with customers: Labels & sleeves" in run.warnings
    import json
    per = {x["name"]: x for x in json.loads(run.sources)}
    assert per["bom-label-sleeve-open"]["not_shared"] == 1 and per["bom-label-sleeve-open"]["kept"] == 0
    assert per["bom-pouch-open"]["kept"] == 2

    monkeypatch.setattr(s, "orders_skip_products", "pouch")  # labels & sleeves only
    assert (await order_refresh.run()).ok
    assert await _cached() == {"bom-label-sleeve-open": 1}

    p = await order_refresh.test_fetch(s.model_copy())
    assert p.ok and p.mapped == 1


async def test_switching_off_every_kind_is_refused_and_names_are_checked():
    assert "orders_skip_products" in await store.save({"orders_skip_products": "pouch,label_sleeve"})
    assert "orders_skip_products" in await store.save({"orders_skip_products": "boxes"})
    assert await store.save({"orders_skip_products": " label_sleeve "}) == {}
    assert get_settings().orders_skip_products == "label_sleeve"
    assert await store.save({"orders_skip_products": ""}) == {}
    assert get_settings().orders_skip_products == ""
