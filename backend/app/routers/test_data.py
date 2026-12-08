"""Test customers and orders, typed in on the dashboard so the bot can be tried without touching the
real customer list or order table.

They live in the same tables the bot reads (`customers`, `orders_cache`) with `is_test` set, so the bot,
the workflows and Browse data treat them exactly like real rows. The order refresh and the daily
customer import replace only the real rows. A real customer that arrives with the same number as a
test customer replaces it.

  GET    /admin/api/test-data                   every test customer and test order
  POST   /admin/api/test-data/customers         add one
  DELETE /admin/api/test-data/customers/{phone} remove one, and its test orders
  POST   /admin/api/test-data/orders            add an order line for a test customer
  PUT    /admin/api/test-data/orders/{id}       change it (e.g. the status - auto updates treat it like a real change)
  DELETE /admin/api/test-data/orders/{id}       remove one
  DELETE /admin/api/test-data                   remove all test data
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import Customer, OrderCache, utcnow
from ..security import require_admin
from ..services import auto_updates
from ..utils.phone import normalize_phone

router = APIRouter(prefix="/admin/api/test-data", dependencies=[Depends(require_admin)])


def _text(v: str | None, limit: int) -> str:
    return " ".join((v or "").split())[:limit]


def _customer(c: Customer) -> dict:
    return {"phone": c.phone_e164, "name": c.customer_name, "code": c.customer_code or "",
            "added_at": c.imported_at.isoformat() if c.imported_at else None}


def _order(r: OrderCache, owner: Customer | None) -> dict:
    return {"id": r.id, "phone": owner.phone_e164 if owner else "", "customer_name": r.customer_name,
            "customer_code": r.customer_code or "", "so_no": r.so_no, "po_no": r.po_no or "",
            "fg_item_code": r.fg_item_code or "", "fg_description": r.fg_description or "",
            "real_status": r.real_status or "", "added_at": r.fetched_at.isoformat() if r.fetched_at else None}


async def _test_customers(db: AsyncSession) -> list[Customer]:
    return list((await db.execute(select(Customer).where(Customer.is_test.is_(True))
                                  .order_by(Customer.customer_name))).scalars())


def _owner_of(row: OrderCache, customers: list[Customer]) -> Customer | None:
    by_code = get_settings().orders_match_by == "code"
    for c in customers:
        if by_code and (c.customer_code or "").strip().upper() == (row.customer_code or "").strip().upper():
            return c
        if not by_code and c.customer_name == row.customer_name:
            return c
    return None


@router.get("")
async def listing(db: AsyncSession = Depends(get_db)):
    customers = await _test_customers(db)
    orders = (await db.execute(select(OrderCache).where(OrderCache.is_test.is_(True))
                               .order_by(OrderCache.so_no, OrderCache.fg_item_code))).scalars()
    real_customers = await db.scalar(select(func.count()).select_from(Customer).where(Customer.is_test.isnot(True)))
    real_orders = await db.scalar(select(func.count()).select_from(OrderCache).where(OrderCache.is_test.isnot(True)))
    return {"customers": [_customer(c) for c in customers],
            "orders": [_order(r, _owner_of(r, customers)) for r in orders],
            "match_by": get_settings().orders_match_by,
            "real": {"customers": real_customers or 0, "orders": real_orders or 0}}


class CustomerIn(BaseModel):
    phone: str
    name: str
    code: str = ""


@router.post("/customers")
async def add_customer(body: CustomerIn, db: AsyncSession = Depends(get_db)):
    pr = normalize_phone(body.phone)
    if not pr.ok:
        raise HTTPException(400, f"That WhatsApp number does not look right ({pr.reason}). Use 10 digits, or 91 and 10 digits.")
    name, code = _text(body.name, 255), _text(body.code, 20)
    if not name:
        raise HTTPException(400, "Give the customer a name.")
    if get_settings().orders_match_by == "code" and not code:
        raise HTTPException(400, "Orders are matched to customers by code (Settings), so a customer code is needed.")
    existing = await db.get(Customer, pr.phone)
    if existing is not None:
        raise HTTPException(409, "That number is already a test customer." if existing.is_test else
                            f"That number is a real customer from your customer list ({existing.customer_name}). "
                            "Use another number for testing.")
    row = Customer(phone_e164=pr.phone, customer_name=name, customer_code=code or None, raw_contact="test data",
                   is_test=True, imported_at=utcnow())
    db.add(row)
    await db.flush()
    return _customer(row)


@router.delete("/customers/{phone}")
async def remove_customer(phone: str, db: AsyncSession = Depends(get_db)):
    row = await db.get(Customer, phone)
    if row is None or not row.is_test:
        raise HTTPException(404, "No test customer with that number.")
    others = [c for c in await _test_customers(db) if c.phone_e164 != phone]
    orders = (await db.execute(select(OrderCache).where(OrderCache.is_test.is_(True)))).scalars().all()
    removed = 0
    for r in orders:  # their test orders go too, unless another test customer shares the name / code
        if _owner_of(r, [row]) is not None and _owner_of(r, others) is None:
            await db.delete(r)
            removed += 1
    await db.delete(row)
    return {"ok": True, "orders_removed": removed}


class OrderIn(BaseModel):
    phone: str  # which test customer
    so_no: str
    po_no: str = ""
    fg_item_code: str = ""
    fg_description: str = ""
    real_status: str


def _order_values(body: OrderIn) -> dict:
    so = _text(body.so_no, 50)
    status = _text(body.real_status, 100)
    if not so:
        raise HTTPException(400, "Give the order an SO number.")
    if not status:
        raise HTTPException(400, "Give the order a status - it is what the bot tells the customer.")
    return {"so_no": so, "po_no": _text(body.po_no, 50) or None, "fg_item_code": _text(body.fg_item_code, 50) or None,
            "fg_description": _text(body.fg_description, 255) or None, "real_status": status}


async def _check_so(db: AsyncSession, so: str) -> None:
    clash = await db.scalar(select(OrderCache).where(func.upper(OrderCache.so_no) == so.upper(),
                                                     OrderCache.is_test.isnot(True)).limit(1))
    if clash is not None:
        raise HTTPException(409, f"SO {so} is already in your real order table. Use another SO number for testing.")


async def _test_customer(db: AsyncSession, phone: str) -> Customer:
    pr = normalize_phone(phone)
    row = await db.get(Customer, pr.phone) if pr.ok else None
    if row is None or not row.is_test:
        raise HTTPException(400, "Pick one of your test customers for this order.")
    return row


@router.post("/orders")
async def add_order(body: OrderIn, db: AsyncSession = Depends(get_db)):
    owner = await _test_customer(db, body.phone)
    values = _order_values(body)
    await _check_so(db, values["so_no"])
    row = OrderCache(**values, customer_name=owner.customer_name, customer_code=owner.customer_code,
                     connection_status="test data", is_test=True, fetched_at=utcnow())
    db.add(row)
    await db.flush()
    await db.commit()  # the update below is sent from its own session, which must see this line
    await auto_updates.test_order_changed(None, row)
    return _order(row, owner)


@router.put("/orders/{order_id}")
async def edit_order(order_id: int, body: OrderIn, db: AsyncSession = Depends(get_db)):
    row = await db.get(OrderCache, order_id)
    if row is None or not row.is_test:
        raise HTTPException(404, "No test order with that id.")
    owner = await _test_customer(db, body.phone)
    values = _order_values(body)
    await _check_so(db, values["so_no"])
    before = auto_updates.values_of(row)
    for k, v in values.items():
        setattr(row, k, v)
    row.customer_name, row.customer_code, row.fetched_at = owner.customer_name, owner.customer_code, utcnow()
    await db.commit()  # the update below is sent from its own session, which must see the change
    await auto_updates.test_order_changed(before, row)
    return _order(row, owner)


@router.delete("/orders/{order_id}")
async def remove_order(order_id: int, db: AsyncSession = Depends(get_db)):
    row = await db.get(OrderCache, order_id)
    if row is None or not row.is_test:
        raise HTTPException(404, "No test order with that id.")
    await db.delete(row)
    return {"ok": True}


@router.delete("")
async def remove_all(db: AsyncSession = Depends(get_db)):
    orders = (await db.execute(delete(OrderCache).where(OrderCache.is_test.is_(True)))).rowcount
    customers = (await db.execute(delete(Customer).where(Customer.is_test.is_(True)))).rowcount
    return {"ok": True, "customers_removed": customers, "orders_removed": orders}
