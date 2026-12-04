"""Test customers and orders typed in on the dashboard: the bot sees them, imports keep them."""
from __future__ import annotations

from httpx import ASGITransport, AsyncClient

from app.db import session_scope
from app.jobs import customer_sync, order_refresh
from app.main import app
from app.models import Customer
from app.services import verify
from tests.flow import MEHTA, send

H = {"X-Admin-Key": "test-admin"}
TESTER = "917777777777"


def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def test_test_data_is_used_by_the_bot_and_survives_imports():
    async with client() as c:
        try:
            r = await c.post("/admin/api/test-data/customers", headers=H,
                             json={"phone": "77777 77777", "name": "Tester Pouches", "code": "T-1"})
            assert r.status_code == 200, r.text
            assert r.json()["phone"] == TESTER

            # refused: a real customer's number, a duplicate, a bad number
            r = await c.post("/admin/api/test-data/customers", headers=H, json={"phone": MEHTA, "name": "X"})
            assert r.status_code == 409 and "real customer" in r.json()["detail"]
            assert (await c.post("/admin/api/test-data/customers", headers=H,
                                 json={"phone": TESTER, "name": "Again"})).status_code == 409
            assert (await c.post("/admin/api/test-data/customers", headers=H,
                                 json={"phone": "12345", "name": "Bad"})).status_code == 400

            r = await c.post("/admin/api/test-data/orders", headers=H, json={
                "phone": TESTER, "so_no": "99001", "fg_item_code": "FG-T1", "fg_description": "Test pouch",
                "real_status": "In printing"})
            assert r.status_code == 200, r.text
            oid = r.json()["id"]
            # an SO that is already in the real order table is refused
            r = await c.post("/admin/api/test-data/orders", headers=H,
                             json={"phone": TESTER, "so_no": "45231", "real_status": "x"})
            assert r.status_code == 409
            # an order needs a test customer
            r = await c.post("/admin/api/test-data/orders", headers=H,
                             json={"phone": MEHTA, "so_no": "99002", "real_status": "x"})
            assert r.status_code == 400

            # both imports run: the real rows are replaced, the test rows stay
            assert (await customer_sync.run()).ok
            assert (await order_refresh.run()).ok
            data = (await c.get("/admin/api/test-data", headers=H)).json()
            assert [x["phone"] for x in data["customers"]] == [TESTER]
            assert [x["so_no"] for x in data["orders"]] == ["99001"] and data["orders"][0]["phone"] == TESTER
            assert data["real"]["customers"] > 0 and data["real"]["orders"] > 0

            # the bot links them like real data
            async with session_scope() as db:
                me = await db.get(Customer, TESTER)
                rows = await verify.customer_orders(db, me)
                assert [r.so_no for r in rows] == ["99001"] and rows[0].real_status == "In printing"
            r = await send(TESTER, "hi")
            assert r.outcome == "ask_language", r

            # a status change, as a real refresh would bring
            r = await c.put(f"/admin/api/test-data/orders/{oid}", headers=H, json={
                "phone": TESTER, "so_no": "99001", "fg_item_code": "FG-T1", "real_status": "Dispatched"})
            assert r.status_code == 200 and r.json()["real_status"] == "Dispatched"

            # Browse data marks them
            listed = (await c.get("/admin/api/customers?q=Tester", headers=H)).json()
            assert listed and listed[0]["is_test"] is True
        finally:
            r = await c.delete("/admin/api/test-data", headers=H)
            assert r.status_code == 200
        assert (await c.get("/admin/api/test-data", headers=H)).json()["customers"] == []


async def test_removing_a_test_customer_takes_its_orders():
    async with client() as c:
        assert (await c.post("/admin/api/test-data/customers", headers=H,
                             json={"phone": "916666666666", "name": "Gone Soon"})).status_code == 200
        assert (await c.post("/admin/api/test-data/orders", headers=H,
                             json={"phone": "916666666666", "so_no": "99100", "real_status": "Ready"})).status_code == 200
        r = await c.delete("/admin/api/test-data/customers/916666666666", headers=H)
        assert r.status_code == 200 and r.json()["orders_removed"] == 1
        data = (await c.get("/admin/api/test-data", headers=H)).json()
        assert data["customers"] == [] and data["orders"] == []
