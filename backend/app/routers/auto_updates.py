"""Order auto-updates (services/auto_updates.py): settings, the log, and held updates.

  GET  /admin/api/auto-updates            settings, what can be watched, the latest updates
  GET  /admin/api/auto-updates/log        the log, filtered and paged (?q=&status=a,b&change=&from=&to=&offset=)
  PUT  /admin/api/auto-updates            save settings
  POST /admin/api/auto-updates/send       send waiting updates now (held, or queued for the daily send) {ids}
  POST /admin/api/auto-updates/discard    discard waiting updates {ids}
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import OrderUpdate, User
from ..services import activity, auto_updates, order_digest
from .admin import require_admin

router = APIRouter(prefix="/admin/api/auto-updates", dependencies=[Depends(require_admin)])


class SettingsIn(BaseModel):
    enabled: bool = False
    watch: list[str] = []
    new_lines: bool = False
    template: str = ""
    language: str = ""
    params: dict[str, str] = {}
    audience: str = "test"
    max_batch: int = 50
    mode: str = "auto"
    daily_time: str = "18:00"
    customers: list[str] = []
    blocked: list[str] = []  # "never send": wins over every audience
    hours_on: bool = True
    hours_from: str = "09:00"
    hours_to: str = "19:00"
    # the night digest; left out (None) keeps what is saved
    digest_on: bool | None = None
    digest_customers: list[str] | None = None
    digest_template: str | None = None
    digest_language: str | None = None
    digest_params: dict[str, str] | None = None
    digest_line: str | None = None
    digest_time: str | None = None
    digest_list_title: str | None = None


class IdsIn(BaseModel):
    ids: list[int]


def _who(user: User | None) -> str:
    return user.name if user else "admin"


@router.get("")
async def overview(status: str = "", db: AsyncSession = Depends(get_db)):
    held = await db.scalar(select(func.count(OrderUpdate.id)).where(OrderUpdate.status == "held"))
    queued = await db.scalar(select(func.count(OrderUpdate.id)).where(OrderUpdate.status == "queued"))
    waiting = await auto_updates.recent(db, limit=2000, statuses=auto_updates.WAITING)
    return {"config": auto_updates.config(), "watchable": auto_updates.watchable(), "held": held or 0,
            "queued": queued or 0, "waiting": waiting, "items": await auto_updates.recent(db, status=status)}


@router.get("/log")
async def log(q: str = "", status: str = "", change: str = "", date_from: str = Query("", alias="from"),
              date_to: str = Query("", alias="to"), limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
              db: AsyncSession = Depends(get_db)):
    statuses = tuple(s for s in status.split(",") if s)
    return await auto_updates.search(db, q=q[:100], statuses=statuses, change=change[:40], date_from=date_from,
                                     date_to=date_to, limit=limit, offset=offset)


@router.put("")
async def save(body: SettingsIn, user: User | None = Depends(require_admin)):
    cfg, errors = await auto_updates.save(body.model_dump(exclude_none=True), _who(user))
    return {"ok": not errors, "errors": errors, "config": cfg}


@router.post("/send")
async def send_held(body: IdsIn, db: AsyncSession = Depends(get_db), user: User | None = Depends(require_admin)):
    rows = (await db.execute(select(OrderUpdate.id, OrderUpdate.status).where(
        OrderUpdate.id.in_(body.ids), OrderUpdate.status.in_(auto_updates.WAITING)))).all()
    ids = [r.id for r in rows]
    if not ids:
        raise HTTPException(400, "None of these updates is waiting to be sent.")
    if not auto_updates.config()["template"]:
        raise HTTPException(400, "Choose the WhatsApp template first.")
    await db.commit()
    held = [r.id for r in rows if r.status == "held"]
    queued = [r.id for r in rows if r.status == "queued"]
    bid = None
    if held:
        bid = await auto_updates.send(held, by=_who(user))
    if queued:  # through the daily merge: one message per line, with its latest details
        bid = await auto_updates.send_daily(by=_who(user), only=queued) or bid
    await activity.record("bot", "order_updates_released", target=str(len(ids)), detail={"ids": ids[:200], "broadcast": bid})
    later = "" if auto_updates.in_hours() else auto_updates.opens_text()  # outside the sending hours: scheduled
    return {"ok": True, "count": len(ids), "broadcast_id": bid, "scheduled_for": later}


@router.post("/resend")
async def resend(body: IdsIn, user: User | None = Depends(require_admin)):
    """Replaced or discarded updates, sent after all - only within the sending hours."""
    if not auto_updates.config()["template"]:
        raise HTTPException(400, "Choose the WhatsApp template first.")
    if not auto_updates.in_hours():
        raise HTTPException(400, f"It is outside the sending hours. Send these again after {auto_updates.opens_text()} (India time).")
    n, bid = await auto_updates.resend(body.ids, by=_who(user))
    if not n:
        raise HTTPException(400, "None of these updates is replaced or discarded.")
    await activity.record("bot", "order_updates_resent", target=str(n), detail={"ids": body.ids[:200], "broadcast": bid})
    return {"ok": True, "count": n, "broadcast_id": bid}


@router.post("/discard")
async def discard(body: IdsIn, user: User | None = Depends(require_admin)):
    n = await auto_updates.discard(body.ids, by=_who(user))
    await activity.record("bot", "order_updates_discarded", target=str(n), detail={"ids": body.ids[:200]})
    return {"ok": True, "count": n}


# ---------------- the night digest ----------------
@router.get("/digest")
async def digest():
    """What each digest customer would get now, and the last digests sent."""
    return {"on": order_digest.on(), "waiting": await order_digest.preview(), "recent": await order_digest.recent()}


class DigestSendIn(BaseModel):
    phone: str = ""
    retry: bool = False  # also lines whose digest WhatsApp refused in the last 2 days


@router.post("/digest/send")
async def digest_send(body: DigestSendIn, user: User | None = Depends(require_admin)):
    if not auto_updates.in_hours():
        raise HTTPException(400, f"It is outside the sending hours. Send it after {auto_updates.opens_text()} (India time).")
    bid = await order_digest.send(by=_who(user), phone=body.phone.strip() or None, retry=body.retry)
    await activity.record("settings", "order_digest_sent_now", target=body.phone or "all", detail={"broadcast": bid})
    return {"ok": True, "broadcast_id": bid}
