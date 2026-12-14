"""Data connections (X-Admin-Key): where the PPC order table and the SAP customer Excel come from.

Everything here is stored in the database and applied immediately - no .env edit, no restart.
Passwords are encrypted at rest and never sent back to the browser.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from ..security import require_stepup
from pydantic import BaseModel

from ..config import DEFAULT_COLUMN_MAP, get_settings
from ..jobs import customer_sync, order_refresh, scheduler
from ..services import backup
from ..services import settings_store as store
from ..models import User
from .admin import require_admin

router = APIRouter(prefix="/admin/api/connections", dependencies=[Depends(require_admin)])


class ValuesIn(BaseModel):
    values: dict = {}


class ResetIn(BaseModel):
    keys: list[str] = []


@router.get("")
async def get_connections():
    s = get_settings()
    return {
        "fields": await store.public_view(),
        "column_fields": list(DEFAULT_COLUMN_MAP),
        "required_columns": ["so_no", "customer_name", "real_status"],
        "customers_source_effective": s.customers_source_effective,
        "backup": _backup_view(),
        "last_orders_preview": order_refresh.last_preview.to_dict() if order_refresh.last_preview else None,
        "jobs": scheduler.jobs_info(),
        "env_note": "Values shown here come from the dashboard if saved, otherwise from the .env file.",
    }


def _backup_view() -> dict:
    """Where the copies of each import go, whether that folder can actually be written to, and what
    is in it. Checked here rather than only at import time, so a wrong path is visible at once."""
    state = backup.check()
    where = backup.folder()
    return {"dir": str(where) if where else "", "on": where is not None, "writable": state.ok,
            "error": state.error, "keep": get_settings().backup_keep, "files": backup.recent(20)}


def _owner_only(user: User | None, values: dict) -> None:
    """Admins may tune columns, filters and timings, but not where data comes from or goes to, files
    on the server, backups, email or sign-in security (see settings_store.OWNER_ONLY). That holds for
    the Test buttons too: a test is a fetch with these values, keys included."""
    if user is None or user.role == "owner":
        return
    keys = store.owner_changes(values)
    if keys:
        raise HTTPException(403, "Only the owner can change these settings: " + ", ".join(sorted(keys)))


@router.put("")
async def save_connections(body: ValuesIn, user: User | None = Depends(require_admin)):
    from ..services import activity, alerts

    _owner_only(user, body.values)

    before = store.current_values()
    errors = await store.save(body.values)
    if errors:
        return {"ok": False, "errors": errors}
    after = store.current_values()
    changed = {}
    for key in body.values:
        if key in store.FIELDS and before.get(key) != after.get(key):
            secret = store.FIELDS[key].secret
            changed[key] = ({"changed": True, "now_set": bool(after.get(key))} if secret
                            else {"before": before.get(key), "after": after.get(key)})
    if changed:
        await activity.record("settings", "settings_changed", target=", ".join(sorted(changed))[:255], detail=changed)
        secrets_changed = [k for k in changed if store.FIELDS[k].secret]
        if secrets_changed:
            await alerts.notify("A saved password / key was changed", f"By {activity.current.get().name}: "
                                f"{', '.join(secrets_changed)}", level="warning", topic="security")
    scheduler.reschedule()
    return {"ok": True, "errors": {}, "fields": await store.public_view(), "jobs": scheduler.jobs_info()}


@router.post("/reset", dependencies=[Depends(require_stepup("reset_settings"))])
async def reset_connections(body: ResetIn, user: User | None = Depends(require_admin)):
    if user is not None and user.role != "owner" and (not body.keys or set(body.keys) & store.OWNER_ONLY):
        raise HTTPException(403, "Only the owner can reset data sources, backups, email or sign-in settings.")
    await store.reset(body.keys or None)
    scheduler.reschedule()
    return {"ok": True, "fields": await store.public_view()}


@router.post("/orders/test")
async def test_orders(body: ValuesIn, user: User | None = Depends(require_admin)):
    """Try the order connection with the values currently in the form (nothing is saved)."""
    _owner_only(user, body.values)
    try:
        draft = store.draft_settings(body.values)
    except ValueError as e:
        return {"ok": False, "error": str(e), "headers": [], "sample": [], "total_raw": 0, "mapped": 0}
    out = (await order_refresh.test_fetch(draft)).to_dict()
    out["backup"] = _draft_backup(draft)
    return out


@router.post("/customers/test")
async def test_customers(body: ValuesIn, user: User | None = Depends(require_admin)):
    """Try the customer Excel connection with the values currently in the form (nothing is saved)."""
    _owner_only(user, body.values)
    try:
        draft = store.draft_settings(body.values)
    except ValueError as e:
        return {"ok": False, "error": str(e), "headers": [], "sample": [], "accepted": 0, "rejected": 0, "rejected_rows": []}
    out = await customer_sync.test_connection(draft)
    out["backup"] = _draft_backup(draft)
    return out


def _draft_backup(draft) -> dict:
    """The Test buttons check the folder typed into the form, saved or not - finding out that the
    path is wrong at 6:10 tomorrow morning is too late."""
    state = backup.check(draft)
    where = backup.folder(draft)
    return {"dir": str(where) if where else "", "on": where is not None, "writable": state.ok, "error": state.error}
