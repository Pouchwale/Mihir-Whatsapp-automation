"""The Latest updates log can be searched and filtered by result, what changed and India-time dates."""
from __future__ import annotations

import json
from datetime import datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.db import session_scope
from app.main import app
from app.models import OrderUpdate

H = {"X-Admin-Key": "test-admin"}


def _change(field, old, new):
    return json.dumps([{"field": field, "label": field, "old": old, "new": new}], ensure_ascii=False)


@pytest.fixture
async def log_rows():
    rows = [
        # 13 Dec, 20:00 India = 14:30 UTC; 14 Dec, 01:00 India = 13 Dec 19:30 UTC
        OrderUpdate(so_no="770001", fg_item_code="FGP07823", customer_name="Pond Pearl Foods", status="no_number",
                    signature="lf1", changes=_change("real_status", "DONE|Slitting", "DONE|Pouching"),
                    created_at=datetime(2026, 12, 13, 14, 30)),
        OrderUpdate(so_no="770002", fg_item_code="FGX1", customer_name="Mehta Foods", status="sent",
                    signature="lf2", changes=_change("fg_description", "Old label", "New label"),
                    created_at=datetime(2026, 12, 13, 19, 30)),
        OrderUpdate(so_no="770003", fg_item_code="FGX2", customer_name="Mehta Foods", status="held", is_new=True,
                    signature="lf3", changes="[]", created_at=datetime(2026, 12, 13, 19, 30)),
    ]
    async with session_scope() as db:
        db.add_all(rows)
    yield
    async with session_scope() as db:
        await db.execute(delete(OrderUpdate).where(OrderUpdate.so_no.in_(["770001", "770002", "770003"])))


async def _log(**params):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/admin/api/auto-updates/log", headers=H, params=params)
    assert r.status_code == 200
    return r.json()


async def test_find_result_change_and_dates(log_rows):
    sos = lambda got: sorted(i["so_no"] for i in got["items"] if i["so_no"].startswith("7700"))  # noqa: E731
    assert sos(await _log(q="pond pearl")) == ["770001"]
    assert sos(await _log(q="pouching")) == ["770001"]          # a stage it moved to
    assert sos(await _log(q="Mehta FGX2")) == ["770003"]        # every word must match
    assert sos(await _log(q="7700", status="sent,held")) == ["770002", "770003"]
    assert sos(await _log(q="7700", change="real_status")) == ["770001"]
    assert sos(await _log(q="7700", change="new")) == ["770003"]
    assert sos(await _log(q="7700", **{"from": "2026-12-14", "to": "2026-12-14"})) == ["770002", "770003"]
    assert sos(await _log(q="7700", **{"from": "2026-12-13", "to": "2026-12-13"})) == ["770001"]
    got = await _log(q="7700")
    assert got["counts"]["no_number"] >= 1 and got["counts"]["held"] >= 1 and got["total"] >= 3


async def test_paging(log_rows):
    first = await _log(q="7700", limit=2)
    rest = await _log(q="7700", limit=2, offset=2)
    assert len(first["items"]) == 2 and first["total"] >= 3
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in rest["items"]}
