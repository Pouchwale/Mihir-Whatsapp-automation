"""Owner / admin controls that keep the service safe and accountable.

  /admin/api/system/bot            the Live / Offline switch (password + code to change)
  /admin/api/system/wati           live WhatsApp connection status and its history
  /admin/api/system/alerts/*       who receives which alert emails; email set-up test; what was sent
  /admin/api/system/activity*      the activity log: search, verify, export JSON / CSV
  /admin/api/system/recovery       automatic import retries in progress
  /admin/api/system/backups*       Google Drive backups: status, run now, test, restore
  /admin/api/system/version        the release running, and what changed
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import ALERT_TOPICS, ActivityLog, AlertRecipient, EmailLog, User
from ..security import require_admin, require_owner, stepup_required
from ..services import activity, alerts, auth, bot_mode, db_backup, gdrive, mailer, recovery, wati_status
from ..version import CHANGES, build

router = APIRouter(prefix="/admin/api/system", dependencies=[Depends(require_admin)])


# ---------------- bot Live / Offline ----------------
@router.get("/bot")
async def bot_state():
    return bot_mode.state()


class BotIn(BaseModel):
    mode: str
    reason: str = ""
    # "bot" = the order-status bot, "workflows" = the Workflow bot, "all" = both (the old master switch)
    target: str = "all"


@router.post("/bot")
async def set_bot(body: BotIn, request: Request, user: User | None = Depends(require_admin),
                  x_stepup_token: str | None = Header(default=None)):
    if body.mode not in bot_mode.MODES:
        raise HTTPException(400, "Mode is live or offline.")
    if body.target not in bot_mode.TARGETS:
        raise HTTPException(400, "Switch the bot, the workflows or all.")
    # both at once keeps the old action names (bot_live / bot_offline)
    action = {"all": "bot", "bot": "orderbot", "workflows": "workflows"}[body.target] + f"_{body.mode}"
    if user is not None and not auth.use_stepup(x_stepup_token or "", user.id, action):
        raise stepup_required(action)
    before = {k: bot_mode.state()[k] for k in ("bot", "workflows")}
    who = activity.current.get().name
    st = await bot_mode.set_mode(body.mode, who, body.reason, body.target)
    await activity.record("bot", action, target=body.target, detail={"from": before, "to": body.mode,
                                                                    "reason": body.reason})
    tests = ", ".join(st["test_numbers"]) or "none set"
    name = {"all": "Bot", "bot": "Order-status bot", "workflows": "Workflow bot"}[body.target]
    now = (f"Order-status bot: {st['bot'].upper()}. Workflow bot: {st['workflows'].upper()}.")
    if st["mode"] == "offline":
        effect = f"Customers get NO replies until one is switched back. Test numbers still work: {tests}."
    elif st["bot"] == "offline":
        effect = "Only workflows answer customers; the order-status bot never does."
    elif st["workflows"] == "offline":
        effect = "Only the order-status bot answers customers; workflows reach test numbers only."
    else:
        effect = "Customers get replies from workflows, with the order-status bot as the backup."
    await alerts.notify(f"{name} switched {body.mode.upper()} by {who}",
                        f"{now} {effect}" + (f"\nReason: {body.reason}" if body.reason else ""),
                        level="warning", topic="bot_mode")
    return st


# ---------------- WATI live status ----------------
@router.get("/wati")
async def wati_live():
    return wati_status.snapshot()


@router.get("/wati/history")
async def wati_history(limit: int = Query(50, le=500)):
    await activity.flush(5)
    return await wati_status.history(limit)


@router.post("/wati/check")
async def wati_check_now():
    return await wati_status.probe(force=True)


# ---------------- alert emails ----------------
@router.get("/alerts/topics")
async def alert_topics():
    return [{"key": k, "label": mailer.TOPIC_LABELS[k]} for k in ALERT_TOPICS]


def _recipient(r: AlertRecipient) -> dict:
    return {"id": r.id, "email": r.email, "name": r.name, "topics": json.loads(r.topics or "[]"), "active": r.active}


@router.get("/alerts/recipients")
async def list_recipients(db: AsyncSession = Depends(get_db)):
    rows = (await db.execute(select(AlertRecipient).order_by(AlertRecipient.email))).scalars().all()
    return [_recipient(r) for r in rows]


class RecipientIn(BaseModel):
    email: str
    name: str = ""
    topics: list[str] = []
    active: bool = True


def _clean_recipient(body: RecipientIn) -> dict:
    import re

    email = body.email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(400, "That email address does not look right.")
    bad = [t for t in body.topics if t not in ALERT_TOPICS]
    if bad:
        raise HTTPException(400, f"Unknown alert type(s): {', '.join(bad)}")
    return {"email": email, "name": body.name.strip()[:120] or None, "topics": json.dumps(sorted(set(body.topics))),
            "active": body.active}


@router.post("/alerts/recipients")
async def add_recipient(body: RecipientIn, db: AsyncSession = Depends(get_db)):
    values = _clean_recipient(body)
    if await db.scalar(select(AlertRecipient).where(AlertRecipient.email == values["email"])):
        raise HTTPException(409, "That address is already on the list.")
    row = AlertRecipient(**values)
    db.add(row)
    await db.flush()
    await activity.record("settings", "alert_recipient_added", target=row.email, detail=_recipient(row))
    await alerts.notify(f"Alert email added: {row.email}", f"By {activity.current.get().name}. Topics: "
                        f"{', '.join(json.loads(row.topics))}", level="info", topic="security")
    return _recipient(row)


@router.put("/alerts/recipients/{rid}")
async def edit_recipient(rid: int, body: RecipientIn, db: AsyncSession = Depends(get_db)):
    row = await db.get(AlertRecipient, rid)
    if row is None:
        raise HTTPException(404, "Not on the list any more.")
    before = _recipient(row)
    for k, v in _clean_recipient(body).items():
        setattr(row, k, v)
    await activity.record("settings", "alert_recipient_changed", target=row.email,
                          detail={"before": before, "after": _recipient(row)})
    return _recipient(row)


@router.delete("/alerts/recipients/{rid}")
async def remove_recipient(rid: int, db: AsyncSession = Depends(get_db)):
    row = await db.get(AlertRecipient, rid)
    if row is None:
        return {"ok": False}
    info = _recipient(row)
    await db.delete(row)
    await activity.record("settings", "alert_recipient_removed", target=info["email"], detail=info)
    await alerts.notify(f"Alert email removed: {info['email']}", f"By {activity.current.get().name}.",
                        level="warning", topic="security")
    return {"ok": True}


class TestMailIn(BaseModel):
    email: str


@router.post("/alerts/test")
async def test_email(body: TestMailIn):
    problem = await mailer.send(body.email.strip(), "Test email from the PouchWale order bot",
                                "If you can read this, alert emails reach this address.\n\nSent from Settings -> "
                                "Alert emails.", topic="test")
    return {"ok": not problem, "detail": problem or f"Sent to {body.email.strip()}."}


@router.get("/alerts/sent")
async def sent_emails(limit: int = Query(100, le=1000), db: AsyncSession = Depends(get_db)):
    await activity.flush(5)
    rows = (await db.execute(select(EmailLog).order_by(desc(EmailLog.id)).limit(limit))).scalars().all()
    return [{"id": r.id, "at": r.at.isoformat(), "to": r.recipients, "topic": r.topic, "subject": r.subject,
             "ok": r.ok, "error": r.error} for r in rows]


@router.get("/alerts/recent")
async def recent_alerts():
    return list(reversed(alerts.recent))[:100]


# ---------------- activity log ----------------
def _activity_query(q: str | None, category: str | None, actor: str | None, ok: bool | None,
                    date_from: str | None, date_to: str | None):
    stmt = select(ActivityLog)
    if category:
        stmt = stmt.where(ActivityLog.category == category)
    if actor:
        stmt = stmt.where(ActivityLog.actor.ilike(f"%{actor}%"))
    if ok is not None:
        stmt = stmt.where(ActivityLog.ok.is_(ok))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(ActivityLog.action.ilike(like), ActivityLog.target.ilike(like),
                              ActivityLog.detail.ilike(like), ActivityLog.ip.ilike(like)))
    # dates are India dates (what the person picking them means); stored times are UTC
    if date_from:
        stmt = stmt.where(ActivityLog.at >= datetime.fromisoformat(date_from) - timedelta(hours=5, minutes=30))
    if date_to:
        stmt = stmt.where(ActivityLog.at < datetime.fromisoformat(date_to) + timedelta(days=1) - timedelta(hours=5, minutes=30))
    return stmt


@router.get("/activity")
async def list_activity(q: str | None = None, category: str | None = None, actor: str | None = None,
                        ok: bool | None = None, date_from: str | None = None, date_to: str | None = None,
                        limit: int = Query(100, le=1000), offset: int = 0, db: AsyncSession = Depends(get_db)):
    await activity.flush(5)
    stmt = _activity_query(q, category, actor, ok, date_from, date_to)
    total = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = (await db.execute(stmt.order_by(desc(ActivityLog.id)).limit(limit).offset(offset))).scalars().all()
    cats = (await db.execute(select(ActivityLog.category).distinct())).scalars().all()
    return {"total": total, "items": [activity.to_dict(r) for r in rows], "categories": sorted(cats)}


@router.get("/activity/verify")
async def verify_activity():
    await activity.flush(5)
    return await activity.verify()


async def _export_rows(db, **f) -> list[dict]:
    await activity.flush(5)
    stmt = _activity_query(**f).order_by(ActivityLog.id).limit(200000)
    return [activity.to_dict(r) for r in (await db.execute(stmt)).scalars().all()]


@router.get("/activity/export.json")
async def export_activity_json(q: str | None = None, category: str | None = None, actor: str | None = None,
                               ok: bool | None = None, date_from: str | None = None, date_to: str | None = None,
                               db: AsyncSession = Depends(get_db)):
    rows = await _export_rows(db, q=q, category=category, actor=actor, ok=ok, date_from=date_from, date_to=date_to)
    body = json.dumps({"exported_at": datetime.utcnow().isoformat(), "count": len(rows), "items": rows},
                      ensure_ascii=False, indent=1)
    return Response(body, media_type="application/json",
                    headers={"Content-Disposition": 'attachment; filename="activity-log.json"'})


@router.get("/activity/export.csv")
async def export_activity_csv(q: str | None = None, category: str | None = None, actor: str | None = None,
                              ok: bool | None = None, date_from: str | None = None, date_to: str | None = None,
                              db: AsyncSession = Depends(get_db)):
    rows = await _export_rows(db, q=q, category=category, actor=actor, ok=ok, date_from=date_from, date_to=date_to)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["id", "at_utc", "actor", "role", "ip", "category", "action", "target", "ok", "detail_json"])
    for r in rows:
        w.writerow([r["id"], r["at"], r["actor"], r["role"], r["ip"], r["category"], r["action"], r["target"],
                    r["ok"], json.dumps(r["detail"], ensure_ascii=False)])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="activity-log.csv"'})


# ---------------- automatic recovery ----------------
@router.get("/recovery")
async def recovery_status():
    return {"retry_minutes": recovery.delays(), "imports": recovery.status()}


# ---------------- backups ----------------
@router.get("/backups")
async def backups_status():
    s = get_settings()
    files: list[dict] = []
    error = gdrive.configured(s)
    if not error:
        try:
            files = await db_backup.listing()
        except Exception as e:  # noqa: BLE001
            error = str(e)
    return {"configured": not gdrive.configured(s), "error": error or None, "time": s.db_backup_time,
            "keep_days": s.db_backup_keep_days, "files": files, "runs": await db_backup.last_runs()}


@router.post("/backups/test")
async def backups_test():
    return await gdrive.check()


@router.post("/backups/run")
async def backups_run_now():
    row = await db_backup.run(trigger="manual (dashboard)")
    return {"ok": row.ok, "error": row.error, "notes": json.loads(row.warnings or "[]")}


class RestoreIn(BaseModel):
    file_id: str


async def _restore(data: bytes, label: str) -> dict:
    try:
        safety, _ = await db_backup.dump()  # a copy of what is about to be replaced, first
        if not gdrive.configured():
            await gdrive.upload(f"db-before-restore-{datetime.utcnow():%Y%m%d-%H%M%S}.json.gz", safety, "application/gzip")
        result = await db_backup.restore(data)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    await activity.record("data", "backup_restored", target=label, detail=result)
    await alerts.notify(f"DATABASE RESTORED from {label}", f"By {activity.current.get().name}.\n"
                        f"{json.dumps(result['restored'])}", level="warning", topic="backup")
    await alerts.notify(f"Database restored by {activity.current.get().name}", f"From {label}.", level="warning",
                        topic="security")
    from ..services import bot_mode as bm, settings_store, templates

    await settings_store.load_from_db()
    await templates.load_from_db()
    await bm.load()
    return result


# Owner only: a backup holds the user accounts, so restoring one (above all a file uploaded from
# anywhere) can change who is owner. An admin must not be able to promote themselves that way.
@router.post("/backups/restore")
async def restore_from_drive(body: RestoreIn, request: Request, user: User | None = Depends(require_owner),
                             x_stepup_token: str | None = Header(default=None)):
    if user is not None and not auth.use_stepup(x_stepup_token or "", user.id, "restore_backup"):
        raise stepup_required("restore_backup")
    try:
        data = await gdrive.download(body.file_id)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, f"Could not download the backup: {e}") from None
    return await _restore(data, f"Google Drive file {body.file_id}")


RESTORE_MAX = 500_000_000


@router.post("/backups/restore-upload")
async def restore_from_upload(file: UploadFile = File(...), user: User | None = Depends(require_owner),
                              x_stepup_token: str | None = Header(default=None)):
    if user is not None and not auth.use_stepup(x_stepup_token or "", user.id, "restore_backup"):
        raise stepup_required("restore_backup")
    body = await file.read(RESTORE_MAX + 1)
    if len(body) > RESTORE_MAX:
        raise HTTPException(413, f"That file is over {RESTORE_MAX // 1_000_000} MB - it is not a backup of this bot.")
    return await _restore(body, f"uploaded file {file.filename}")


# ---------------- version ----------------
@router.get("/version")
async def version():
    return {**build(), "changes": CHANGES}
