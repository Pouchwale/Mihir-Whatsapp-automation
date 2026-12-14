"""Order status wording (services/status_names.py).

  GET /admin/api/status-names   the wording saved per status, and every status in the order table now
  PUT /admin/api/status-names   save the wording {names: {key: {en, hi, gu}}} and the Order display choices
  POST /admin/api/status-names/preview   one real order as the customer would read it, with unsaved choices
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..models import OrderCache, User
from ..services import activity, menus, status_names
from ..services.workflow import lookup
from .admin import require_admin

router = APIRouter(prefix="/admin/api/status-names", dependencies=[Depends(require_admin)])


class NamesIn(BaseModel):
    names: dict[str, dict[str, str]] = {}
    # {"time": "datetime|date|off|custom", "style": "short|detailed", "date": ..., "hidden": [...], ...}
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


class PreviewIn(BaseModel):
    names: dict[str, dict[str, str]] = {}
    options: dict | None = None
    so: str = ""


@router.post("/preview")
async def preview(body: PreviewIn, db: AsyncSession = Depends(get_db)):
    """One order from the table as a customer would read it with these choices, saved or not: the
    reply after a check, a list row (per order and per item) and an {orders_list} line, per language.
    The orders offered are the ones with most lines first, as they show the most."""
    counts = (await db.execute(select(OrderCache.so_no, func.count()).group_by(OrderCache.so_no)
                               .order_by(func.count().desc(), OrderCache.so_no.desc()).limit(40))).all()
    sos = [str(so) for so, _ in counts if so]
    so = body.so.strip() or (sos[0] if sos else "")
    rows = list((await db.execute(select(OrderCache).where(OrderCache.so_no == so))).scalars()) if so else []
    if not rows:
        return {"sos": sos, "so": so, "found": False}
    # the choices on screen, put in place only while nothing is awaited (one process serves everyone)
    saved_names = status_names.names()
    try:
        status_names._names.clear()
        status_names._names.update(status_names._clean(body.names))
        with status_names.with_options(body.options):
            out = {"sos": sos, "so": so, "found": True, "lines": len(rows), "langs": {}}
            for lang in status_names.LANGS:
                orders = lookup._group(rows, "so", lang)
                items = lookup._group(rows, "line", lang)
                for r in orders + items:
                    r["real_status"] = r.pop("_status_text", r.get("real_status", ""))
                out["langs"][lang] = {
                    "reply": lookup._describe(rows, so, lang)["reply"],
                    "order_row": _row(status_names.row_title(orders[0], False),
                                      status_names.row_description(orders[0], False)),
                    "item_rows": [_row(status_names.row_title(r, True), status_names.row_description(r, True))
                                  for r in items[:5]],
                    "order_line": status_names.list_line(orders[0], False),
                    "item_lines": [status_names.list_line(r, True) for r in items[:5]],
                }
    finally:
        status_names._names.clear()
        status_names._names.update(saved_names)
    return out


def _row(title: str, description: str) -> dict:
    """A list row cut exactly as WhatsApp will show it."""
    return {"title": menus._cut(title, menus.ROW_TITLE_MAX), "description": menus._cut(description, menus.ROW_DESC_MAX)}
