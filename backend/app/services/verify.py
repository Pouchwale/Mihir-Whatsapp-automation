"""Verification logic, spec section 5.4.

1. customer = customers.find(phone_e164 = waId)            none -> verify_failed
2. rows = orders_cache.where(so_no = SO) [or po_no = PO]   none -> not_found
3. keep rows that are this customer's: customer_name byte-exact, or customer_code when
   Settings match orders by code (see `owns`)
                                                            none -> log mismatch, verify_failed
4. one row -> real_status ; many -> ask FG, later filter by fg_item_code == given
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Customer, NameMismatchLog, NewCustomer, OrderCache

LookupKind = Literal["ok", "not_found", "mismatch"]


@dataclass
class Lookup:
    kind: LookupKind
    rows: list[OrderCache] = field(default_factory=list)
    so_no: str | None = None  # resolved SO (from PO if needed)


async def find_customer(db: AsyncSession, phone_e164: str) -> Customer | None:
    return await db.get(Customer, phone_e164)


def listed_orders(customer: Customer | None) -> list[str]:
    """The SO numbers the SAP export put on this customer's rows. Empty means the export has no SO
    column at all, and the older rule applies: what PPC holds under their name is theirs."""
    if customer is None or not getattr(customer, "so_numbers", None):
        return []
    try:
        got = json.loads(customer.so_numbers or "[]")
    except ValueError:
        return []
    return [str(x) for x in got if str(x).strip()] if isinstance(got, list) else []


def was_listed(customer: Customer | None, so_no: str | None) -> bool:
    """Is this SO one of theirs according to the customer list? Compared the lenient way a customer
    types it (case, spaces, dashes and an "SO" prefix all ignored)."""
    listed = listed_orders(customer)
    if not listed:
        return True  # no SO column in the export: this check is not in play
    wanted = set(key_variants(str(so_no or ""), "SO"))
    return any(set(key_variants(one, "SO")) & wanted for one in listed)


def by_code() -> bool:
    return get_settings().orders_match_by == "code"


async def customer_orders(db: AsyncSession, customer: Customer, *, listed_only: bool = False) -> list[OrderCache]:
    """All cached rows that belong to this customer (see `owns`). SQL equality may be collation-lenient
    on MySQL (case / trailing space), so every row is re-checked in Python.

    `listed_only` adds the second rule the workflows use: keep only the orders the SAP export put on
    this customer's own rows, so a workflow offers what BOTH data sets agree on. The built-in
    order-status bot does not ask for it - it works from the PPC table under their name, as it always
    has."""
    if by_code():
        code = _norm_code(customer.customer_code)
        if not code:
            return []
        rows = (await db.execute(select(OrderCache).where(func.upper(func.trim(OrderCache.customer_code)) == code))).scalars()
    else:
        if not customer.customer_name:
            return []
        rows = (await db.execute(select(OrderCache).where(OrderCache.customer_name == customer.customer_name))).scalars()
    kept = [r for r in rows if owns(customer, r)]
    if listed_only and listed_orders(customer):
        kept = [r for r in kept if was_listed(customer, r.so_no)]
    return kept


def owns(customer: Customer, row: OrderCache) -> bool:
    """Whether an order row is this customer's: the one check between a WhatsApp number and an order.

    By name (the default) the two names must be byte-identical. By code the two customer codes must
    be the same, ignoring case and surrounding spaces - a code is an identifier, not a spelling. Either
    way a blank value matches nothing, so a list with no name column can never make every order
    everybody's."""
    if by_code():
        mine = _norm_code(customer.customer_code)
        return bool(mine) and mine == _norm_code(row.customer_code)
    return name_matches(customer.customer_name, row.customer_name)


def _norm_code(code: str | None) -> str:
    return (code or "").strip().upper()


def name_matches(excel_name: str | None, api_name: str | None) -> bool:
    """Strict byte-for-byte equality. No trim, no case fold. Blank never matches blank."""
    if not excel_name or not api_name:
        return False
    return excel_name.encode("utf-8") == api_name.encode("utf-8")


async def lookup_orders(
    db: AsyncSession,
    customer: Customer,
    so_no: str | None = None,
    po_no: str | None = None,
    *,
    listed_only: bool = False,
    all_sos: bool = False,
) -> Lookup:
    """`all_sos`: a PO that covers several orders keeps the rows of every one of them (newest SO
    first), so the caller can ask which; otherwise only its newest order's rows."""
    if not so_no and not po_no:
        return Lookup("not_found")
    if listed_only and so_no and not was_listed(customer, so_no):
        # Not on their rows in the customer list. Whatever PPC says about that SO, a workflow using
        # this rule treats it as an order this number was never given.
        return Lookup("not_found")
    col, given, prefix = (OrderCache.so_no, so_no, "SO") if so_no else (OrderCache.po_no, po_no, "PO")
    rows = list((await db.execute(select(OrderCache).where(col == given))).scalars())
    if not rows:
        # lenient key match: ignore case, spaces, dashes and an optional SO/PO prefix ("po-7781" == "PO7781" == "7781")
        variants = key_variants(given, prefix)
        norm_col = func.upper(func.replace(func.replace(func.replace(col, "-", ""), " ", ""), "/", ""))
        rows = list((await db.execute(select(OrderCache).where(norm_col.in_(variants)))).scalars())
    if not rows:
        return Lookup("not_found")

    kept = [r for r in rows if owns(customer, r)]
    if not kept:
        # log every distinct name (or code) we saw for this SO, so the owner can see why it was refused
        code = by_code()
        seen: set[str] = set()
        for r in rows:
            theirs = f"code {r.customer_code or '(blank)'}" if code else r.customer_name
            if theirs in seen:
                continue
            seen.add(theirs)
            db.add(
                NameMismatchLog(
                    phone_e164=customer.phone_e164,
                    excel_name=f"code {customer.customer_code or '(blank)'}" if code else customer.customer_name,
                    api_name=theirs,
                    so_no=r.so_no,
                )
            )
        await db.flush()
        return Lookup("mismatch", rows=[], so_no=rows[0].so_no)

    if not so_no:
        # a PO can cover several orders: newest SO first, and only the ones on their rows
        kept.sort(key=lambda r: (0, -int(r.so_no)) if (r.so_no or "").isdigit() else (1, r.so_no or ""))
        if listed_only:
            kept = [r for r in kept if was_listed(customer, r.so_no)]
            if not kept:
                return Lookup("not_found")  # found by PO number, but that SO is not on their rows either
    resolved_so = kept[0].so_no
    if not so_no and not all_sos:
        kept = [r for r in kept if r.so_no == resolved_so]
    return Lookup("ok", rows=kept, so_no=resolved_so)


def _norm_key(s: str | None) -> str:
    return re.sub(r"[\s\-/]", "", (s or "")).upper()


def key_variants(given: str, prefix: str) -> list[str]:
    """Normalized forms to compare against: with and without the type prefix."""
    n = _norm_key(given)
    bare = n[len(prefix):] if n.startswith(prefix) else n
    return sorted({n, bare, prefix + bare} - {""})


def filter_fg(rows: list[OrderCache], fg_code: str) -> list[OrderCache]:
    """Exact match first (spec); then lenient (case / dash / 'FG' prefix insensitive).
    Rows are already restricted to the verified customer's own SO, so leniency here is safe."""
    exact = [r for r in rows if (r.fg_item_code or "") == fg_code]
    if exact:
        return exact
    variants = set(key_variants(fg_code, "FG"))
    return [r for r in rows if _norm_key(r.fg_item_code) in variants]


async def find_new_customer(db: AsyncSession, phone_e164: str) -> NewCustomer | None:
    """A number that signed up through a workflow (Data -> New customers). It never grants access to
    orders: those are matched only against the customer Excel."""
    return await db.get(NewCustomer, phone_e164)


_NAME_KEYS = ("company", "company_name", "business", "business_name", "firm", "name", "full_name")


def new_customer_name(row: NewCustomer) -> str:
    """The name to greet a new customer by: what they told the workflow, else their WhatsApp name."""
    try:
        details = json.loads(row.details or "{}")
    except ValueError:
        details = {}
    if isinstance(details, dict):
        for key in _NAME_KEYS:
            got = str(details.get(key) or "").strip()
            if got:
                return got[:120]
    return (row.whatsapp_name or "").strip()
