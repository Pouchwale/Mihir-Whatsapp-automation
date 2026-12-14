from __future__ import annotations

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from ..config import get_settings
from ..services import auto_updates, db_backup, recovery, templates, wati_status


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
    scheduler.add_job(recovery.run_customers, CronTrigger.from_crontab(s.customer_sync_cron), id="customer_sync", replace_existing=True, misfire_grace_time=3600)
    scheduler.add_job(recovery.run_orders, IntervalTrigger(minutes=s.order_refresh_minutes), id="order_refresh", replace_existing=True, misfire_grace_time=120)
    scheduler.add_job(session_cleanup.run, IntervalTrigger(minutes=5), id="session_cleanup", replace_existing=True)
    scheduler.add_job(order_refresh.check_stale, IntervalTrigger(minutes=5), id="stale_check", replace_existing=True)
    scheduler.add_job(templates.load_from_db, IntervalTrigger(seconds=60), id="templates_reload", replace_existing=True)
    # Wait steps in live workflows: WATI caps a pause at 10 minutes, so a few seconds late is fine.
    scheduler.add_job(workflow_timer.run, IntervalTrigger(seconds=5), id="workflow_timer", replace_existing=True,
                      max_instances=1, coalesce=True)
    # Live WATI status: the check is skipped whenever real traffic proved the link recently.
    scheduler.add_job(wati_status.probe, IntervalTrigger(seconds=max(15, s.wati_probe_seconds)), id="wati_probe",
                      replace_existing=True, max_instances=1, coalesce=True)
    scheduler.add_job(db_backup.run, _backup_trigger(s.db_backup_time), id="db_backup", replace_existing=True,
                      misfire_grace_time=6 * 3600, coalesce=True)
    # Order auto-updates set to "once a day": India time, like the backup.
    scheduler.add_job(auto_updates.run_daily_job, _backup_trigger(auto_updates.config()["daily_time"]),
                      id="auto_updates_daily", replace_existing=True, misfire_grace_time=6 * 3600, coalesce=True)
    # Old chat logs, finished queue items and expired sign-ins: 03:00 India time, after the backup.
    scheduler.add_job(retention.run, _backup_trigger("03:00"), id="retention", replace_existing=True,
                      misfire_grace_time=6 * 3600, coalesce=True)
    scheduler.start()
    log.info("scheduler_started", customer_sync_cron=s.customer_sync_cron, order_refresh_minutes=s.order_refresh_minutes)


def reschedule() -> None:
    """Re-read the schedule from the current settings (called after the dashboard saves them)."""
    if not scheduler.running:
        return
    s = get_settings()
    try:
        scheduler.reschedule_job("customer_sync", trigger=CronTrigger.from_crontab(s.customer_sync_cron))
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


def shutdown() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)


def jobs_info() -> list[dict]:
    out = []
    for j in scheduler.get_jobs():
        out.append({"id": j.id, "next_run": j.next_run_time.isoformat() if j.next_run_time else None, "trigger": str(j.trigger)})
    return out
