"""The night digest: order changes from outside the sending hours, in ONE message per customer.

During the sending hours every changed order line still goes out at once as its own template
(auto_updates). A line that changed outside them, for a customer on the digest list, is not sent on
its own: it waits in `order_digest_items`, and at the digest time (India time, inside the sending
hours) each of those customers gets one template - e.g. "order_status_digest":

    {{1}} customer name        {{2}} how many lines        {{3}} the lines, one after another

What it sends and when is set with the auto-update settings (auto_updates.DEFAULTS, `digest_*`):
  * digest_on, digest_customers - who gets a digest instead of the night's single messages;
  * digest_template, digest_language, digest_params - the template and what fills each value
    ({customer_name}, {count}, {lines}, or any customer field / text);
  * digest_line - how one line reads: "SO {so_no} · {fg_item_code} – {real_status}";
  * digest_time - when it goes out.

WhatsApp does not allow a line break inside a template value, and a message is at most 1024
characters, so in the template the lines are numbered on one line ("1) ...  2) ...") and a long list
ends with "... and 8 more". A digest template with a quick-reply button ("See my updates") needs no
{lines} at all: when the customer taps it, `answer_tap` replies with the list as an ordinary message,
one order per line - the tap opens WhatsApp's 24-hour window, so no template is needed for it. Each line shows the order's status as it is when the digest goes out, so a line
that changed three times in the night is in it once, with where it is now.
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta

import structlog
from sqlalchemy import select

from ..db import session_scope
from ..models import Customer, MessageLog, OrderCache, OrderDigestItem, OrderUpdate, TemplateBroadcast, utcnow
from . import activity, alerts, status_names, verify, wa_send

log = structlog.get_logger(__name__)

BODY_MAX = 1024           # WhatsApp: a template message's body, values filled in
MORE = " … and {n} more - reply My orders to see all"
DEFAULT_LINE = "SO {so_no} · {fg_item_code} – {real_status}"
DEFAULT_PARAMS = {"1": "{customer_name}", "2": "{count}", "3": "{lines}"}
DIGEST_FIELDS = (("count", "How many lines (digest)"), ("lines", "The order lines (digest)"))
TAP_DAYS = 7              # a tap on the digest's button is answered for a week after the digest
LIST_MAX = 3500           # the reply to the tap: WhatsApp allows 4096 characters in a message
DEFAULT_TITLE = "YOUR ORDER UPDATES:"
IST = timedelta(hours=5, minutes=30)


def _cfg() -> dict:
    from . import auto_updates  # late: auto_updates imports this module

    return auto_updates.config()


def on() -> bool:
    c = _cfg()
    return bool(c.get("enabled") and c.get("digest_on") and c.get("mode") == "auto" and c.get("hours_on"))


def takes(phone: str) -> bool:
    """This number gets the night's changes in a digest, not one by one."""
    return on() and phone in (_cfg().get("digest_customers") or [])


def one_line(text: str) -> str:
    """WhatsApp refuses a value with a line break, a tab or more than 4 spaces in a row."""
    return re.sub(r"\s+", " ", str(text or "")).strip()


# ---------------- building the message ----------------
def line_text(fmt: str, row: OrderCache | None, item: OrderDigestItem, lang: str = "en") -> str:
    values = wa_send.order_values(row) if row is not None else {
        "so_no": item.so_no, "po_no": item.po_no or "", "fg_item_code": item.fg_item_code or "",
        "fg_description": "", "real_status": item.status_text or ""}
    raw = row.real_status if row is not None else item.status_text
    values["real_status"] = status_names.display(raw, lang) or str(raw or "")
    return one_line(wa_send.fill(fmt or DEFAULT_LINE, values))


def join_lines(lines: list[str], room: int) -> str:
    """"1) a  2) b  3) c" in at most `room` characters; what does not fit becomes "... and N more"."""
    out = ""
    for i, text in enumerate(lines):
        piece = (f"{i + 1}) {text}" if len(lines) > 1 else text)
        nxt = f"{out}  {piece}" if out else piece
        rest = len(lines) - i - 1
        tail = MORE.format(n=rest) if rest else ""
        if len(nxt) + len(tail) > room and out:
            return out + MORE.format(n=len(lines) - i)
        out = nxt
    return out[:room]


def params_for(tpl: dict, raw: dict[str, str], values: dict[str, str], lines: list[str]) -> dict[str, str]:
    """Every value filled, with the lines given whatever room the rest of the message leaves."""
    filled = {k: one_line(wa_send.fill(str(v), {**values, "lines": "\x00"})) for k, v in (raw or {}).items()}
    body = wa_send.preview(tpl, {k: v.replace("\x00", "") for k, v in filled.items()})
    room = max(60, BODY_MAX - len(body) - 10)
    holders = sum(v.count("\x00") for v in filled.values()) or 1
    text = join_lines(lines, room // holders)
    return {k: v.replace("\x00", text) for k, v in filled.items()}


def button_of(tpl: dict | None) -> str:
    """The digest template's quick-reply button ("See my updates"), if it has one."""
    for b in (tpl or {}).get("buttons") or []:
        if b.get("type", "quick_reply").replace("-", "_") in ("quick_reply", "quickreply") and b.get("text"):
            return str(b["text"]).strip()
    return ""


def list_text(lines: list[str], title: str = DEFAULT_TITLE) -> str:
    """The reply to the button: a title, then one numbered order per line."""
    out = [title.strip()] if title and title.strip() else []
    used = len(out[0]) if out else 0
    for i, text in enumerate(lines):
        row = f"{i + 1}) {text}"
        if used + len(row) + 1 > LIST_MAX:
            out.append(f"… and {len(lines) - i} more - reply My orders to see all")
            break
        out.append(row)
        used += len(row) + 1
    return "\n".join(out)


NOTHING_CHANGED = "None of your orders changed status overnight.\nSend Hi to see all your orders."


async def answer_tap(db, phone: str, text: str | None) -> str | None:
    """The customer tapped the digest's button: the orders of that digest, one per line, with each
    order's status now. The template can also be sent by hand (WhatsApp templates page, or WATI
    itself), and then no digest is recorded: the orders that changed the night before it are looked up
    instead, so the button never starts a workflow. None when it is not that button, when a workflow
    offered a button with the same words, or when the number is not a customer's."""
    button = (_cfg().get("digest_button") or "").strip().casefold()
    if not button or not text or text.strip().casefold() != button:
        return None
    since = utcnow() - timedelta(days=TAP_DAYS)
    sent_at = None  # when the template with this button last went to the number
    for m in (await db.execute(select(MessageLog).where(
            MessageLog.phone_e164 == phone, MessageLog.direction == "out", MessageLog.created_at >= since)
            .order_by(MessageLog.id.desc()).limit(50))).scalars():
        if m.msg_type == "template" and (m.text or "").startswith(f"[{_cfg().get('digest_template')}]"):
            sent_at = m.created_at
            break
        if m.options and any(str(o.get("title") or "").strip().casefold() == button
                             for o in json.loads(m.options).get("items") or []):
            return None  # the bot's or a workflow's own button
    last = (await db.execute(select(OrderDigestItem).where(
        OrderDigestItem.phone_e164 == phone, OrderDigestItem.status == "sent", OrderDigestItem.sent_at >= since)
        .order_by(OrderDigestItem.sent_at.desc(), OrderDigestItem.id.desc()).limit(1))).scalar()
    if last is not None and (sent_at is None or last.sent_at >= sent_at - timedelta(minutes=10)):
        items = list((await db.execute(select(OrderDigestItem).where(
            OrderDigestItem.phone_e164 == phone, OrderDigestItem.broadcast_id == last.broadcast_id)
            .order_by(OrderDigestItem.id))).scalars())
    else:
        c = await db.get(Customer, phone)
        if c is None:
            return None
        items = await _night_items(db, c, sent_at or utcnow())
        if not items:
            return NOTHING_CHANGED
    lang = (_cfg().get("digest_language") or "en")[:2].lower()
    return list_text(await _lines(db, items, lang), _cfg().get("digest_list_title") or DEFAULT_TITLE)


def last_night(at: datetime) -> tuple[datetime, datetime]:
    """The last night that had ended by `at` (UTC): from the end of the sending hours to their start."""
    def on_day(day: datetime, hhmm: str) -> datetime:
        h, m = (int(x) for x in hhmm.split(":"))
        return day.replace(hour=h, minute=m, second=0, microsecond=0)

    t = at + IST
    end = on_day(t, _cfg()["hours_from"])
    if end > t:
        end -= timedelta(days=1)
    return on_day(end - timedelta(days=1), _cfg()["hours_to"]) - IST, end - IST


async def _night_items(db, c: Customer, at: datetime) -> list[OrderDigestItem]:
    """This customer's own order lines that changed in the night before `at` (not stored)."""
    start, end = last_night(at)
    mine = {_key(r.so_no, r.po_no, r.fg_item_code) for r in await verify.customer_orders(db, c)}
    rows = (await db.execute(select(OrderUpdate.so_no, OrderUpdate.po_no, OrderUpdate.fg_item_code).where(
        OrderUpdate.created_at >= start, OrderUpdate.created_at < end).order_by(OrderUpdate.id))).all()
    keys = dict.fromkeys(tuple(r) for r in rows if _key(*r) in mine)
    return [OrderDigestItem(phone_e164=c.phone_e164, so_no=so, po_no=po, fg_item_code=item) for so, po, item in keys]


async def template() -> dict | None:
    c = _cfg()
    return await wa_send.find(c.get("digest_template") or "", c.get("digest_language") or "") \
        if c.get("digest_template") else None


# ---------------- collecting ----------------
def add(db, phone: str, u: OrderUpdate) -> None:
    """Keep this changed line for the number's next digest."""
    new = next((c.get("new") for c in json.loads(u.changes or "[]") if c.get("field") == "real_status"), None)
    db.add(OrderDigestItem(phone_e164=phone, update_id=u.id, so_no=u.so_no, po_no=u.po_no,
                           fg_item_code=u.fg_item_code, status_text=(new or "")[:255] or None))


def due_text() -> str:
    from . import auto_updates

    return f"Goes in the night digest at {auto_updates._clock(_cfg()['digest_time'])} (India time)."


def last_due(now: datetime | None = None) -> datetime:
    """The most recent moment (UTC) the digest was due."""
    now = now or utcnow()
    h, m = (int(x) for x in _cfg()["digest_time"].split(":"))
    due = (now + IST).replace(hour=h, minute=m, second=0, microsecond=0) - IST
    return due if due <= now else due - timedelta(days=1)


def due_today(now: datetime | None = None) -> bool:
    """Today's digest time has come (it is past it, inside today's sending hours)."""
    from . import auto_updates

    now = now or utcnow()
    t = now + IST
    h, m = (int(x) for x in _cfg()["hours_from"].split(":"))
    opened = t.replace(hour=h, minute=m, second=0, microsecond=0) - IST
    return now >= opened and last_due(now) >= opened and auto_updates.in_hours(now)


# ---------------- sending ----------------
_lock = asyncio.Lock()


async def preview(phone: str | None = None) -> list[dict]:
    """What each number would get if the digest went out now."""
    tpl = await template()
    out = []
    for phone_, items in (await _waiting(phone)).items():
        msg = await _message(tpl, phone_, items) if tpl else None
        out.append({"phone": phone_, "name": msg["name"] if msg else "", "lines": len(msg["lines"]) if msg else len(items),
                    "text": msg["text"] if msg else "", "tap": msg["tap"] if msg else "", "button": button_of(tpl),
                    "error": "" if tpl else "Choose the digest template."})
    return out


async def _waiting(phone: str | None = None, retry: bool = False) -> dict[str, list[OrderDigestItem]]:
    states = ("pending", "failed") if retry else ("pending",)
    async with session_scope() as db:
        q = select(OrderDigestItem).where(OrderDigestItem.status.in_(states)).order_by(OrderDigestItem.id)
        if retry:
            q = q.where(OrderDigestItem.created_at >= utcnow() - timedelta(days=2))
        if phone:
            q = q.where(OrderDigestItem.phone_e164 == phone)
        rows = list((await db.execute(q)).scalars())
        db.expunge_all()
    groups: dict[str, list[OrderDigestItem]] = {}
    for r in rows:
        groups.setdefault(r.phone_e164, []).append(r)
    return groups


def _key(so, po, item) -> tuple[str, str, str]:
    return tuple(" ".join(str(v or "").split()).upper() for v in (so, po, item))


async def _message(tpl: dict, phone: str, items: list[OrderDigestItem]) -> dict:
    """The lines (each order line once, latest status) and the filled values for one number."""
    async with session_scope() as db:
        c = await db.get(Customer, phone)
        lines = await _lines(db, items, str(tpl.get("language") or "en")[:2].lower())
    values = {**wa_send.customer_values(phone, c), "count": str(len(lines))}
    params = params_for(tpl, _cfg().get("digest_params") or DEFAULT_PARAMS, values, lines)
    return {"name": values.get("customer_name", ""), "params": params, "lines": lines,
            "text": wa_send.preview(tpl, params),
            "tap": list_text(lines, _cfg().get("digest_list_title") or DEFAULT_TITLE) if button_of(tpl) else ""}


async def _lines(db, items: list[OrderDigestItem], lang: str) -> list[str]:
    """Each order line once (the latest change of a line wins), worded with its status now."""
    seen: dict[tuple, OrderDigestItem] = {}
    for it in items:
        seen[_key(it.so_no, it.po_no, it.fg_item_code)] = it
    lines = []
    for key, it in seen.items():
        rows = [r for r in (await db.execute(select(OrderCache).where(OrderCache.so_no == it.so_no))).scalars()
                if _key(r.so_no, r.po_no, r.fg_item_code) == key]
        lines.append(line_text(_cfg().get("digest_line") or DEFAULT_LINE, rows[0] if len(rows) == 1 else None, it, lang))
    return lines


async def send(by: str = "night digest", phone: str | None = None, retry: bool = False) -> int | None:
    """Send every waiting digest now: one template per number. Returns the record's id, if any."""
    async with _lock:
        return await _send(by, phone, retry)


async def _send(by: str, phone: str | None, retry: bool) -> int | None:
    groups = await _waiting(phone, retry)
    if not groups:
        return None
    cat = await wa_send.catalogue()
    tpl = await template() if cat["ok"] else None
    if tpl is None:
        why = (f"WATI did not answer the template list ({cat['detail'][:160]})" if not cat["ok"] else
               f'The digest template "{_cfg().get("digest_template")}" is not an approved template in WATI')
        await alerts.notify_throttled("order_digest_blocked", "The night digest was not sent",
                                      why + ". The lines are kept: send them from Auto updates.",
                                      level="warning", min_interval_s=3600, topic="order_updates")
        return None
    async with session_scope() as db:
        b = TemplateBroadcast(template=tpl["name"], language=tpl.get("language") or "",
                              params=json.dumps(_cfg().get("digest_params") or DEFAULT_PARAMS),
                              total=len(groups), created_by=f"Night digest ({by})"[:120])
        db.add(b)
        await db.flush()
        bid = b.id
    results: list[dict] = []
    counts = {"sent": 0, "failed": 0, "skipped": 0}
    for i, (number, items) in enumerate(groups.items()):
        msg = await _message(tpl, number, items)
        async with session_scope() as db:
            r = await wa_send.send(db, number, tpl, msg["params"], broadcast=f"digest-{bid}", by_person=False)
            counts[r["state"]] += 1
            now = utcnow()
            for it in items:
                row = await db.get(OrderDigestItem, it.id)
                u = await db.get(OrderUpdate, it.update_id)
                # one result per line, so the update log shows who got each line, like a single send
                results.append({**r, "order_id": u.order_id if u else None, "lines": len(msg["lines"])})
                if row is not None:
                    row.status, row.broadcast_id = ("sent" if r["state"] == "sent" else "failed"), bid
                    row.sent_at, row.detail = now, r.get("error") or None
                if u is not None and u.status == "digest":
                    u.status, u.broadcast_id = "sent", bid
                    u.detail = f"Sent in the night digest ({len(msg['lines'])} lines in one message)."
            b = await db.get(TemplateBroadcast, bid)
            b.results, b.sent, b.failed, b.skipped = (json.dumps(results, ensure_ascii=False), counts["sent"],
                                                      counts["failed"], counts["skipped"])
        if i < len(groups) - 1:
            await asyncio.sleep(wa_send.GAP_SECONDS)
    async with session_scope() as db:
        b = await db.get(TemplateBroadcast, bid)
        b.status, b.finished_at = "done", utcnow()
    await activity.record("bot", "order_digest_sent", target=tpl["name"], detail={"id": bid, **counts, "by": by})
    log.info("order_digest_sent", id=bid, **counts)
    return bid


async def run_job() -> None:
    """The scheduler's job at the digest time: what is still kept from the night is released (so
    every night line is in), then each digest goes out. Never raises."""
    from . import auto_updates

    try:
        if not on():
            return
        await auto_updates.release_queued(by="night digest")
        await send()
    except Exception as e:  # noqa: BLE001
        log.exception("order_digest_failed")
        await alerts.notify("The night digest failed", f"{type(e).__name__}: {e}", topic="order_updates")


async def catch_up() -> None:
    """At startup: a digest that was due while the server was asleep goes out now. Never raises."""
    try:
        if not on():
            return
        async with session_scope() as db:
            overdue = (await db.execute(select(OrderDigestItem.id).where(
                OrderDigestItem.status == "pending", OrderDigestItem.created_at < last_due()).limit(1))).first()
        if overdue:
            await run_job()
    except Exception:  # noqa: BLE001
        log.exception("order_digest_catch_up_failed")


async def recent(limit: int = 30) -> list[dict]:
    """The last digests sent, and the lines still waiting, for the page."""
    async with session_scope() as db:
        rows = (await db.execute(select(TemplateBroadcast).where(TemplateBroadcast.created_by.like("Night digest%"))
                                 .order_by(TemplateBroadcast.id.desc()).limit(limit))).scalars().all()
        out = []
        for b in rows:
            per: dict[str, dict] = {}
            for x in json.loads(b.results or "[]"):
                per.setdefault(x.get("phone"), {"phone": x.get("phone"), "name": x.get("name"), "state": x.get("state"),
                                                "error": x.get("error"), "lines": x.get("lines")})
            out.append({"id": b.id, "at": b.created_at.isoformat() if b.created_at else None, "template": b.template,
                        "by": b.created_by, "sent": b.sent, "failed": b.failed, "numbers": list(per.values())})
    return out


def validate(new: dict, errors: dict[str, str], numbers) -> None:
    """The digest settings, checked with the rest of the auto-update settings (auto_updates.save)."""
    from . import auto_updates

    new["digest_on"] = bool(new.get("digest_on"))
    new["digest_customers"] = numbers("digest_customers")
    new["digest_template"] = str(new.get("digest_template") or "").strip()
    new["digest_language"] = str(new.get("digest_language") or "").strip()
    raw = new.get("digest_params")
    new["digest_params"] = {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else dict(DEFAULT_PARAMS)
    new["digest_line"] = one_line(new.get("digest_line") or DEFAULT_LINE)[:200]
    new["digest_list_title"] = str(new.get("digest_list_title") or "").strip()[:200]
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", str(new.get("digest_time") or "").strip())
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        errors["digest_time"] = "A time like 09:00 (24-hour, India time)."
    else:
        new["digest_time"] = f"{int(m[1]):02d}:{m[2]}"


async def check(new: dict, errors: dict[str, str]) -> None:
    """When the digest is switched on: it can work with the rest of the settings."""
    from . import auto_updates

    if not new["digest_on"]:
        return
    if new.get("mode") != "auto" or not new.get("hours_on"):
        errors["digest_on"] = ("The night digest needs sending set to automatic and sending hours switched on: "
                               "it carries what changes outside those hours.")
    if not new["digest_customers"] and "digest_customers" not in errors:
        errors["digest_customers"] = "Tick at least one customer for the night digest."
    if "digest_time" not in errors and new.get("hours_on") and "hours" not in errors \
            and not auto_updates._mins(new["hours_from"]) <= auto_updates._mins(new["digest_time"]) < auto_updates._mins(new["hours_to"]):
        errors["digest_time"] = (f"Pick a digest time inside the sending hours ({auto_updates._clock(new['hours_from'])} "
                                 f"to {auto_updates._clock(new['hours_to'])}).")
    tpl = await wa_send.find(new["digest_template"], new["digest_language"]) if new["digest_template"] else None
    if tpl is None:
        if new["digest_template"] and new["digest_template"] == _cfg().get("digest_template") and \
                not (await wa_send.catalogue())["ok"]:
            return  # WATI did not answer just now: keep what was already checked and saved
        errors["digest_template"] = "Choose one of your approved WhatsApp templates for the digest."
        return
    new["digest_button"] = button_of(tpl)
    gaps = wa_send.missing(tpl, new["digest_params"])
    if gaps:
        errors["digest_params"] = "Give every value a field or text: " + ", ".join("{{" + g + "}}" for g in gaps)
    elif not new["digest_button"] and not any("{lines}" in v for v in new["digest_params"].values()):
        errors["digest_params"] = ("Put {lines} in one of the values (that is where the order lines go), or use a "
                                   "template with a quick-reply button that shows them when tapped.")
