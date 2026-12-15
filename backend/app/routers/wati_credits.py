"""WATI credits page (services/wati_credits.py). Owners and admins only.

  GET  /admin/api/wati-credits?days=30 | from=YYYY-MM-DD&to=YYYY-MM-DD   balance, history and proof
  GET  /admin/api/wati-credits/balance    just the balance, for the box on the Overview page
  POST /admin/api/wati-credits/refresh    read the balance from WATI now
  PUT  /admin/api/wati-credits/settings   the rates per template type and the low-balance warning
  GET  /admin/api/wati-credits/export.csv every paid message in the period
"""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import User, WatiCredit
from ..services import activity, wati_credits
from .admin import require_admin

router = APIRouter(prefix="/admin/api/wati-credits", dependencies=[Depends(require_admin)])
IST = timedelta(hours=5, minutes=30)


def _period(days: int, date_from: str, date_to: str) -> tuple[datetime, datetime]:
    """[start, end) in UTC for India-time days: the last `days` days, or from..to inclusive."""
    try:
        if date_from or date_to:
            a = date.fromisoformat(date_from) if date_from else date.fromisoformat(date_to) - timedelta(days=29)
            b = date.fromisoformat(date_to) if date_to else (datetime.utcnow() + IST).date()
        else:
            b = (datetime.utcnow() + IST).date()
            a = b - timedelta(days=max(1, min(days, 400)) - 1)
    except ValueError as e:
        raise HTTPException(400, "Dates must look like 2026-12-15.") from e
    if a > b:
        a, b = b, a
    if (b - a).days > 400:
        raise HTTPException(400, "Pick at most 400 days.")
    return datetime.combine(a, datetime.min.time()) - IST, datetime.combine(b + timedelta(days=1), datetime.min.time()) - IST


@router.get("")
async def overview(days: int = 30, date_from: str = Query("", alias="from"), date_to: str = Query("", alias="to"),
                   db: AsyncSession = Depends(get_db)):
    start, end = _period(days, date_from, date_to)
    return {**await wati_credits.report(db, start, end), "from": (start + IST).date().isoformat(),
            "to": (end + IST - timedelta(days=1)).date().isoformat()}


@router.get("/balance")
async def balance(db: AsyncSession = Depends(get_db)):
    row = (await db.execute(select(WatiCredit).order_by(WatiCredit.at.desc()).limit(1))).scalar_one_or_none()
    got = wati_credits.last()
    return {"credit": None if row is None else row.credit, "currency": "" if row is None else (row.currency or ""),
            "at": None if row is None else row.at.isoformat(), "error": "" if got.get("ok", True) else got.get("error", ""),
            "low_alert": wati_credits.config()["low_alert"]}


@router.post("/refresh")
async def refresh():
    return await wati_credits.check()


class SettingsIn(BaseModel):
    rates: dict[str, float | None] = {}
    low_alert: float | None = None


@router.put("/settings")
async def save_settings(body: SettingsIn, user: User | None = Depends(require_admin)):
    saved = await wati_credits.save(body.model_dump())
    await activity.record("bot", "wati_credit_settings_saved", target="rates",
                          detail={"by": user.name if user else "admin", **saved})
    return saved


@router.get("/export.csv")
async def export(days: int = 30, date_from: str = Query("", alias="from"), date_to: str = Query("", alias="to"),
                 db: AsyncSession = Depends(get_db)):
    start, end = _period(days, date_from, date_to)
    rep = await wati_credits.report(db, start, end)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Sent at (India time)", "Number", "Customer", "Template", "Type", "From", "Estimated cost"])
    for i in rep["items"]:
        at = datetime.fromisoformat(i["at"]) + IST
        # a leading = + - @ would be run as a formula by Excel
        safe = [("'" + v if isinstance(v, str) and v[:1] in "=+-@" else v)
                for v in (i["phone"], i["name"], i["template"], i["category"] or "unknown", i["source"])]
        w.writerow([at.strftime("%Y-%m-%d %H:%M"), *safe, "" if i["cost"] is None else i["cost"]])
    name = f"wati-paid-messages-{(start + IST).date()}-to-{(end + IST - timedelta(days=1)).date()}.csv"
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{name}"'})
