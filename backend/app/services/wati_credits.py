"""WATI credits: the account's balance, and proof of what the site spent it on.

WATI tells us only the balance (GET /api/ext/v3/account/credits: credit, welcomeCredit,
remainingFreeConversationsCount, currency, autoChargeEnabled). It does not say which message cost
what. So:
  - the balance is read every 15 minutes and kept (wati_credits): the balance history, and how much
    went down (spent) or up (topped up) each day;
  - every template this site hands to WATI is written down (paid_sends) - templates are what WATI
    charges for; bot replies inside the 24 hours after a customer writes are free;
  - each paid message is priced at the rates the owner enters from their WATI bill, so the page can
    put the site's own spending next to what the balance really lost. The gap is what was spent
    outside this site (broadcasts sent from inside WATI, for example).

Settings, in app_settings "wati_credits": {"rates": {"UTILITY": 0.12, "MARKETING": 0.88,
"AUTHENTICATION": 0.12}, "low_alert": 500}.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import func, select

from ..config import get_settings
from ..db import session_scope
from ..models import AppSetting, PaidSend, WatiCredit, utcnow

log = structlog.get_logger(__name__)

PATH = "/api/ext/v3/account/credits"
KEY = "wati_credits"
CATEGORIES = ("UTILITY", "MARKETING", "AUTHENTICATION")
_cfg: dict = {"rates": {}, "low_alert": None}
# the last reading: {"ok", "at", "error", ...the balance}; the address that answered is kept so the
# next reading goes straight to it
_last: dict = {}
_good_url: str | None = None


# ---------------- settings ----------------
def config() -> dict:
    return {"rates": dict(_cfg.get("rates") or {}), "low_alert": _cfg.get("low_alert")}


def _num(v, cap: float) -> float | None:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return round(n, 4) if 0 <= n <= cap else None


def _clean(given) -> dict:
    given = given if isinstance(given, dict) else {}
    rates = given.get("rates") if isinstance(given.get("rates"), dict) else {}
    out_rates = {c: r for c in CATEGORIES if (r := _num(rates.get(c), 1000)) is not None}
    low = given.get("low_alert")
    return {"rates": out_rates, "low_alert": None if low in (None, "") else _num(low, 10_000_000)}


async def load() -> None:
    try:
        async with session_scope() as db:
            row = await db.get(AppSetting, KEY)
        if row is not None:
            _cfg.clear()
            _cfg.update(_clean(json.loads(row.value)))
    except Exception as e:  # noqa: BLE001 - a broken row must not stop the server
        log.warning("wati_credits_load_failed", error=str(e))


async def save(given: dict) -> dict:
    new = _clean(given)
    async with session_scope() as db:
        row = await db.get(AppSetting, KEY)
        value = json.dumps(new)
        if row is None:
            db.add(AppSetting(key=KEY, value=value, is_secret=False))
        else:
            row.value = value
    _cfg.clear()
    _cfg.update(new)
    return config()


# ---------------- reading the balance ----------------
def _urls() -> list[str]:
    """WATI documents the credits address on the bare server (https://live-mt-server.wati.io/api/...),
    while this account's other calls carry the tenant id (https://live-mt-server.wati.io/123456/api/...).
    Both are tried; whichever answers is used from then on."""
    base = get_settings().wati_base_url.strip().rstrip("/")
    parts = urlsplit(base)
    host = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else base
    out = [u for u in (_good_url, host + PATH, base + PATH) if u]
    return list(dict.fromkeys(out))


def parse(data) -> dict | None:
    """WATI's AccountCreditsDto, wherever it sits in the answer ({...}, {"data": {...}}, {"result": {...}})."""
    for d in (data, (data or {}).get("data") if isinstance(data, dict) else None,
              (data or {}).get("result") if isinstance(data, dict) else None):
        if isinstance(d, dict) and "credit" in d:
            def f(k):
                try:
                    return float(d.get(k) or 0)
                except (TypeError, ValueError):
                    return 0.0
            free = d.get("remainingFreeConversationsCount")
            return {"credit": f("credit"), "welcome_credit": f("welcomeCredit"),
                    "free_left": int(free) if isinstance(free, (int, float)) else None,
                    "currency": str(d.get("currency") or "")[:10], "auto_charge": d.get("autoChargeEnabled")
                    if isinstance(d.get("autoChargeEnabled"), bool) else None}
    return None


async def fetch() -> dict:
    """{"ok": True, credit...} or {"ok": False, "error": why}. Never raises."""
    global _good_url
    s = get_settings()
    if s.wati_mocked:
        return {"ok": False, "error": "WATI is in test mode here (no real account), so there is no balance to read."}
    if not s.wati_token.strip() or not s.wati_base_url.strip():
        return {"ok": False, "error": "The WATI address or API key is not set (Settings)."}
    from .wati import WatiClient, _http

    headers = WatiClient()._headers()
    own = s.wati_credits_token.strip()
    if own:  # the scoped key made for this, when the owner added one
        headers["Authorization"] = own if own.lower().startswith("bearer ") else f"Bearer {own}"
    problem = ""
    for url in _urls():
        try:
            r = await _http().get(url, headers=headers, timeout=15)
        except httpx.HTTPError as e:
            problem = f"WATI did not answer ({type(e).__name__})."
            continue
        if r.status_code == 200:
            try:
                got = parse(r.json())
            except ValueError:
                got = None
            if got is not None:
                _good_url = url
                return {"ok": True, **got}
            problem = "WATI answered, but not with a balance."
        elif r.status_code in (401, 403):
            problem = (f"WATI refused to show the balance ({r.status_code}). " + (
                "The WATI key for credits was refused: check it has the accountv3:read permission and belongs to this "
                "WATI account." if own else
                "Your main WATI key cannot read credits. In WATI open Developers > API keys & agents, create a key "
                "with the accountv3:read permission, and paste it under 'WATI key for credits' on this page."))
        elif r.status_code == 404:
            problem = problem or "WATI has no credits address for this account (404)."
        else:
            problem = f"WATI answered {r.status_code} when asked for the balance."
    return {"ok": False, "error": problem or "WATI could not be asked for the balance."}


async def check() -> dict:
    """Read the balance, keep it, and warn when it is low. The scheduler runs this every 15 minutes.
    Never raises."""
    global _last
    try:
        got = await fetch()
        got["at"] = utcnow().isoformat()
        if got["ok"]:
            async with session_scope() as db:
                db.add(WatiCredit(credit=got["credit"], welcome_credit=got["welcome_credit"], free_left=got["free_left"],
                                  currency=got["currency"] or None, auto_charge=got["auto_charge"]))
            low = _cfg.get("low_alert")
            if low is not None and got["credit"] < low:
                from . import alerts

                await alerts.notify_throttled(
                    "wati_credits_low", "WATI credits are running low",
                    f"Balance {got['currency']} {got['credit']:.2f} is below {low:.2f}. Top up in WATI, or template "
                    "messages (order auto-updates, bulk sends) will stop going out.",
                    level="warning", min_interval_s=6 * 3600, topic="wati_status")
        else:
            log.info("wati_credits_unread", error=got["error"])
        _last = got
        return got
    except Exception as e:  # noqa: BLE001
        log.exception("wati_credits_check_failed")
        _last = {"ok": False, "error": f"{type(e).__name__}: {e}", "at": utcnow().isoformat()}
        return _last


def last() -> dict:
    return dict(_last)


# ---------------- writing down each paid message ----------------
async def record_send(phone: str, template: str, source: str) -> None:
    """One template handed to WATI. Its category (utility, marketing ...) comes from the template list
    already loaded, when it is (WATI is not asked again for every message). Never raises: the message
    itself already went."""
    try:
        from . import wa_send

        known = ((wa_send._cache.get("data") or {}).get("templates")) or []
        category = next((str(t.get("category") or "").upper()[:20] for t in known if t.get("name") == template), "")
        async with session_scope() as db:
            db.add(PaidSend(phone=str(phone)[:20], template=str(template)[:120], category=category,
                            source=str(source or "")[:60]))
    except Exception:  # noqa: BLE001
        log.exception("paid_send_record_failed")


async def backfill() -> int:
    """Once, when the paid-message list is still empty: the templates already in the chat log, so the
    page has history from before this module. Never raises."""
    try:
        from ..models import MessageLog

        async with session_scope() as db:
            if await db.scalar(select(func.count(PaidSend.id))):
                return 0
            rows = (await db.execute(select(MessageLog).where(MessageLog.direction == "out",
                                                              MessageLog.msg_type == "template"))).scalars().all()
            for m in rows:
                text = m.text or ""
                name = text[1:text.index("]")] if text.startswith("[") and "]" in text else ""
                db.add(PaidSend(at=m.created_at, phone=m.phone_e164, template=name[:120] or "?", category="",
                                source="agent" if m.step_after == "agent" else "dashboard"))
            n = len(rows)
        log.info("paid_sends_backfilled", count=n)
        return n
    except Exception:  # noqa: BLE001
        log.exception("paid_sends_backfill_failed")
        return 0


# ---------------- the report ----------------
def source_label(source: str, auto_ids: set[int]) -> str:
    s = source or ""
    if s == "admin-otp":
        return "Sign-in code"
    if s.startswith("workflow-"):
        return "Workflow"
    if s.startswith("dashboard-"):
        tail = s.split("-", 1)[1]
        if tail.isdigit():
            return "Order auto-update" if int(tail) in auto_ids else "Bulk send"
        return "Sent by hand"
    if s == "agent":
        return "Sent by hand"
    return "Bulk send" if s == "dashboard" else (s or "Other")


def price(category: str) -> float | None:
    """The rate for a template of this category; a template of unknown category is priced as utility."""
    rates = _cfg.get("rates") or {}
    return rates.get(category) if category in rates else rates.get("UTILITY")


async def report(db, start: datetime, end: datetime) -> dict:
    """Everything the credits page shows for [start, end) (UTC)."""
    from ..models import Customer, MessageLog, OrderUpdate

    snaps = (await db.execute(select(WatiCredit).where(WatiCredit.at < end).where(WatiCredit.at >= start - timedelta(days=1))
                              .order_by(WatiCredit.at))).scalars().all()
    latest = (await db.execute(select(WatiCredit).order_by(WatiCredit.at.desc()).limit(1))).scalar_one_or_none()
    # day by day (India time): the balance at the end of the day, how much it went down and up
    ist = timedelta(hours=5, minutes=30)
    days: dict[str, dict] = {}
    prev: WatiCredit | None = None
    for s in snaps:
        if prev is not None and s.at >= start:
            day = (s.at + ist).date().isoformat()
            d = days.setdefault(day, {"day": day, "spent": 0.0, "topped_up": 0.0, "balance": s.credit})
            diff = s.credit - prev.credit
            if diff < 0:
                d["spent"] += -diff
            else:
                d["topped_up"] += diff
            d["balance"] = s.credit
        prev = s
    daily = [{**d, "spent": round(d["spent"], 2), "topped_up": round(d["topped_up"], 2)} for d in sorted(days.values(), key=lambda x: x["day"])]

    sends = (await db.execute(select(PaidSend).where(PaidSend.at >= start, PaidSend.at < end)
                              .order_by(PaidSend.at.desc()))).scalars().all()
    auto_ids = {int(b) for (b,) in (await db.execute(select(OrderUpdate.broadcast_id).where(OrderUpdate.broadcast_id.isnot(None))
                                                     .distinct())).all()}
    phones = {p.phone for p in sends}
    names = {c.phone_e164: c.customer_name or "" for c in (await db.execute(
        select(Customer).where(Customer.phone_e164.in_(phones)))).scalars()} if phones else {}
    free = dict((await db.execute(select(MessageLog.phone_e164, func.count()).where(
        MessageLog.direction == "out", MessageLog.msg_type != "template",
        MessageLog.created_at >= start, MessageLog.created_at < end).group_by(MessageLog.phone_e164))).all())
    rated = bool(_cfg.get("rates"))
    items, per = [], {}
    for p in sends:
        cost = price(p.category)
        items.append({"at": p.at.isoformat(), "phone": p.phone, "name": names.get(p.phone, ""), "template": p.template,
                      "category": p.category or "", "source": source_label(p.source, auto_ids), "cost": cost})
        row = per.setdefault(p.phone, {"phone": p.phone, "name": names.get(p.phone, ""), "paid": 0, "cost": 0.0,
                                       "last": p.at.isoformat(), "free_replies": int(free.get(p.phone, 0))})
        row["paid"] += 1
        row["cost"] += cost or 0
    per_number = sorted(({**r, "cost": round(r["cost"], 2) if rated else None} for r in per.values()),
                        key=lambda r: (-r["paid"], r["phone"]))
    estimated = round(sum(i["cost"] or 0 for i in items), 2) if rated else None
    spent = round(sum(d["spent"] for d in daily), 2)
    by_source: dict[str, int] = {}
    for i in items:
        by_source[i["source"]] = by_source.get(i["source"], 0) + 1
    return {
        "now": None if latest is None else {"credit": latest.credit, "welcome_credit": latest.welcome_credit,
                                            "free_left": latest.free_left, "currency": latest.currency or "",
                                            "auto_charge": latest.auto_charge, "at": latest.at.isoformat()},
        "last_check": last(),
        "config": config(),
        "daily": daily,
        "history_since": snaps[0].at.isoformat() if snaps else None,
        "paid": len(items),
        "free_replies": int(sum(free.values())),
        "by_source": by_source,
        "per_number": per_number,
        "items": items,
        "check": {"spent": spent, "topped_up": round(sum(d["topped_up"] for d in daily), 2), "estimated": estimated,
                  "outside": None if estimated is None else round(spent - estimated, 2)},
    }


async def scheduled() -> None:
    """The 15-minute job: only once a WATI key for credits is added - the main key is refused (403),
    so asking with it every 15 minutes would only repeat that."""
    if get_settings().wati_credits_token.strip():
        await check()


async def start(read_now: bool = True) -> None:
    """At startup: the paid-message history from the chat log (first time only), then a first reading
    so the page has a balance at once rather than in 15 minutes. Never raises."""
    await backfill()
    if read_now:
        await scheduled()
