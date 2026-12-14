"""Automatic recovery when the order table or the customer list cannot be fetched.

  first failure  -> email the "data_failure" list straight away, and retry in 1 minute
  still failing  -> retry again after 3, then 5 minutes (Settings: import_retry_minutes)
  all retries failed -> email again: "still failing, next try at the normal schedule"
  works again    -> email the "data_recovered" list

Customers are never left without data meanwhile: a failed import never touches the tables, so the bot
keeps answering from the last good import (order_refresh / customer_sync already guarantee that).
Every failure, retry and recovery is in the activity log.
"""
from __future__ import annotations

from datetime import datetime, timedelta

import structlog

from ..config import get_settings
from ..models import utcnow
from . import activity, alerts

log = structlog.get_logger(__name__)

LABEL = {"orders": "Order data (PPC table)", "customers": "Customer list"}


def _fresh() -> dict:
    return {"failing": False, "first_failed_at": None, "retries_done": 0, "next_retry_at": None,
            "last_error": None, "gave_up": False}


_state: dict[str, dict] = {"orders": _fresh(), "customers": _fresh()}


def delays() -> list[int]:
    raw = get_settings().import_retry_minutes or "1,3,5"
    try:
        out = [int(p) for p in raw.replace(" ", "").split(",") if p]
    except ValueError:
        out = []
    return [d for d in out if 0 < d <= 120][:10] or [1, 3, 5]


def status() -> dict:
    return {k: dict(v) for k, v in _state.items()}


async def _run(kind: str):
    from ..jobs import customer_sync, order_refresh

    return await (order_refresh.run() if kind == "orders" else customer_sync.run())


async def run_orders(trigger: str = "schedule"):
    return await run(kind="orders", trigger=trigger)


async def run_customers(trigger: str = "schedule"):
    return await run(kind="customers", trigger=trigger)


async def run(kind: str, trigger: str = "schedule"):
    row = await _run(kind)
    await after(kind, row, trigger)
    return row


async def after(kind: str, row, trigger: str = "schedule") -> None:
    """Decide what a finished import means: recovered, first failure, retry, or give up."""
    st = _state[kind]
    label = LABEL[kind]
    if row.ok:
        if st["failing"]:
            took = ""
            if st["first_failed_at"]:
                mins = int((utcnow() - datetime.fromisoformat(st["first_failed_at"])).total_seconds() // 60)
                took = f" after {mins} minute(s)"
            await activity.record("data", f"{kind}_recovered", target=label,
                                  detail={"retries": st["retries_done"], "trigger": trigger},
                                  actor=activity.Actor(name="system"))
            await alerts.notify(f"RECOVERED: {label} imports again{took}",
                                f"The import worked again ({trigger}, after {st['retries_done']} automatic "
                                f"retr{'y' if st['retries_done'] == 1 else 'ies'}). Last error was:\n{st['last_error']}\n\n"
                                f"Rows accepted now: {row.accepted}.", level="info", topic="data_recovered")
            _cancel_retry(kind)
            _state[kind] = _fresh()
        return

    error = (row.error or "unknown error")[:1500]
    plan = delays()
    first = not st["failing"]
    if first:
        st.update({"failing": True, "first_failed_at": utcnow().isoformat(), "retries_done": 0, "gave_up": False})
    st["last_error"] = error
    await activity.record("data", f"{kind}_import_failed", target=label, ok=False,
                          detail={"error": error, "trigger": trigger, "retries_done": st["retries_done"]},
                          actor=activity.Actor(name="system"))

    if st["retries_done"] < len(plan) and not (st["gave_up"] and trigger == "schedule"):
        if st["gave_up"]:  # a fresh scheduled failure after giving up starts a new round of retries
            st["retries_done"] = 0
            st["gave_up"] = False
        wait = plan[st["retries_done"]]
        at = utcnow() + timedelta(minutes=wait)
        st["retries_done"] += 1
        st["next_retry_at"] = at.isoformat()
        _schedule_retry(kind, wait)
        if first:
            await alerts.notify(f"FAILED: {label} could not be imported",
                                f"{error}\n\nCustomers are still answered from the last good import. Retrying "
                                f"automatically in {wait} minute(s), then after "
                                f"{', '.join(str(d) for d in plan[1:]) or '-'} minute(s). You will get another email "
                                "if the retries do not fix it, and one when it works again.",
                                topic="data_failure")
        else:
            alerts.recent.append({"title": f"{label}: retry {st['retries_done'] - 1} failed", "detail": error,
                                  "level": "warning", "topic": None, "at": utcnow().isoformat()})
        return

    # every retry used up
    already = st["gave_up"]
    st["gave_up"] = True
    st["next_retry_at"] = None
    s = get_settings()
    nxt = ("at the daily import time" if kind == "customers"
           else f"at the next scheduled refresh (every {s.order_refresh_minutes} minutes)")
    if already:
        # Already told. Orders refresh every few minutes, so repeating this at every failure was one
        # email every 5 minutes (~288 a day). A reminder every 6 hours, and the "working again" email.
        await alerts.notify_throttled(f"still_failing_{kind}", f"STILL FAILING: {label}",
                                      f"{error}\n\nCustomers are still answered from the last good import. The next "
                                      f"try is {nxt}. You get this reminder at most every 6 hours, and an email "
                                      "when it works again.", min_interval_s=6 * 3600, topic="data_failure")
        return
    await alerts.notify(f"STILL FAILING: {label} after {len(plan)} automatic retries",
                        f"{error}\n\nCustomers are still answered from the last good import, which is getting older. "
                        f"The next try is {nxt}; a manual 'Refresh now' in Data sources also works. "
                        "Please check the source (link, API, file) now.", topic="data_failure")


def _schedule_retry(kind: str, minutes: int) -> None:
    from ..jobs import scheduler as sched

    if not sched.scheduler.running:
        return
    from apscheduler.triggers.date import DateTrigger

    sched.scheduler.add_job(run, DateTrigger(run_date=datetime.now() + timedelta(minutes=minutes)),
                            kwargs={"kind": kind, "trigger": "automatic retry"}, id=f"retry_{kind}",
                            replace_existing=True, misfire_grace_time=600)
    log.info("import_retry_scheduled", kind=kind, minutes=minutes)


def _cancel_retry(kind: str) -> None:
    from ..jobs import scheduler as sched

    try:
        if sched.scheduler.running and sched.scheduler.get_job(f"retry_{kind}"):
            sched.scheduler.remove_job(f"retry_{kind}")
    except Exception:  # noqa: BLE001
        pass


def _reset_for_tests() -> None:
    _state["orders"] = _fresh()
    _state["customers"] = _fresh()
