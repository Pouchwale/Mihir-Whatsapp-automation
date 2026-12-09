"""Order status wording (services/status_names.py).

  GET /admin/api/status-names   the wording saved per status, and every status in the order table now
  PUT /admin/api/status-names   save the wording {names: {key: {en, hi, gu}}}
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import User
from ..services import activity, status_names
from .admin import require_admin

router = APIRouter(prefix="/admin/api/status-names", dependencies=[Depends(require_admin)])


class NamesIn(BaseModel):
    names: dict[str, dict[str, str]] = {}
    # {"time": "datetime|date|off|custom", "repeats": "newest|all", "format": {"en": "{status} ...", "hi": ..., "gu": ...}}
    options: dict | None = None


@router.get("")
async def overview(db: AsyncSession = Depends(get_db)):
    return {"names": status_names.names(), "options": status_names.options(), "seen": await status_names.seen(db)}


@router.put("")
async def save(body: NamesIn, user: User | None = Depends(require_admin)):
    saved = await status_names.save(body.names, body.options)
    await activity.record("bot", "status_names_saved", target=str(len(saved)),
                          detail={"by": user.name if user else "admin", "keys": sorted(saved)[:100]})
    return {"ok": True, "names": saved, "options": status_names.options()}
