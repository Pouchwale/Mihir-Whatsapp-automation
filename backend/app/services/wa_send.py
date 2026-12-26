"""Meta-approved WhatsApp templates: which ones exist, and sending them - to one customer or to many.

Templates are made and approved in WATI (Meta reviews them there); this app only reads the approved
ones and sends them. A template is the only message WhatsApp lets you send to someone who has not
written in the last 24 hours.

Values: each {{variable}} of a template gets a value per send. A value may use the customer's own
details - {customer_name}, {customer_code}, {phone} and any added column - which are filled in for
each customer, so one broadcast greets everybody by their own name. It may also use an order line's
details - {so_no}, {fg_item_code}, {real_status} ... - when the send names an order of that customer.

Bot OFFLINE: a broadcast reaches test numbers only (the rest are "skipped"), exactly like the bot's
own replies. A single send that a person makes from the inbox or the templates page goes out anyway,
like an employee's typed reply.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

import structlog
from sqlalchemy import func, select

from ..config import get_settings
from ..db import session_scope
from .. import columns
from ..models import Customer, MessageLog, OrderCache, TemplateBroadcast, utcnow
from ..utils.phone import normalize_phone
from . import activity, bot_mode, verify
from .wati import WatiError, WatiRejected, wati

log = structlog.get_logger()

CACHE_SECONDS = 60
GAP_SECONDS = 1.0       # between two sends of a broadcast: WATI and Meta both throttle bursts
BROADCAST_MAX = 5000    # recipients in one broadcast
_cache: dict = {"at": 0.0, "data": None}
_running: dict[int, asyncio.Task] = {}
_stop: set[int] = set()

# Shown while WATI is simulated (no token), so the pages and the workflow editor can be tried out.
EXAMPLES = [
    {"id": "example-1", "name": "order_update", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Hello {{name}}, your order {{order_no}} is now {{status}}. Thank you for choosing PouchWale.",
     "footer": "PouchWale", "header": {"type": "TEXT", "text": "Order update", "link": ""},
     "buttons": [{"type": "quick_reply", "text": "Talk to us"}]},
    {"id": "example-2", "name": "payment_reminder", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Dear {{1}}, a payment of Rs {{2}} for invoice {{3}} is due. Please ignore if already paid.",
     "footer": "", "header": None, "buttons": []},
    {"id": "example-3", "name": "order_status_update", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Dear {{1}},\n\nHere is the latest update on your order:\n\nItem Code: {{2}}\nItem Description: {{3}}\n"
             "Current Order Status: {{4}}\n\nThank you for choosing PouchWale.",
     "customParams": [{"paramName": "name"}, {"paramName": "ItemCode"}, {"paramName": "ItemDescription"},
                      {"paramName": "OrderStatus"}],
     "footer": "PouchWale", "header": None, "buttons": []},
    {"id": "example-4", "name": "order_status_digest", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Hello {{1}},\n\nGreetings from PouchWale!\n\nPlease find below the latest status of your orders.\n"
             "We currently have {{2}} order updates for you.\n\nYOUR ORDER UPDATES:\n{{3}}\n\n"
             "We appreciate your continued trust in PouchWale.",
     "footer": "Powered by PouchwaleTeam", "header": {"type": "TEXT", "text": "POUCHWALE | YOUR ORDER STATUS UPDATE", "link": ""},
     "buttons": []},
    {"id": "example-5", "name": "order_updates_ready", "status": "APPROVED", "category": "UTILITY", "language": "en",
     "body": "Hello {{1}},\n\nGreetings from PouchWale!\n\nWe currently have {{2}} order updates for you. "
             "Tap the button below to see them.\n\nWe appreciate your continued trust in PouchWale.",
     "footer": "Powered by PouchwaleTeam", "header": {"type": "TEXT", "text": "POUCHWALE | YOUR ORDER STATUS UPDATE", "link": ""},
     "buttons": [{"type": "quick_reply", "text": "See my updates"}]},
]

_VAR = re.compile(r"\{\{([A-Za-z0-9_]{1,40})\}\}")
_FIELD = re.compile(r"\{([A-Za-z0-9_]{1,40})\}")


# ---------------- the catalogue ----------------
def variables_of(body: str) -> list[str]:
    """In the order they first appear - the order a person reads them in."""
    seen: list[str] = []
    for m in _VAR.finditer(body or ""):
        if m.group(1) not in seen:
            seen.append(m.group(1))
    return seen


def summarise(t: dict) -> dict:
    """One template, tolerant of the field names differing between WATI's API versions."""
    lang = t.get("language_option") or t.get("language") or {}
    if isinstance(lang, dict):
        lang = lang.get("value") or lang.get("key") or ""
    body = t.get("body") or t.get("hsm") or t.get("bodyOriginal") or ""
    custom = [str(p.get("paramName") or p.get("param_name") or "") for p in (t.get("customParams") or t.get("custom_params") or [])
              if isinstance(p, dict)]
    variables = variables_of(body)
    custom = [v for v in custom if v]
    labels: dict[str, str] = {}
    if variables and all(v.isdigit() for v in variables) and len(custom) == len(variables) \
            and not any(c.isdigit() for c in custom):
        # WATI keeps a name per position ({{1}} is "name", {{2}} "ItemCode" ...). They are one value
        # each, not extra ones: show the name beside the number and send the value under both.
        labels = dict(zip(variables, custom))
    else:
        variables += [v for v in custom if v not in variables]

    header = t.get("header")
    if isinstance(header, dict):
        kind = str(header.get("typeString") or header.get("type") or "TEXT").upper()
        if kind in ("0", "1"):
            kind = "TEXT"
        header = {"type": kind, "text": header.get("text") or "", "link": header.get("link") or header.get("mediaHeaderUrl") or ""}
        if header["type"] == "TEXT" and not header["text"]:
            header = None
    else:
        header = {"type": "TEXT", "text": header, "link": ""} if isinstance(header, str) and header else None

    buttons = []
    for b in t.get("buttons") or []:
        if not isinstance(b, dict):
            continue
        p = b.get("parameter") if isinstance(b.get("parameter"), dict) else b
        buttons.append({"type": str(b.get("type") or "quick_reply").lower(), "text": p.get("text") or "",
                        "url": p.get("url") or "", "phone": p.get("phoneNumber") or p.get("phone_number") or ""})
    return {
        "id": str(t.get("id") or t.get("templateId") or ""),
        "name": t.get("name") or t.get("elementName") or "",
        "status": str(t.get("status") or t.get("templateStatus") or "UNKNOWN").upper(),
        "quality": str(t.get("quality") or "").upper(),
        "category": str(t.get("category") or "").upper(),
        "language": str(lang or ""),
        "body": body,
        "footer": t.get("footer") or "",
        "header": header,
        "buttons": buttons,
        "variables": variables,
        "labels": labels,
        "last_modified": t.get("last_modified") or t.get("lastModified") or "",
        "feedback": t.get("feedback") or t.get("rejectedReason") or "",
    }


async def catalogue(force: bool = False) -> dict:
    """Every template in WATI with its state: {ok, detail, simulated, templates}. Cached for a minute,
    since the editor and the inbox both ask, and templates change rarely."""
    now = time.monotonic()
    if not force and _cache["data"] is not None and now - _cache["at"] < CACHE_SECONDS:
        return _cache["data"]
    if get_settings().wati_mocked:
        data = {"ok": True, "simulated": True, "templates": [summarise(t) for t in EXAMPLES],
                "detail": "WATI is in simulation mode, so these are EXAMPLE templates to try the screens "
                          "with. Connect WATI to see your own approved templates."}
    else:
        try:
            data = {"ok": True, "simulated": False, "detail": "",
                    "templates": [summarise(t) for t in await wati.list_templates()]}
        except (WatiError, WatiRejected) as e:
            return {"ok": False, "simulated": False, "templates": [], "detail": str(e)}
    _cache.update(at=now, data=data)
    return data


async def approved(force: bool = False) -> list[dict]:
    return [t for t in (await catalogue(force))["templates"] if t["status"] == "APPROVED"]


async def find(name: str, language: str = "") -> dict | None:
    rows = [t for t in await approved() if t["name"] == name]
    return next((t for t in rows if not language or t["language"] == language), rows[0] if rows else None)


# ---------------- values ----------------
def customer_values(phone: str, c: Customer | None) -> dict[str, str]:
    values = {"phone": phone, "customer_name": "", "customer_code": ""}
    if c is not None:
        values.update(customer_name=c.customer_name or "", customer_code=c.customer_code or "")
        try:
            extra = json.loads(c.extra or "{}")
        except ValueError:
            extra = {}
        if isinstance(extra, dict):
            values.update({str(k): str(v or "") for k, v in extra.items() if str(k) not in values})
    return values


ORDER_FIELDS = (("so_no", "SO number"), ("po_no", "PO number"), ("fg_item_code", "Item code"),
                ("fg_description", "Item description"), ("real_status", "Order status"))
CUSTOMER_FIELDS = (("customer_name", "Customer name"), ("customer_code", "Customer code"), ("phone", "WhatsApp number"))


def fields() -> dict[str, list[dict]]:
    """What a template value can be filled with, for the dashboard's pickers: the standard fields and
    the columns the owner added to each data set."""
    s = get_settings()
    return {"customer": [{"key": k, "label": lbl} for k, lbl in CUSTOMER_FIELDS]
            + [{"key": c["key"], "label": c["label"]} for c in s.customers_custom_columns],
            "order": [{"key": k, "label": lbl} for k, lbl in ORDER_FIELDS]
            + [{"key": c["key"], "label": c["label"]} for c in s.orders_custom_columns]}


def _label(key: str) -> str:
    f = fields()
    return next((x["label"] for x in f["customer"] + f["order"] if x["key"] == key), key)


def order_keys() -> set[str]:
    return {f["key"] for f in fields()["order"]}


def order_values(row: OrderCache | None) -> dict[str, str]:
    if row is None:
        return {}
    values = {k: str(getattr(row, k) or "") for k, _ in ORDER_FIELDS}
    extra = columns.read_extra(row.extra, columns.keys_of(get_settings().orders_custom_columns))
    values.update({k: str(v or "") for k, v in extra.items() if k not in values})
    return values


def uses_order(params: dict[str, str]) -> bool:
    keys = order_keys()
    return any(f in keys for v in (params or {}).values() for f in _FIELD.findall(str(v)))


def order_line(r: OrderCache) -> dict:
    return {"id": r.id, "so_no": r.so_no, "po_no": r.po_no or "", "fg_item_code": r.fg_item_code or "",
            "fg_description": r.fg_description or "", "real_status": r.real_status or "",
            "customer_name": r.customer_name or "", "is_test": bool(r.is_test)}


def wati_params(tpl: dict, params: dict[str, str]) -> dict[str, str]:
    """The values as WATI is sent them: a numbered value also goes under WATI's own name for it."""
    out = dict(params)
    for num, name in (tpl.get("labels") or {}).items():
        if num in params and name not in out:
            out[name] = params[num]
    return out


def fill(text: str, values: dict[str, str]) -> str:
    """{customer_name} -> the customer's name. Unknown {words} are left as typed."""
    return _FIELD.sub(lambda m: values.get(m.group(1), m.group(0)), text or "")


def preview(tpl: dict, params: dict[str, str]) -> str:
    return _VAR.sub(lambda m: params.get(m.group(1)) or "{{" + m.group(1) + "}}", tpl.get("body") or "")


def missing(tpl: dict, params: dict[str, str]) -> list[str]:
    return [v for v in tpl.get("variables") or [] if not str(params.get(v) or "").strip()]


# ---------------- sending ----------------
async def send(db, phone: str, tpl: dict, raw_params: dict[str, str], *, broadcast: str, by_person: bool,
               order_id: int | None = None) -> dict:
    """Send one template to one number: {"state": sent|skipped|failed, "error", "phone", "name"}.
    `order_id` is the order line whose details fill {so_no}, {real_status} ...; it must be this
    number's own order. Never raises. Writes the chat log; the caller writes the activity log."""
    norm = normalize_phone(phone)
    if not norm.ok:
        return {"phone": str(phone), "name": "", "state": "failed", "error": f"Not a phone number ({norm.reason})."}
    phone = norm.phone
    c = await db.get(Customer, phone)
    out = {"phone": phone, "name": c.customer_name if c else "", "state": "failed", "error": "", "order_id": order_id}
    order = None
    if order_id is not None:
        order = await db.get(OrderCache, order_id)
        if order is None:
            out["error"] = "That order line is no longer in the order table (it refreshes every few minutes)."
            return out
        if c is None or not verify.owns(c, order):
            out["error"] = f"SO {order.so_no} is not this number's order, so its details are not sent here."
            return out
        out["so_no"] = order.so_no
    elif uses_order(raw_params):
        out["error"] = "Choose which order this message is about."
        return out
    values = {**customer_values(phone, c), **order_values(order)}
    if order is not None:  # the customer reads the owner's wording, never the raw PPC value with timestamps
        from . import status_names

        values["real_status"] = status_names.with_time(order.real_status, str(tpl.get("language") or "en")[:2].lower())
    params = {k: fill(str(v), values).strip() for k, v in (raw_params or {}).items()}
    gaps = missing(tpl, params)
    if gaps:
        empty = sorted({f for g in gaps for f in _FIELD.findall(str((raw_params or {}).get(g) or ""))})
        out["error"] = ("No value for " + ", ".join("{{" + g + "}}" for g in gaps) + "."
                        + (f" This customer or order has no {', '.join(_label(f).lower() for f in empty)}." if empty else ""))
        return out
    try:
        if by_person:
            with bot_mode.human_message():
                result = await wati.send_template_message(phone, tpl["name"], wati_params(tpl, params), broadcast)
        else:
            result = await wati.send_template_message(phone, tpl["name"], wati_params(tpl, params), broadcast)
    except (WatiError, WatiRejected) as e:
        out["error"] = str(e).split(" -- ")[-1][:300]
        return out
    except Exception as e:  # noqa: BLE001 - one bad number must not end a broadcast
        log.exception("template_send_crashed", phone=phone)
        out["error"] = str(e)[:300]
        return out
    if isinstance(result, dict) and result.get("blocked"):
        out.update(state="skipped", error="The bot is OFFLINE and this is not a test number.")
        return out
    db.add(MessageLog(phone_e164=phone, direction="out", msg_type="template",
                      text=f"[{tpl['name']}] {preview(tpl, params)}"[:4000], outcome="template",
                      step_after=("agent" if by_person else "broadcast")[:20]))
    out["state"] = "sent"
    return out


# ---------------- broadcasts ----------------
def to_dict(b: TemplateBroadcast, with_results: bool = False) -> dict:
    status = b.status
    if status == "running" and b.id not in _running:
        status = "interrupted"  # the server restarted mid-way
    d = {"id": b.id, "template": b.template, "language": b.language, "status": status, "total": b.total,
         "sent": b.sent, "failed": b.failed, "skipped": b.skipped, "created_by": b.created_by,
         "params": json.loads(b.params or "{}"),
         "created_at": b.created_at.isoformat() if b.created_at else None,
         "finished_at": b.finished_at.isoformat() if b.finished_at else None}
    if with_results:
        d["results"] = json.loads(b.results or "[]")
    return d


async def start_broadcast(tpl: dict, params: dict[str, str], phones: list[str], by: str,
                          orders: list[int] | None = None) -> int:
    """To numbers, or - when the values use order details - to order lines: each line goes to every
    number of the customer it belongs to, with that line's details."""
    unique: list[tuple[str, int | None]] = []
    if orders:
        async with session_scope() as db:
            for oid in dict.fromkeys(orders):
                row = await db.get(OrderCache, oid)
                if row is None:
                    continue
                for c in await owners(db, row):
                    if (c.phone_e164, oid) not in unique:
                        unique.append((c.phone_e164, oid))
    else:
        for p in phones:
            n = normalize_phone(p)
            key = n.phone if n.ok else str(p).strip()
            if key and (key, None) not in unique:
                unique.append((key, None))
    return await launch(tpl, params, unique, by)


async def launch(tpl: dict, params: dict[str, str], unique: list[tuple[str, int | None]], by: str) -> int:
    """Start sending to (number, order line) pairs that are already worked out. Returns the broadcast id."""
    async with session_scope() as db:
        b = TemplateBroadcast(template=tpl["name"], language=tpl.get("language") or "", params=json.dumps(params),
                              total=len(unique), created_by=by)
        db.add(b)
        await db.flush()
        bid = b.id
        lines = {oid: line_key(row) for oid in {o for _, o in unique if o is not None}
                 if (row := await db.get(OrderCache, oid)) is not None}
    _running[bid] = asyncio.create_task(_run(bid, tpl, params, unique, lines))
    return bid


def line_key(row: OrderCache) -> tuple[str, str, str]:
    """Which order line this is: SO, PO and item. Ids are not: every order refresh (every few minutes)
    replaces the table, so the same line gets a new id, and on SQLite an old id can even come back on
    another line."""
    return tuple((v or "").strip().upper() for v in (row.so_no, row.po_no, row.fg_item_code))


async def current_line(db, oid: int, key: tuple[str, str, str] | None) -> int:
    """The id the line `oid` (known by `key` when the send started) has now. A send of a few hundred
    numbers at one a second always crosses a refresh; without this every message after it failed."""
    if key is None:
        return oid
    row = await db.get(OrderCache, oid)
    if row is not None and line_key(row) == key:
        return oid
    same = [r for r in (await db.execute(select(OrderCache).where(func.upper(func.trim(OrderCache.so_no)) == key[0])))
            .scalars() if line_key(r) == key]
    return same[0].id if len(same) == 1 else -1  # gone, or on the table twice: send() says so


def stop_broadcast(bid: int) -> bool:
    if bid not in _running:
        return False
    _stop.add(bid)
    return True


async def owners(db, row: OrderCache, cache: dict | None = None) -> list[Customer]:
    """Every customer number an order line belongs to (see verify.owns). Pass the same `cache` dict
    for many lines to look each customer up only once."""
    if verify.by_code():
        key = (row.customer_code or "").strip().upper()
        q = select(Customer).where(func.upper(func.trim(Customer.customer_code)) == key)
    else:
        key = row.customer_name or ""
        q = select(Customer).where(Customer.customer_name == key)
    if not key:
        return []
    if cache is not None and key in cache:
        found = cache[key]
    else:
        found = list((await db.execute(q)).scalars())
        if cache is not None:
            cache[key] = found
    return [c for c in found if verify.owns(c, row)]


async def _run(bid: int, tpl: dict, params: dict[str, str], phones: list[tuple[str, int | None]],
               lines: dict[int, tuple[str, str, str]] | None = None) -> None:
    results: list[dict] = []
    counts = {"sent": 0, "failed": 0, "skipped": 0}
    status = "done"
    try:
        for i, (phone, oid) in enumerate(phones):
            if bid in _stop:
                status = "stopped"
                break
            async with session_scope() as db:
                now_id = await current_line(db, oid, (lines or {}).get(oid)) if oid is not None else None
                r = await send(db, phone, tpl, params, broadcast=f"dashboard-{bid}", by_person=False, order_id=now_id)
                if oid is not None:
                    r["order_id"] = oid  # the line as it was given: auto-updates match their results by it
                results.append(r)
                counts[r["state"]] += 1
                if i % 5 == 4 or i == len(phones) - 1:
                    await _save(db, bid, results, counts)
            await asyncio.sleep(GAP_SECONDS)
    except asyncio.CancelledError:
        status = "interrupted"
        raise
    finally:
        async with session_scope() as db:
            await _save(db, bid, results, counts, status=status)
        _running.pop(bid, None)
        _stop.discard(bid)
        await activity.record("bot", "template_broadcast_finished", target=tpl["name"],
                              detail={"id": bid, "status": status, **counts, "total": len(phones)})
        log.info("template_broadcast_finished", id=bid, status=status, **counts)


async def _save(db, bid: int, results: list[dict], counts: dict, status: str | None = None) -> None:
    b = await db.get(TemplateBroadcast, bid)
    if b is None:
        return
    b.results = json.dumps(results, ensure_ascii=False)
    b.sent, b.failed, b.skipped = counts["sent"], counts["failed"], counts["skipped"]
    if status:
        b.status = status
        b.finished_at = utcnow()


async def recent_broadcasts(db, limit: int = 20) -> list[dict]:
    rows = (await db.execute(select(TemplateBroadcast).order_by(TemplateBroadcast.id.desc()).limit(limit))).scalars().all()
    return [to_dict(b) for b in rows]
