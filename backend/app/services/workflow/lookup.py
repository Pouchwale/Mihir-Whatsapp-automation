"""Checking a customer's answer against the business's own data: an SO number, a PO number, an item
code or their customer code.

Exactly the rules the order-status bot uses, because it is the same data: a number that is not in
the customer list has nothing to check, orders are matched on the byte-exact company name from the
customer Excel, and only the real status is ever handed back - never the internal connection status,
and never another company's order, whatever was typed.

One rule is stricter here than in the built-in bot: when the SAP export lists an SO on each row, a
workflow offers and answers ONLY the orders both data sets agree on (`listed_only=True`).
"""
from __future__ import annotations

from .. import status_names
from ..intent import regex_parse
from ..menus import so_sort_key
from ..verify import customer_orders, filter_fg, find_customer, lookup_orders
from ...columns import read_extra
from .schema import DATA_FIELDS, DATA_OPS, DATA_SOURCES, LOOKUP_SOURCES, data_fields


async def _lang(db, phone: str) -> str:
    """The language this customer chose, for the status wording."""
    from ...models import Session

    s = await db.get(Session, phone)
    return (s.language if s is not None else "") or "en"


async def find(db, phone: str, source: str, value: str, so: str = "") -> dict[str, str] | None:
    """What the answer refers to, or None when it is not this customer's. The dict's "value" is the
    code as the business writes it; the rest are saved beside the answer ({order_status}, ...).

    `so` keeps an item code to that one order: the same item reordered is on a newer SO too, and a
    customer who picked it inside one order asked about that order only."""
    if source not in LOOKUP_SOURCES or not phone:
        return None
    customer = await find_customer(db, phone)
    if customer is None:
        return None
    said = (value or "").strip()
    if not said:
        return None
    parsed = regex_parse(said, use_labels=False)
    bare = parsed.bare_codes[0] if parsed.bare_codes else ""

    if source in ("so", "po"):
        code = (parsed.so_no if source == "so" else parsed.po_no) or bare or said
        found = await lookup_orders(db, customer, listed_only=True, all_sos=(source == "po"),
                                    **({"so_no": code} if source == "so" else {"po_no": code}))
        if found.kind != "ok" or not found.rows:
            return None
        rows = found.rows
        if so and source == "po":  # one PO can span several orders: this one only
            rows = [r for r in rows if _norm(r.so_no) == _norm(so)]
            if not rows:
                return None
        return _describe(rows, found.so_no if source == "so" else (rows[0].po_no or code), await _lang(db, phone))

    if source == "fg":
        code = parsed.fg_code or bare or said
        rows = filter_fg(await customer_orders(db, customer, listed_only=True), code)
        if so:
            rows = [r for r in rows if _norm(r.so_no) == _norm(so)]
        return _describe(rows, rows[0].fg_item_code or code, await _lang(db, phone)) if rows else None

    # customer_code: the code on file for THIS number, so it proves who is writing
    mine = _norm(customer.customer_code)
    if mine and _norm(said) == mine:
        return {"value": customer.customer_code or said, "name": customer.customer_name}
    return None


def _status_part(row, lang: str) -> str:
    """": Waiting (since ...)" after a line's name, or nothing for a stage that shows no status."""
    text = status_names.with_time(row.real_status, lang)
    return f": {text}" if text else ""


def _describe(rows, value, lang: str = "en") -> dict[str, str]:
    """What a checked answer refers to. {status} is what the customer reads: the worded status with
    since when, once per item (the newest row of an item that appears more than once)."""
    rows = status_names.newest_per_item(rows)
    items = list(dict.fromkeys(r.fg_item_code for r in rows if r.fg_item_code))
    several_sos = len({r.so_no for r in rows}) > 1  # e.g. an item code that is in two orders
    if len(rows) == 1:
        status = status_names.with_time(rows[0].real_status, lang)
    elif several_sos:
        status = "\n".join(f"• SO {r.so_no}" + (f" · {r.fg_item_code}" if r.fg_item_code else "")
                           + _status_part(r, lang) for r in rows[:10])
    else:
        status = "\n".join(f"• {r.fg_item_code or r.so_no}{_status_part(r, lang)}" for r in rows[:10])
    so = rows[0].so_no or ""
    po = next((r.po_no for r in rows if getattr(r, "po_no", "")), "")  # the line that has one
    desc = (getattr(rows[0], "fg_description", "") or "") if len(items) == 1 else ""
    return {"value": str(value), "status": status, "so": so, "po": po, "items": ", ".join(items), "count": str(len(rows)),
            "description": desc,
            "sos": ", ".join(sorted({r.so_no for r in rows if r.so_no}, key=so_sort_key)),  # newest first
            "reply": status_names.order_reply("" if several_sos else so, ", ".join(items), po, desc, status, lang)}


def _norm(code: str | None) -> str:
    return "".join((code or "").split()).casefold()


# ---------------- "Find in your data" ----------------
async def find_rows(db, phone: str, spec: dict) -> list[dict[str, str]] | None:
    """The rows a data step asked for - always this customer's own, never anybody else's.

    None means this number is not in the customer list at all; [] means nothing matched. Both take
    the step's "Nothing found" exit; the difference only matters to the log."""
    source = str(spec.get("source") or "")
    if source not in DATA_SOURCES or not phone:
        return None
    customer = await find_customer(db, phone)
    if customer is None:
        return None
    if source == "customer":
        rows = [{"customer_code": customer.customer_code or "", "customer_name": customer.customer_name or "",
                 **read_extra(customer.extra, data_fields("customer")[len(DATA_FIELDS["customer"]):])}]
    else:
        rows = _group(await _matching(db, customer, spec), str(spec.get("group") or "so"), await _lang(db, phone))
    kept = [r for r in rows if _passes(r, spec.get("filter") or [])]  # filters compare the raw status
    for r in kept:
        if "_status_text" in r:
            r["real_status"] = r.pop("_status_text")  # what the customer reads
    try:
        limit = int(spec.get("limit") or 0)
    except (TypeError, ValueError):
        limit = 0
    out = _sorted(kept, str(spec.get("sort") or "newest"), limit)
    for r in out:
        r.pop("_when", None)
    return out


async def _matching(db, customer, spec: dict) -> list:
    """The order rows to work from: all of this customer's, or the ones a code points at."""
    find = str(spec.get("find") or "all")
    said = str(spec.get("match") or "").strip()
    if find == "all":
        return await customer_orders(db, customer, listed_only=True)
    if not said:
        return []
    parsed = regex_parse(said, use_labels=False)
    bare = parsed.bare_codes[0] if parsed.bare_codes else ""
    if find in ("so", "po"):
        code = (parsed.so_no if find == "so" else parsed.po_no) or bare or said
        found = await lookup_orders(db, customer, listed_only=True, all_sos=(find == "po"),  # every order on the PO
                                    **({"so_no": code} if find == "so" else {"po_no": code}))
        return found.rows if found.kind == "ok" else []
    if find == "fg":
        return filter_fg(await customer_orders(db, customer, listed_only=True), parsed.fg_code or bare or said)
    return []


def _project(row) -> dict[str, str]:
    """One order row, cut down to what a customer may see.

    connection_status is not here and must never be added: it is the internal status, and this is the
    only door between the order table and a workflow. The owner's added columns come from `extra`,
    and only the ones still configured."""
    own = DATA_FIELDS["orders"]
    out = {f: str(getattr(row, f, "") or "") for f in own}
    added = data_fields("orders")[len(own):]
    return {**out, **read_extra(getattr(row, "extra", None), added)} if added else out


def _group(rows: list, how: str, lang: str = "en") -> list[dict[str, str]]:
    """One row per order (the default, as the order-status bot lists them), or one per order line.
    An item that appears more than once counts once, by its newest row. real_status stays raw for the
    step's filters; _status_text is the worded one put in its place afterwards (find_rows)."""
    rows = status_names.newest_per_item(rows)
    if how == "line":
        return [{**_project(r), "_status_text": status_names.with_time(r.real_status, lang), "_when": _when(r)}
                for r in rows]
    by_so: dict[str, list] = {}
    for r in rows:
        by_so.setdefault(r.so_no, []).append(r)
    out = []
    for lines in by_so.values():
        row = _project(lines[0])
        items = list(dict.fromkeys(x.fg_item_code for x in lines if x.fg_item_code))
        statuses = list(dict.fromkeys(x.real_status for x in lines if x.real_status))
        worded = list(dict.fromkeys(t for t in (status_names.with_time(x.real_status, lang) for x in lines) if t))
        row["fg_item_code"] = ", ".join(items)
        row["real_status"] = statuses[0] if len(statuses) == 1 else "; ".join(statuses[:3])
        row["_status_text"] = worded[0] if len(worded) == 1 else "; ".join(worded[:3])
        row["_when"] = max(_when(x) for x in lines)
        out.append(row)
    return out


def _when(row) -> str:
    """When this line last moved, from PPC's own time in the status ("" when it has none)."""
    t = status_names.stamp(getattr(row, "real_status", None))
    return t.isoformat() if t else ""


def _passes(row: dict, filters) -> bool:
    for f in filters:
        if not isinstance(f, dict):
            continue
        op = str(f.get("op") or "eq")
        if op not in DATA_OPS:
            continue
        got = str(row.get(str(f.get("field") or ""), "")).strip().casefold()
        want = str(f.get("value") or "").strip().casefold()
        if ((op == "eq" and got != want) or (op == "ne" and got == want)
                or (op == "contains" and want not in got)
                or (op == "is_set" and not got) or (op == "is_empty" and got)):
            return False
    return True


def _sorted(rows: list[dict[str, str]], how: str, limit: int = 0) -> list[dict[str, str]]:
    """Newest first: the highest SO number (the order-status bot's order), and within one order the
    item that moved last. WhatsApp shows 10, so whatever the order, the ones cut are the oldest:
    "as they come" keeps the newest `limit` rows in the order they came, the rest after them."""
    newest = _newest_first(rows)
    if how == "as_is":
        if not limit or len(rows) <= limit:
            return rows
        keep = {id(r) for r in newest[:limit]}
        return [r for r in rows if id(r) in keep] + [r for r in rows if id(r) not in keep]
    return newest if how == "newest" else list(reversed(newest))


def _newest_first(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    by_time = sorted(rows, key=lambda r: str(r.get("_when") or ""), reverse=True)  # undated last, in file order
    return sorted(by_time, key=lambda r: so_sort_key(str(r.get("so_no") or "")))
