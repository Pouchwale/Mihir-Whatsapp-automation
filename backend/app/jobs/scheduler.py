from __future__ import annotations

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from ..config import get_settings
from ..services import auto_updates, db_backup, order_digest, recovery, shop_messages, templates, wati_credits, wati_status


IST_TZ = __import__("datetime").timezone(__import__("datetime").timedelta(hours=5, minutes=30), "IST")


def _customer_trigger(cron: str) -> CronTrigger:
    """The customer import time on the dashboard is India time. Without a timezone the trigger would
    run in the server's own zone: UTC on Render, i.e. 06:10 became 11:40 India time."""
    return CronTrigger.from_crontab(cron, timezone=IST_TZ)


def _backup_trigger(hhmm: str) -> CronTrigger:
    """The backup time is India time; the trigger runs in UTC, which needs no timezone database."""
    from datetime import timezone

    try:
        h, m = (int(x) for x in (hhmm or "02:00").split(":"))
    except ValueError:
        h, m = 2, 0
    total = (h * 60 + m - 330) % (24 * 60)
    return CronTrigger(hour=total // 60, minute=total % 60, timezone=timezone.utc)
from . import customer_sync, order_refresh, retention, session_cleanup, workflow_timer

log = structlog.get_logger(__name__)
scheduler = AsyncIOScheduler()


def start() -> None:
    s = get_settings()
    # Imports go through services/recovery.py: a failure is emailed at once and retried automatically.
    scheduler.add_job(recovery.run_customers, _customer_trigger(s.customer_sync_cron), id="customer_sync", replace_existing=True, misfire_grace_time=3600)
    scheduler.add_job(recovery.run_orders, IntervalTrigger(minutes=s.order_refresh_minutes), id="order_refresh", replace_existing=True, misfire_grace_time=120)
    scheduler.add_job(session_cleanup.run, IntervalTrigger(minutes=5), id="session_cleanup", replace_existing=True)
    scheduler.add_job(order_refresh.check_stale, IntervalTrigger(minutes=5), id="stale_check", replace_existing=True)
    scheduler.add_job(templates.load_from_db, IntervalTrigger(seconds=60), id="templates_reload", replace_existing=True)
    # Wait steps in live workflows: WATI caps a pause at 10 minutes, so a few seconds late is fine.
    scheduler.add_job(workflow_timer.run, IntervalTrigger(seconds=5), id="workflow_timer", replace_existing=True,
                      max_instances=1, coalesce=True)
    # Order updates of the Pouchwale Mini shop.
    scheduler.add_job(shop_messages.run, IntervalTrigger(seconds=5), id="shop_messages", replace_existing=True,
                      max_instances=1, coalesce=True)
    # Live WATI status: the check is skipped whenever real traffic proved the link recently.
    scheduler.add_job(wati_status.probe, IntervalTrigger(seconds=max(15, s.wati_probe_seconds)), id="wati_probe",
                      replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(db_backup.run, _backup_trigger(s.db_backup_time), id="db_backup", replace_existing=True,
                      misfire_grace_time=6 * 3600, coalesce=True)
    # Order auto-updates set to "once a day": India time, like the backup.
    scheduler.add_job(auto_updates.run_daily_job, _backup_trigger(auto_updates.config()["daily_time"]),
                      id="auto_updates_daily", replace_existing=True, misfire_grace_time=6 * 3600, coalesce=True)
    # Order auto-updates kept outside the sending hours go out when the hours start (India time).
    scheduler.add_job(auto_updates.run_hours_job, _backup_trigger(auto_updates.config()["hours_from"]),
                      id="auto_updates_hours", replace_existing=True, misfire_grace_time=6 * 3600, coalesce=True)
    # The night digest: what changed outside the sending hours, one message per customer (India time).
    scheduler.add_job(order_digest.run_job, _backup_trigger(auto_updates.config()["digest_time"]),
                      id="order_digest", replace_existing=True, misfire_grace_time=6 * 3600, coalesce=True)
    # Old chat logs, finished queue items and expired sign-ins: 03:00 India time, after the backup.
    scheduler.add_job(retention.run, _backup_trigger("03:00"), id="retention", replace_existing=True,
                      misfire_grace_time=6 * 3600, coalesce=True)
    # The WATI balance, for the WATI credits page and the low-balance warning.
    scheduler.add_job(wati_credits.scheduled, IntervalTrigger(minutes=15), id="wati_credits", replace_existing=True,
                      max_instances=1, coalesce=True)
    scheduler.start()
    log.info("scheduler_started", customer_sync_cron=s.customer_sync_cron, order_refresh_minutes=s.order_refresh_minutes)


def reschedule() -> None:
    """Re-read the schedule from the current settings (called after the dashboard saves them)."""
    if not scheduler.running:
        return
    s = get_settings()
    try:
        scheduler.reschedule_job("customer_sync", trigger=_customer_trigger(s.customer_sync_cron))
        scheduler.reschedule_job("order_refresh", trigger=IntervalTrigger(minutes=s.order_refresh_minutes))
        scheduler.reschedule_job("wati_probe", trigger=IntervalTrigger(seconds=max(15, s.wati_probe_seconds)))
        scheduler.reschedule_job("db_backup", trigger=_backup_trigger(s.db_backup_time))
        log.info("scheduler_rescheduled", customer_sync_cron=s.customer_sync_cron, order_refresh_minutes=s.order_refresh_minutes)
    except Exception as e:  # noqa: BLE001 - a bad cron must not take the scheduler down
        log.error("reschedule_failed", error=str(e))


def reschedule_daily_updates() -> None:
    """The daily order-update time changed on the dashboard."""
    if scheduler.running:
        scheduler.reschedule_job("auto_updates_daily", trigger=_backup_trigger(auto_updates.config()["daily_time"]))


def reschedule_sending_hours() -> None:
    """The start of the order-update sending hours changed on the dashboard."""
    if scheduler.running:
        scheduler.reschedule_job("auto_updates_hours", trigger=_backup_trigger(auto_updates.config()["hours_from"]))


def reschedule_digest() -> None:
    """The night digest's time changed on the dashboard."""
    if scheduler.running:
        scheduler.reschedule_job("order_digest", trigger=_backup_trigger(auto_updates.config()["digest_time"]))


def shutdown() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


def jobs_info() -> list[dict]:
    out = []
    for j in scheduler.get_jobs():
        out.append({"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None, "trigger": str(j.trigger)})
    return out


# ---------------- catching up after a sleep or restart ----------------
def last_due(trigger: CronTrigger, now=None):
    """When a daily trigger last fired (or should have), as naive UTC like every stored time."""
    from datetime import datetime, timedelta, timezone

    now = now or datetime.now(timezone.utc)
    t = trigger.get_next_fire_time(None, now - timedelta(days=2))
    due = None
    while t is not None and t <= now:
        due = t
        t = trigger.get_next_fire_time(t, t + timedelta(seconds=1))
    return due.astimezone(timezone.utc).replace(tzinfo=None) if due else None


async def _last_ok(kind: str):
    from sqlalchemy import func, select

    from ..db import session_scope
    from ..models import SyncRun

    async with session_scope() as db:
        return await db.scalar(select(func.max(SyncRun.started_at)).where(SyncRun.kind == kind, SyncRun.ok.is_(True)))


async def catch_up() -> None:
    """At startup. The jobs here live in memory: a run that fell due while the server was asleep (Render's
    free plan sleeps after 15 quiet minutes) or restarting never happens, and nothing says so. So:
    orders are refreshed when the last good refresh is older than the refresh interval, and the
    customer import and the backup run when their last good run is older than their last due time.
    The nightly clean-up is cheap and harmless to repeat, so it simply runs. Never raises."""
    from datetime import timedelta

    from ..models import utcnow
    from ..services import gdrive
    from . import retention

    s = get_settings()
    now = utcnow()
    steps = []
    last = await _last_ok("orders")
    if last is None or last < now - timedelta(minutes=s.order_refresh_minutes):
        steps.append(("orders", lambda: recovery.run_orders("startup")))
    try:
        due = last_due(_customer_trigger(s.customer_sync_cron))
    except Exception:  # noqa: BLE001 - a bad cron is reported by the scheduler itself
        due = None
    last = await _last_ok("customers")
    if due is not None and (last is None or last < due):
        steps.append(("customers", lambda: recovery.run_customers("startup")))
    if not gdrive.configured(s):
        due, last = last_due(_backup_trigger(s.db_backup_time)), await _last_ok("backup")
        if due is not None and (last is None or last < due):
            steps.append(("backup", lambda: db_backup.run("schedule")))
    steps.append(("clean-up", retention.run))
    for name, step in steps:
        try:
            log.info("startup_catch_up", job=name)
            await step()
        except Exception:  # noqa: BLE001
            log.exception("startup_catch_up_failed", job=name)
