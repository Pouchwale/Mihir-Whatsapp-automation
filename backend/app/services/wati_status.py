"""Is WhatsApp (WATI) working right now? Kept up to date live.

WATI cannot tell us when it goes down, so the status is worked out from everything we do with it:
  * every message sent, every WATI call   -> proves the link (or shows it failing) instantly
  * every customer message that arrives   -> proves WATI is delivering to us
  * a light check (Settings: every 60 s)  -> only when no real traffic has proved it lately

States: up, down (2 failures in a row that are WATI's or the network's fault, or the token refused),
simulated (no token - nothing is sent), unknown (just started). Every change is stored with its reason,
written to the activity log and emailed to the "wati_status" list - once per change, not per failure.
"""
from __future__ import annotations

import asyncio
import time

import structlog
from sqlalchemy import desc, select

from ..config import get_settings
from ..db import session_scope
from ..models import WatiStatusEvent, utcnow

log = structlog.get_logger(__name__)

DOWN_AFTER = 2  # consecutive failures before we call it down (one blip is not an outage)

_s: dict = {"state": "unknown", "since": None, "reason": "", "last_ok_at": None, "last_fail_at": None,
            "last_inbound_at": None, "last_check_at": None, "fails": 0}
_last_ok_mono = 0.0
_lock = asyncio.Lock()


def snapshot() -> dict:
    s = get_settings()
    out = dict(_s)
    if s.wati_mocked:
        out["state"] = "simulated"
        out["reason"] = s.wati_config_problem or "No WATI token - messages are simulated, nothing reaches WhatsApp."
    return out


async def _change(state: str, reason: str) -> None:
    """Record a new state - only when it really changed."""
    async with _lock:
        if _s["state"] == state:
            return
        before = _s["state"]
        _s.update({"state": state, "since": utcnow().isoformat(), "reason": reason[:500]})
    from . import activity, alerts

    async def write() -> None:
        async with session_scope() as db:
            db.add(WatiStatusEvent(state=state, reason=reason[:1000]))

    activity.submit_write(write)

    await activity.record("system", f"wati_{state}", target="WATI", ok=state != "down",
                          detail={"from": before, "reason": reason}, actor=activity.Actor(name="system"))
    log.warning("wati_status_changed", state=state, before=before, reason=reason)
    if state == "down":
        await alerts.notify("WhatsApp (WATI) connection is DOWN",
                            f"{reason}\n\nCustomers' messages may not be answered until this is fixed. The status on "
                            "every dashboard page turns green again by itself when WATI works.", topic="wati_status")
    elif state == "up" and before == "down":
        await alerts.notify("WhatsApp (WATI) connection is back UP", reason or "Messages are going through again.",
                            level="info", topic="wati_status")


async def note_ok(source: str = "") -> None:
    global _last_ok_mono
    _last_ok_mono = time.monotonic()
    _s["last_ok_at"] = utcnow().isoformat()
    _s["fails"] = 0
    if _s["state"] != "up":
        await _change("up", f"WATI answered ({source})" if source else "WATI answered")


async def note_fail(source: str, error: str, *, certain: bool = False) -> None:
    """`certain`: the token was refused - no need to wait for a second failure."""
    _s["last_fail_at"] = utcnow().isoformat()
    _s["fails"] = (_s["fails"] or 0) + 1
    if certain or _s["fails"] >= DOWN_AFTER:
        await _change("down", f"{source}: {error}"[:500])


def note_inbound() -> None:
    _s["last_inbound_at"] = utcnow().isoformat()


async def probe(force: bool = False) -> dict:
    """The light check. Skipped while real traffic has proved the link within the probe interval."""
    from .wati import wati

    s = get_settings()
    if s.wati_mocked:
        return snapshot()
    if not force and time.monotonic() - _last_ok_mono < s.wati_probe_seconds:
        return snapshot()
    _s["last_check_at"] = utcnow().isoformat()
    try:
        res = await wati.check()
    except Exception as e:  # noqa: BLE001
        res = {"connected": False, "detail": str(e)}
    if res.get("connected"):
        await note_ok("connection check")
    else:
        detail = str(res.get("detail") or "no answer")
        await note_fail("connection check", detail, certain="rejected the token" in detail)
    return snapshot()


async def history(limit: int = 50) -> list[dict]:
    async with session_scope() as db:
        rows = (await db.execute(select(WatiStatusEvent).order_by(desc(WatiStatusEvent.id)).limit(limit))).scalars().all()
    return [{"at": r.at.isoformat(), "state": r.state, "reason": r.reason} for r in rows]


def _reset_for_tests() -> None:
    global _last_ok_mono
    _last_ok_mono = 0.0
    _s.update({"state": "unknown", "since": None, "reason": "", "last_ok_at": None, "last_fail_at": None,
               "last_inbound_at": None, "last_check_at": None, "fails": 0})
