"""The shop module's page in the dashboard: is it connected, its templates, and every message. Read-only."""
from __future__ import annotations

from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import utcnow
from ..security import require_admin
from ..services import wa_send
from .models import ShopMessage

router = APIRouter(prefix="/admin/api/shop", dependencies=[Depends(require_admin)])
State = Literal["queued", "sending", "sent", "delivered", "read", "failed", "skipped"]


@router.get("")
async def overview(db: AsyncSession = Depends(get_db)):
    s, m = get_settings(), ShopMessage
    got = await wa_send.catalogue()
    counts = (await db.execute(select(m.state, func.count()).where(m.created_at >= utcnow() - timedelta(days=7)).group_by(m.state))).all()
    return {"connected": bool(s.shop_api_key.strip()), "audience": s.shop_audience, "wati": not s.wati_mocked, "prefix": s.shop_template_prefix,
            "week": {state: n for state, n in counts},
            "templates_error": None if got["ok"] else "WATI's template list cannot be read right now.",
            "templates": [{k: t.get(k) for k in ("name", "language", "status", "category")}
                          for t in sorted(got["templates"], key=lambda t: t["name"]) if t["name"].startswith(s.shop_template_prefix)]}


@router.get("/messages")
async def messages(db: AsyncSession = Depends(get_db), state: State | None = None, phone: str = Query("", max_length=20),
                   page: int = Query(1, ge=1, le=10_000), page_size: int = Query(50, ge=1, le=200)):
    m, digits = ShopMessage, "".join(c for c in phone if c.isdigit())
    conds = ([m.state == state] if state else []) + ([m.phone_e164.contains(digits)] if digits else [])
    total = await db.scalar(select(func.count()).select_from(m).where(*conds))
    rows = (await db.execute(select(m).where(*conds).order_by(desc(m.created_at), m.id)
                             .offset((page - 1) * page_size).limit(page_size))).scalars().all()
    return {"total": total or 0, "items": [
        {"id": r.id, "phone": r.phone_e164, "template": r.template, "state": r.state, "error": r.error, "tries": r.tries,
         "created_at": r.created_at.isoformat() + "Z", "updated_at": r.updated_at.isoformat() + "Z"} for r in rows]}
