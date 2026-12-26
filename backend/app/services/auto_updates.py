"""Order auto-updates: when an order line's watched details change, send its customer an approved
WhatsApp template - "your order is now Ready for dispatch".

How a change is found: the order refresh replaces the whole order table, so just before it does,
`snapshot()` remembers every line's details, and `after_refresh()` compares them with the new table.
A line is known by its SO, PO and item code. A test order changed on the Test data page goes through
the same steps (`test_order_changed`), so the whole thing can be tried with your own number.

What keeps it safe:
  * off until switched on, and then only test numbers (Settings test numbers and Test data
    customers) until it is set to the customers you pick, or to everyone;
  * the first import has nothing to compare with, so it never sends;
  * a refresh that changes more lines than `max_batch` (a renamed column, a wrong file) sends
    nothing: the lines are held for a person to send or discard, and the "order_updates" email list
    is told;
  * the same change of the same line is never sent twice within a day;
  * when they go out is a setting (`mode`): at once ("auto"), only when a person sends them from
    the dashboard ("manual"), or together once a day at `daily_time`, India time ("daily"). A line
    that changed more than once before the daily send gets one message with its latest details, and
    one that changed back to how it was gets none;
  * each send goes through wa_send.send: the number must own the order line, the bot's Offline
    switch is obeyed (test numbers only), and every result is in the broadcast's own log.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import structlog
from sqlalchemy import func, select, update

from ..db import session_scope
from ..models import AppSetting, Customer, OrderCache, OrderUpdate, TemplateBroadcast, utcnow
from . import activity, alerts, bot_mode, order_digest, status_names, wa_send

log = structlog.get_logger(__name__)

KEY = "auto_updates"
REPEAT_WINDOW = timedelta(hours=24)
AUDIENCES = ("test", "selected", "everyone")  # test numbers / only the customers picked / every customer
MODES = ("auto", "manual", "daily")  # when updates go out: at once, when a person sends them, once a day
IST = timedelta(hours=5, minutes=30)  # the daily time is India time; everything stored is UTC
DEFAULTS: dict = {"enabled": False, "watch": ["real_status"], "new_lines": False, "template": "", "language": "",
                  "params": {}, "audience": "test", "max_batch": 50, "mode": "auto", "daily_time": "18:00",
                  "customers": [], "blocked": [],
                  # sending hours, India time: nothing goes out before `hours_from` or from `hours_to` on;
                  # what comes up then is scheduled and goes out when the hours next start
                  "hours_on": True, "hours_from": "09:00", "hours_to": "19:00",
                  # the night digest (services/order_digest.py): what changes outside the sending hours goes
                  # to these customers in one template at `digest_time`, instead of one message per line
                  "digest_on": False, "digest_customers": [], "digest_template": "", "digest_language": "",
                  "digest_params": {"1": "{customer_name}", "2": "{count}", "3": "{lines}"},
                  "digest_line": "SO {so_no} · {fg_item_code} – {real_status}", "digest_time": "09:00",
                  # a digest template with a quick-reply button: its text (set on save), and the first line
                  # of the list the bot replies with when it is tapped
                  "digest_button": "", "digest_list_title": "YOUR ORDER UPDATES:"}
NOT_WATCHABLE = {"so_no", "po_no", "fg_item_code"}  # these say WHICH line it is; a new value is a new line
_cfg: dict = dict(DEFAULTS)

Key = tuple[str, str, str]


# ---------------- settings ----------------
def config() -> dict:
    return dict(_cfg)


def watchable() -> list[dict]:
    """The order columns a change can be noticed in: status, description and the owner's own columns."""
    return [f for f in wa_send.fields()["order"] if f["key"] not in NOT_WATCHABLE]


async def load() -> None:
    try:
        async with session_scope() as db:
            row = await db.get(AppSetting, KEY)
        if row is not None:
            saved = json.loads(row.value)
            if isinstance(saved, dict):
                _cfg.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except Exception as e:  # noqa: BLE001 - a broken row must not stop the server; off is the safe state
        log.warning("auto_updates_load_failed", error=str(e))


async def save(values: dict, by: str) -> tuple[dict, dict[str, str]]:
    """Validate and store. Returns (config, errors); nothing is stored when there are errors."""
    new = {**_cfg, **{k: v for k, v in (values or {}).items() if k in DEFAULTS}}
    errors: dict[str, str] = {}
    keys = {f["key"] for f in watchable()}
    new["watch"] = [w for w in dict.fromkeys(new.get("watch") or []) if isinstance(w, str)]
    bad = [w for w in new["watch"] if w not in keys]
    if bad:
        errors["watch"] = "Not an order column that can be watched: " + ", ".join(bad)
    new["enabled"], new["new_lines"] = bool(new.get("enabled")), bool(new.get("new_lines"))
    if new.get("audience") not in AUDIENCES:
        errors["audience"] = "Choose test numbers only, the customers you pick, or everyone."
    from ..utils.phone import normalize_phone

    def numbers(field: str) -> list[str]:
        good, bad_numbers = [], []
        for raw in (new.get(field) or []) if isinstance(new.get(field), list) else []:
            pr = normalize_phone(raw)
            if pr.ok and pr.phone not in good:
                good.append(pr.phone)
            elif not pr.ok:
                bad_numbers.append(str(raw))
        if bad_numbers:
            errors[field] = "Not a WhatsApp number: " + ", ".join(bad_numbers[:5])
        return good

    picked = new["customers"] = numbers("customers")
    order_digest.validate(new, errors, numbers)
    new["blocked"] = numbers("blocked")
    if "customers" not in errors and new.get("audience") == "selected" and not picked:
        errors["customers"] = "Tick at least one customer."
    if new.get("mode") not in MODES:
        errors["mode"] = "Choose automatic, manual or once a day."
    new["daily_time"] = str(new.get("daily_time") or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", new["daily_time"])
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        errors["daily_time"] = "A time like 18:00 (24-hour, India time)."
    else:
        new["daily_time"] = f"{int(m[1]):02d}:{m[2]}"
    new["hours_on"] = bool(new.get("hours_on"))
    for f in ("hours_from", "hours_to"):
        hm = re.fullmatch(r"(\d{1,2}):(\d{2})", str(new.get(f) or "").strip())
        if not hm or int(hm[1]) > 23 or int(hm[2]) > 59:
            errors["hours"] = "Sending hours need two times like 09:00 and 19:00 (24-hour, India time)."
        else:
            new[f] = f"{int(hm[1]):02d}:{hm[2]}"
    if "hours" not in errors and new["hours_on"]:
        if _mins(new["hours_from"]) >= _mins(new["hours_to"]):
            errors["hours"] = "The start of the sending hours must be before the end (e.g. 09:00 to 19:00)."
        elif (new.get("mode") == "daily" and "daily_time" not in errors
              and not _mins(new["hours_from"]) <= _mins(new["daily_time"]) < _mins(new["hours_to"])):
            errors["daily_time"] = (f"Pick a daily time inside the sending hours ({_clock(new['hours_from'])} to "
                                    f"{_clock(new['hours_to'])}).")
    try:
        new["max_batch"] = int(new.get("max_batch"))
        if not 1 <= new["max_batch"] <= 5000:
            raise ValueError
    except (TypeError, ValueError):
        errors["max_batch"] = "A number from 1 to 5000."
    new["template"] = str(new.get("template") or "").strip()
    new["language"] = str(new.get("language") or "").strip()
    new["params"] = {str(k): str(v) for k, v in (new.get("params") or {}).items()} if isinstance(new.get("params"), dict) else {}
    if new["enabled"]:
        if not new["watch"] and not new["new_lines"]:
            errors["watch"] = "Pick at least one column to watch (or send for new order lines)."
        tpl = await wa_send.find(new["template"], new["language"]) if new["template"] else None
        if tpl is None:
            errors["template"] = "Choose one of your approved WhatsApp templates."
        else:
            gaps = wa_send.missing(tpl, new["params"])
            if gaps:
                errors["params"] = "Give every value a field or text: " + ", ".join("{{" + g + "}}" for g in gaps)
    await order_digest.check(new, errors)
    if errors:
        return config(), errors
    async with session_scope() as db:
        row = await db.get(AppSetting, KEY)
        if row is None:
            db.add(AppSetting(key=KEY, value=json.dumps(new), is_secret=False))
        else:
            row.value = json.dumps(new)
    was_daily = _cfg.get("mode") == "daily"
    _cfg.clear()
    _cfg.update(new)
    if was_daily and new["mode"] != "daily":
        # The daily queue would otherwise go out at the daily time anyway (or never, and the page would
        # still say "in the next daily send"). Someone switching away from it wants to decide.
        async with _lock, session_scope() as db:
            moved = (await db.execute(update(OrderUpdate).where(OrderUpdate.status == "queued").values(
                status="held", detail="Was waiting for the daily send when sending was changed from once a day: "
                                      "check it, then send or discard."))).rowcount or 0
        if moved:
            log.info("order_updates_queue_held", count=moved)
    try:
        from ..jobs import scheduler  # late: the scheduler imports this module

        scheduler.reschedule_daily_updates()
        scheduler.reschedule_sending_hours()
        scheduler.reschedule_digest()
    except Exception as e:  # noqa: BLE001 - the settings are saved; a scheduler hiccup is only logged
        log.warning("auto_updates_reschedule_failed", error=str(e))
    await activity.record("settings", "auto_updates_saved", target=new["template"] or "-",
                          detail={**{k: new[k] for k in ("enabled", "watch", "new_lines", "audience", "max_batch",
                                                         "mode", "daily_time", "hours_on", "hours_from", "hours_to",
                                                         "digest_on", "digest_template", "digest_time")},
                                  "customers": len(new["customers"]), "digest_customers": len(new["digest_customers"]),
                                  "never_send": len(new["blocked"])})
    return config(), {}


# ---------------- finding changes ----------------
def _norm(v) -> str:
    return " ".join(str(v or "").split())


def key_of(row: OrderCache) -> Key:
    return (_norm(row.so_no).upper(), _norm(row.po_no).upper(), _norm(row.fg_item_code).upper())


@dataclass
class Change:
    key: Key
    so_no: str
    po_no: str
    fg_item_code: str
    customer_name: str
    is_new: bool = False
    changes: list[dict] = field(default_factory=list)

    def signature(self) -> str:
        return _signature(self.key, self.is_new, self.changes)


def _signature(key: Key, is_new: bool, changes: list[dict]) -> str:
    """The line and its new values: the same change of the same line has the same signature."""
    new = {c["field"]: _norm(c["new"]).casefold() for c in changes}
    raw = json.dumps([list(key), is_new, sorted(new.items())], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


async def snapshot(db, *, test: bool = False) -> dict[Key, dict | None] | None:
    """Every real order line's details (test lines with test=True). A key on more than one line is
    None: which one changed cannot be told, so it is never sent. None when auto-updates are off."""
    if not _cfg["enabled"]:
        return None
    flag = OrderCache.is_test.is_(True) if test else OrderCache.is_test.isnot(True)
    out: dict[Key, dict | None] = {}
    for r in (await db.execute(select(OrderCache).where(flag))).scalars():
        k = key_of(r)
        out[k] = None if k in out else values_of(r)
    return out


def compare(before: dict[Key, dict | None], after: dict[Key, dict | None]) -> list[Change]:
    """What changed between two snapshots. Nothing at all when there was no table before."""
    if not before:
        return []
    labels = {f["key"]: f["label"] for f in watchable()}
    watch = [w for w in _cfg["watch"] if w in labels]
    out: list[Change] = []
    for k, now in after.items():
        if now is None:
            continue
        was = before.get(k, "missing")
        base = dict(key=k, so_no=now["so_no"], po_no=now.get("po_no") or "", fg_item_code=now.get("fg_item_code") or "",
                    customer_name=now.get("customer_name") or "")
        if was == "missing":
            if _cfg["new_lines"]:
                out.append(Change(**base, is_new=True))
            continue
        if was is None:
            continue
        diffs = [{"field": f, "label": labels[f], "old": _norm(was.get(f)), "new": _norm(now.get(f))}
                 for f in watch if _norm(was.get(f)).casefold() != _norm(now.get(f)).casefold()
                 # a quiet stage, or a move the customer would not read as news (Status wording page)
                 and not (f == "real_status" and not status_names.worth_telling(was.get(f), now.get(f)))]
        if diffs:
            out.append(Change(**base, changes=diffs))
    return out


# ---------------- acting on them ----------------
async def after_refresh(before: dict | None) -> None:
    """Called by the order refresh once the new table is in. Never raises."""
    if before is None:
        return
    try:
        async with session_scope() as db:
            after = await snapshot(db)
        if after is not None:
            await handle(compare(before, after), source="order refresh")
    except Exception as e:  # noqa: BLE001 - the refresh itself already succeeded; say so, do not undo it
        log.exception("auto_updates_failed")
        await alerts.notify("Order auto-updates failed", f"{type(e).__name__}: {e}", topic="order_updates")


def values_of(row: OrderCache) -> dict:
    return {**wa_send.order_values(row), "customer_name": row.customer_name or ""}


async def test_order_changed(old: dict | None, new: OrderCache) -> None:
    """A test order added (old=None) or changed (old = values_of(it) before the change) on the Test
    data page: the same path as a real change. Never raises."""
    if not _cfg["enabled"]:
        return
    try:
        k = key_of(new)
        # a line that was not there before is new - not "no table at all", which never sends
        before = {k: old} if old is not None else {("", "", ""): {}}
        await handle(compare(before, {k: values_of(new)}), source="test data")
    except Exception as e:  # noqa: BLE001 - the test order itself was saved; say what went wrong
        log.exception("auto_updates_test_order_failed")
        await alerts.notify("Order auto-updates failed", f"{type(e).__name__}: {e}", topic="order_updates")


async def handle(changes: list[Change], source: str) -> list[int]:
    """Write the changes down, then act on them as the sending mode says: send now (auto), wait for a
    person (manual), or wait for the daily send (daily). Too many at once are always held - counting
    only the lines someone may actually get a message about: a factory-wide status change touching
    hundreds of other customers' lines must not hold back the picked customers' own updates."""
    if not changes:
        return []
    mode = _cfg["mode"]
    async with session_scope() as db:
        rows = [OrderUpdate(created_at=utcnow(), source=source, so_no=c.so_no, po_no=c.po_no or None, fg_item_code=c.fg_item_code or None,
                            customer_name=c.customer_name, is_new=c.is_new, signature=c.signature(),
                            changes=json.dumps(c.changes, ensure_ascii=False), status="held", detail=None)
                for c in changes]
        db.add_all(rows)
        await db.flush()
        ids = [r.id for r in rows]
        reach: list[OrderUpdate] = []
        owner_cache: dict = {}
        for r in rows:
            line = await _line(db, r)
            owners = await wa_send.owners(db, line, owner_cache) if line is not None else []
            if line is not None and not any(_may_get(c) for c in owners):
                r.status, r.detail = "no_number", _nobody(owners)  # nobody to tell: never counts, never waits
            else:
                reach.append(r)  # a line not found (yet) is checked again when it is sent
        held = len(reach) > _cfg["max_batch"]
        if held:
            status, detail = "held", (f"{len(reach)} lines that customers would be told about changed in one go "
                                      f"(the limit is {_cfg['max_batch']}), so nothing was sent. Check them and "
                                      "send or discard.")
        elif mode == "manual":
            status, detail = "held", "Sending is set to manual: check it, then send or discard."
        elif mode == "daily":
            status, detail = "queued", f"Goes out in the daily send at {_cfg['daily_time']} (India time)."
        elif not in_hours():
            status, detail = "queued", out_of_hours_text()
        else:
            status, detail = "queued", None  # sent straight away below, with anything kept for the sending hours
        for r in reach:
            r.status, r.detail = status, detail
        send_ids = [r.id for r in reach]
    log.info("order_updates_found", count=len(ids), to_tell=len(send_ids), held=held, mode=mode, source=source)
    if held:
        await alerts.notify(f"{len(send_ids)} order updates are waiting for you",
                            f"One {source} changed {len(send_ids)} order lines that customers would be told about, "
                            f"more than the {_cfg['max_batch']} allowed at once, so no customer was messaged. Open "
                            "Auto updates on the dashboard to send or discard them.", level="warning", topic="order_updates")
        return ids
    if mode in ("manual", "daily") or not send_ids or not in_hours():
        return ids
    await release_queued(by="auto update")  # these, and any kept from outside the sending hours
    return ids


async def _keep_waiting(ids: list[int], by: str, why: str) -> None:
    async with session_scope() as db:
        for i in ids:
            u = await db.get(OrderUpdate, i)
            if u is not None and u.status in WAITING:
                # held stays held; queued is tried again by itself (next refresh, or when the hours start)
                u.detail = why if u.status == "held" else why.replace(
                    "Send it again from Auto updates.", "It is tried again by itself, or send it now from Auto updates.")
                u.handled_by = by
    await alerts.notify_throttled("auto_updates_wati_down", "Order auto-updates are waiting for WATI", why,
                                  level="warning", min_interval_s=3600, topic="order_updates")
    return None


def _nobody(owners: list) -> str:
    """Why nobody gets this update - the same words the send uses."""
    if not owners:
        return "No customer number on the customer list for this order."
    if all(blocked(c.phone_e164) for c in owners):
        return (f"{len(owners)} number(s) own this order, and all are on the \"Never send\" list "
                "(Auto updates -> Who gets them).")
    if _cfg["audience"] == "selected":
        return (f"{len(owners)} number(s) own this order, but none of them is one of the customers "
                "picked under Auto updates -> Who gets them.")
    return (f"{len(owners)} number(s) own this order, but auto updates go to test numbers only "
            "for now (Auto updates -> Who gets them).")


def _line_key(u: OrderUpdate) -> Key:
    return (_norm(u.so_no).upper(), _norm(u.po_no).upper(), _norm(u.fg_item_code).upper())


# ---------------- sending hours ----------------
def _mins(hhmm: str) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return h * 60 + m


def _clock(hhmm: str) -> str:
    """09:00 -> 9:00 AM, 19:00 -> 7:00 PM."""
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def in_hours(now: datetime | None = None) -> bool:
    """Inside the sending hours (India time) - always, when they are switched off."""
    if not _cfg.get("hours_on"):
        return True
    t = (now or utcnow()) + IST
    return _mins(_cfg["hours_from"]) <= t.hour * 60 + t.minute < _mins(_cfg["hours_to"])


def in_hours_at(at: datetime | None) -> bool:
    """Was this moment (UTC) inside the sending hours? A change found then is a daytime change."""
    return in_hours(at) if at is not None else True


def opens_text(now: datetime | None = None) -> str:
    """When the sending hours next start: "9:00 AM" today, or "9:00 AM tomorrow" after they ended."""
    t = (now or utcnow()) + IST
    later_today = t.hour * 60 + t.minute < _mins(_cfg["hours_from"])
    return _clock(_cfg["hours_from"]) + ("" if later_today else " tomorrow")


def out_of_hours_text(now: datetime | None = None) -> str:
    return (f"Outside the sending hours ({_clock(_cfg['hours_from'])} to {_clock(_cfg['hours_to'])}, India time): "
            f"goes out at {opens_text(now)}.")


async def _schedule(ids: list[int], by: str) -> None:
    """Outside the sending hours: keep these for when the hours start, whoever pressed Send."""
    async with session_scope() as db:
        for i in ids:
            u = await db.get(OrderUpdate, i)
            if u is not None and u.status in WAITING:
                u.status, u.detail, u.handled_by = "queued", out_of_hours_text(), by
    log.info("order_updates_scheduled_for_hours", count=len(ids), by=by)


async def release_queued(by: str = "sending hours started") -> int | None:
    """Send what is waiting for the sending hours, once they are open: everything scheduled when the
    updates go out at once or by hand, and in the once-a-day mode only a daily send that was missed.
    Never sends while auto-updates are off or outside the hours."""
    if not _cfg["enabled"] or not in_hours():
        return None
    async with session_scope() as db:
        q = select(OrderUpdate.id).where(OrderUpdate.status == "queued")
        if _cfg["mode"] == "daily":
            q = q.where(OrderUpdate.created_at < last_daily_time())  # the rest wait for today's daily send
        ids = list((await db.execute(q)).scalars())
    if not ids:
        return None
    # kept for the sending hours (not the once-a-day mode): every line that changed gets its latest status
    bid = await send_daily(by=by, only=ids, send_back=_cfg["mode"] != "daily", night=True)
    if order_digest.on() and order_digest.due_today() and by != "night digest":
        await order_digest.send(by=by)  # today's digest already went (or goes now): these must not wait a day
    return bid


async def run_hours_job() -> None:
    """The scheduler's job at the start of the sending hours. Never raises."""
    try:
        await release_queued()
    except Exception as e:  # noqa: BLE001
        log.exception("order_updates_hours_failed")
        await alerts.notify("Order updates kept for the sending hours were not sent", f"{type(e).__name__}: {e}",
                            topic="order_updates")


async def recheck_held() -> None:
    """At startup: lines held by the safety limit before it counted only the customers who would be
    told. Those nobody would get are marked not sent; the rest go out if they are within the limit
    (or wait for the sending hours). Never raises."""
    try:
        if not _cfg["enabled"]:
            return
        async with session_scope() as db:
            rows = (await db.execute(select(OrderUpdate).where(
                OrderUpdate.status == "held", OrderUpdate.detail.like("%changed in one go%")))).scalars().all()
            reach, cache = [], {}
            for r in rows:
                line = await _line(db, r)
                owners = await wa_send.owners(db, line, cache) if line is not None else []
                if line is not None and not any(_may_get(c) for c in owners):
                    r.status, r.detail = "no_number", _nobody(owners)
                else:
                    reach.append(r.id)
        if rows:
            log.info("order_updates_held_rechecked", held=len(rows), to_tell=len(reach))
        if reach and len(reach) <= _cfg["max_batch"] and _cfg["mode"] == "auto":
            await send(reach, by="auto update (held lines checked again)")
    except Exception:  # noqa: BLE001
        log.exception("order_updates_recheck_failed")


def last_daily_time(now: datetime | None = None) -> datetime:
    """The most recent moment (UTC, naive like every stored time) the daily send was due."""
    now = now or utcnow()
    h, m = (int(x) for x in _cfg["daily_time"].split(":"))
    due = (now + IST).replace(hour=h, minute=m, second=0, microsecond=0) - IST
    return due if due <= now else due - timedelta(days=1)


# One send, daily send or discard at a time. Two people pressing Send together, or "Send now" while the
# scheduled daily send runs, both read the same updates as waiting and both sent them. Inside the lock
# each one checks again that an update is still waiting before it does anything with it.
_lock = asyncio.Lock()


async def send_daily(by: str = "daily send", only: list[int] | None = None, send_back: bool = False,
                     night: bool = False) -> int | None:
    if not in_hours():
        if only:
            await _schedule(only, by)
        return None  # a daily send due outside the hours (a restart): release_queued sends it later
    async with _lock:
        return await _send_daily(by, only, send_back, night)


async def _send_daily(by: str = "daily send", only: list[int] | None = None, send_back: bool = False,
                      night: bool = False) -> int | None:
    """Send everything waiting for the daily send: one message per order line, with its latest details.
    Older changes of the same line are marked replaced, and a line that changed back to how it was
    gets nothing. Returns the broadcast id, if any. The scheduled send does nothing while auto-updates
    are off; `only` (a person pressing Send now) sends those queued updates whatever the switch says."""
    if only is None and (not _cfg["enabled"] or _cfg["mode"] != "daily"):
        return None  # switched off, or no longer "once a day": queued ones wait for a person (see save)
    ids: list[int] = []
    async with session_scope() as db:
        q = select(OrderUpdate).where(OrderUpdate.status == "queued").order_by(OrderUpdate.id)
        if only is not None:
            q = q.where(OrderUpdate.id.in_(only))
        rows = list((await db.execute(q)).scalars())
        groups: dict[Key, list[OrderUpdate]] = {}
        for u in rows:
            groups.setdefault(_line_key(u), []).append(u)
        for key, group in groups.items():
            last = group[-1]
            for u in group[:-1]:
                u.status, u.handled_by = "replaced", by
                u.detail = "This line changed again later; only its latest status is sent."
            if len(group) > 1:
                first_old: dict[str, str] = {}
                latest: dict[str, dict] = {}
                for u in group:
                    for c in json.loads(u.changes or "[]"):
                        first_old.setdefault(c["field"], c["old"])
                        latest[c["field"]] = c
                merged = [{**c, "old": first_old[f]} for f, c in latest.items()
                          if _norm(first_old[f]).casefold() != _norm(c["new"]).casefold()
                          # a quiet stage, or nothing new to the customer (Status wording page)
                          and not (f == "real_status" and not status_names.worth_telling(first_old[f], c["new"]))]
                is_new = any(u.is_new for u in group)
                if not merged and not is_new and send_back:
                    # the owner's choice: a line that changed overnight hears its latest status at the start
                    # of the sending hours even when it came back to where it was (still never the same
                    # status twice within 24 hours - the repeat check below)
                    merged = [{**c, "old": first_old[f]} for f, c in latest.items()]
                if not merged and not is_new:
                    last.status, last.handled_by = "discarded", by
                    last.detail = "It changed back to how it was before the daily send, so there was nothing to tell."
                    continue
                last.changes, last.is_new = json.dumps(merged, ensure_ascii=False), is_new
                last.signature = _signature(key, is_new, merged)
            ids.append(last.id)
    log.info("order_updates_daily", lines=len(ids), queued=len(rows))
    return await _send(ids, by=by, night=night) if ids else None


async def catch_up_daily() -> None:
    """At startup: a daily send that was due while the server was asleep or restarting goes out now.
    Never raises."""
    try:
        if not _cfg["enabled"]:
            return
        async with session_scope() as db:
            overdue = await db.scalar(select(func.count(OrderUpdate.id)).where(
                OrderUpdate.status == "queued", OrderUpdate.created_at < last_daily_time()))
        if overdue:
            log.info("order_updates_daily_catch_up", overdue=overdue)
            await send_daily(by="daily send (caught up after a restart)")
        await recheck_held()
        await release_queued(by="sending hours (caught up after a restart)")
        await order_digest.catch_up()
    except Exception:  # noqa: BLE001
        log.exception("order_updates_daily_catch_up_failed")


async def run_daily_job() -> None:
    """The scheduler's daily job. Never raises."""
    try:
        await send_daily()
    except Exception as e:  # noqa: BLE001
        log.exception("order_updates_daily_failed")
        await alerts.notify("The daily order-update send failed", f"{type(e).__name__}: {e}", topic="order_updates")


def blocked(phone: str) -> bool:
    """On the "never send" list: no auto-update, whoever the updates go to."""
    return phone in (_cfg.get("blocked") or [])


def _may_get(c: Customer) -> bool:
    if blocked(c.phone_e164):
        return False
    if _cfg["audience"] == "everyone":
        return True
    if _cfg["audience"] == "selected":
        return c.phone_e164 in _cfg["customers"]
    return bool(c.is_test) or bot_mode.is_test_number(c.phone_e164)


async def _line(db, u: OrderUpdate) -> OrderCache | None:
    """The order line as it is NOW (ids change at every refresh)."""
    want = (_norm(u.so_no).upper(), _norm(u.po_no).upper(), _norm(u.fg_item_code).upper())
    rows = (await db.execute(select(OrderCache).where(func.upper(OrderCache.so_no) == want[0]))).scalars().all()
    rows = [r for r in rows if key_of(r) == want] or [r for r in rows if key_of(r)[0] == want[0] and key_of(r)[2] == want[2]]
    return rows[0] if len(rows) == 1 else None


async def send(ids: list[int], by: str) -> int | None:
    """Send these updates (new, or held ones a person released). Returns the broadcast id, if any.
    Outside the sending hours they are scheduled for when the hours start instead."""
    if not in_hours():
        await _schedule(ids, by)
        return None
    async with _lock:
        return await _send(ids, by)


async def _send(ids: list[int], by: str, night: bool = False) -> int | None:
    """`night`: these were kept from outside the sending hours and released automatically, so a
    customer on the night-digest list gets them in the digest instead of one message each."""
    digest = night and order_digest.on()
    if _cfg["template"]:
        cat = await wa_send.catalogue()
        if not cat["ok"]:
            # WATI did not answer the template list (timeout, 5xx, 429): that says nothing about the
            # template. Keep the updates waiting so a person can send them - marking them "failed" lost
            # them for good, since the next refresh no longer sees the change.
            return await _keep_waiting(ids, by, f"WATI did not answer when the template list was checked "
                                                 f"({cat['detail'][:160]}), so nothing was sent. Send it again "
                                                 "from Auto updates.")
    tpl = await wa_send.find(_cfg["template"], _cfg["language"]) if _cfg["template"] else None
    pairs: list[tuple[str, int]] = []
    since = utcnow() - REPEAT_WINDOW
    async with session_scope() as db:
        # still waiting: one sent, discarded or replaced in the meantime is left as it is
        updates = [u for u in [await db.get(OrderUpdate, i) for i in ids] if u is not None and u.status in WAITING]
        ids = [u.id for u in updates]
        for u in updates:
            u.handled_by = by
            if tpl is None:
                u.status, u.detail = "failed", (f'The template "{_cfg["template"]}" is not an approved WhatsApp '
                                                 "template in WATI any more. Choose another one on Auto updates.")
                continue
            line = await _line(db, u)
            if line is None:
                u.status, u.detail = "failed", "This order line is no longer in the order table, or is on it twice."
                continue
            u.order_id = line.id
            earlier = (await db.execute(select(OrderUpdate).where(
                OrderUpdate.signature == u.signature, OrderUpdate.status == "sent", OrderUpdate.created_at >= since,
                OrderUpdate.id != u.id))).scalars().all()
            # only one that really reached someone counts: a send WhatsApp refused may be tried again
            if any([await _reached(db, e) for e in earlier]):
                u.status, u.detail = "repeat", "The same change was already sent in the last 24 hours."
                continue
            owners = await wa_send.owners(db, line)
            allowed = [c for c in owners if _may_get(c)]
            if not allowed:
                u.status, u.detail = "no_number", _nobody(owners)
                continue
            later = [c for c in allowed if c.phone_e164 in _cfg["digest_customers"]] \
                if digest and not in_hours_at(u.created_at) else []
            for c in later:
                order_digest.add(db, c.phone_e164, u)
            now = [c for c in allowed if c not in later]
            if not now:
                u.status, u.detail = "digest", order_digest.due_text()
                continue
            u.status, u.detail = "sent", None
            pairs += [(c.phone_e164, line.id) for c in now if (c.phone_e164, line.id) not in pairs]
        await db.flush()
    if tpl is None:
        await alerts.notify("Order auto-updates are not being sent",
                            f'The template "{_cfg["template"]}" is not an approved template in WATI.', topic="order_updates")
        return None
    if not pairs:
        return None
    bid = await wa_send.launch(tpl, _cfg["params"], pairs, by="Auto update")
    async with session_scope() as db:
        for i in ids:
            u = await db.get(OrderUpdate, i)
            if u is not None and u.status == "sent":
                u.broadcast_id = bid
    return bid


WAITING = ("held", "queued")  # updates a person may still send or discard
FINISHED_UNSENT = ("replaced", "discarded")  # a person may still choose to send these after all


async def resend(ids: list[int], by: str) -> tuple[int, int | None]:
    """Send updates that were replaced or discarded after all (a person asked for them on the log).
    One message per order line and number, with the line's CURRENT details - never twice for the same
    line in one go. Only within the sending hours: outside them the 9 AM merge would discard them again.
    Returns (how many updates, broadcast id)."""
    async with _lock:
        async with session_scope() as db:
            rows = (await db.execute(select(OrderUpdate).where(
                OrderUpdate.id.in_(ids), OrderUpdate.status.in_(FINISHED_UNSENT)))).scalars().all()
            for u in rows:
                u.status, u.detail, u.handled_by = "held", "Sent again by a person from the update log.", by
            got = [u.id for u in rows]
        if not got:
            return 0, None
        return len(got), await _send(got, by)


async def _results(db, broadcast_id: int | None) -> list[dict]:
    b = await db.get(TemplateBroadcast, broadcast_id) if broadcast_id else None
    return json.loads(b.results or "[]") if b is not None else []


async def _reached(db, u: OrderUpdate) -> bool:
    """Did this update reach at least one number? Still sending counts as yes (no double send)."""
    b = await db.get(TemplateBroadcast, u.broadcast_id) if u.broadcast_id else None
    if b is None:
        return True  # handed over but not recorded yet: assume it is on its way
    mine = [x for x in json.loads(b.results or "[]") if x.get("order_id") == u.order_id]
    return any(x.get("state") == "sent" for x in mine) or (b.status == "running" and not mine)


async def discard(ids: list[int], by: str) -> int:
    n = 0
    async with _lock, session_scope() as db:
        for i in ids:
            u = await db.get(OrderUpdate, i)
            if u is not None and u.status in WAITING:
                u.status, u.handled_by, u.detail = "discarded", by, f"Discarded by {by}."
                n += 1
    return n


# ---------------- the log ----------------
async def recent(db, limit: int = 200, status: str = "", statuses: tuple[str, ...] = ()) -> list[dict]:
    q = select(OrderUpdate).order_by(OrderUpdate.id.desc()).limit(limit)
    if status:
        q = q.where(OrderUpdate.status == status)
    if statuses:
        q = q.where(OrderUpdate.status.in_(statuses))
    return await _describe((await db.execute(q)).scalars().all(), db)


LOG_SCAN_MAX = 5000  # the log is searched over its newest 5000 matching lines


async def search(db, *, q: str = "", statuses: tuple[str, ...] = (), change: str = "", date_from: str = "",
                 date_to: str = "", limit: int = 50, offset: int = 0) -> dict:
    """The Latest updates log, filtered: words to find (SO, PO, item, customer, or a value it changed
    from/to), results, what changed, and India-time dates. Returns one page plus how many there are
    of each result, so the filter buttons can show their counts."""
    stmt = select(OrderUpdate).order_by(OrderUpdate.created_at.desc(), OrderUpdate.id.desc()).limit(LOG_SCAN_MAX)
    for word in q.split()[:6]:
        like = f"%{word.replace('%', '').replace('_', '')}%"
        stmt = stmt.where(OrderUpdate.so_no.ilike(like) | OrderUpdate.po_no.ilike(like)
                          | OrderUpdate.fg_item_code.ilike(like) | OrderUpdate.customer_name.ilike(like)
                          | OrderUpdate.changes.ilike(like))
    if change == "new":
        stmt = stmt.where(OrderUpdate.is_new.is_(True))
    elif change:
        stmt = stmt.where(OrderUpdate.changes.like(f'%"field": "{change.replace("%", "")}"%'))
    for value, end in ((date_from, False), (date_to, True)):
        try:
            day = datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            continue
        at = day + timedelta(days=1 if end else 0) - IST  # India midnight, in UTC
        stmt = stmt.where(OrderUpdate.created_at < at if end else OrderUpdate.created_at >= at)
    rows = (await db.execute(stmt)).scalars().all()
    items = await _describe(rows, db)
    counts: dict[str, int] = {}
    for i in items:  # "failed" is only known once the WhatsApp results are read, so count after
        counts[i["status"]] = counts.get(i["status"], 0) + 1
    if statuses:
        items = [i for i in items if i["status"] in statuses]
    return {"items": items[offset:offset + limit], "total": len(items), "counts": counts,
            "capped": len(rows) >= LOG_SCAN_MAX}


async def _describe(rows, db) -> list[dict]:
    results: dict[int, list[dict]] = {}
    for bid in {r.broadcast_id for r in rows if r.broadcast_id}:
        b = await db.get(TemplateBroadcast, bid)
        results[bid] = json.loads(b.results or "[]") if b is not None else []
    out = []
    for r in rows:
        sends = [{"phone": x.get("phone"), "name": x.get("name"), "state": x.get("state"), "error": x.get("error")}
                 for x in results.get(r.broadcast_id or 0, []) if x.get("order_id") == r.order_id]
        status, detail = r.status, r.detail or ""
        if status == "sent" and sends and not any(x["state"] == "sent" for x in sends):
            # handed to WhatsApp, but no number got it: say so instead of "sent"
            status, detail = "failed", detail or "WhatsApp did not deliver it to any number."
        out.append({"id": r.id, "at": r.created_at.isoformat() if r.created_at else None, "source": r.source,
                    "so_no": r.so_no, "po_no": r.po_no or "", "fg_item_code": r.fg_item_code or "",
                    "customer_name": r.customer_name or "", "is_new": r.is_new, "changes": json.loads(r.changes or "[]"),
                    "status": status, "detail": detail, "broadcast_id": r.broadcast_id,
                    "handled_by": r.handled_by or "", "sends": sends})
    return out
