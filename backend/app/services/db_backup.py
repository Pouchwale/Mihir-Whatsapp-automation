"""Daily off-site backup of the whole database, every import file, and restore.

  db-YYYYmmdd-HHMM.json.gz   every table, as JSON (works the same on SQLite, MySQL and PostgreSQL)
  import-<kind>-<date>-<hash>.<ext>   each order / customer file exactly as it arrived - uploaded only
                                       when it differs from the last one, not every 5 minutes

Both go to the Google Drive folder in System -> Backups, and anything older than db_backup_keep_days
is removed there. Each run is a row in sync_runs (kind "backup") and its result is emailed to the
"backup" list.

Restore replaces the data tables with a backup's contents, in one transaction. Three tables are never
overwritten: the activity log (a restore must not rewrite who did what), sign-in sessions and one-time
codes. Restoring needs the password and a one-time code, and is itself logged and emailed.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import date, datetime, timedelta

import structlog
from sqlalchemy import Boolean, Date, DateTime, Integer, delete, insert, select, text

from ..config import get_settings
from ..db import Base, get_engine, session_scope
from ..models import SyncRun, utcnow
from ..version import VERSION
from . import activity, alerts, gdrive

log = structlog.get_logger(__name__)

FORMAT = "pouchwale-order-bot-backup"
NOT_RESTORED = {"activity_log", "auth_sessions", "otp_challenges"}
NOT_DUMPED = {"auth_sessions", "otp_challenges"}
_last_import_hash: dict[str, str] = {}


def _cell(v):
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, bytes):
        return None
    return v


async def dump() -> tuple[bytes, dict]:
    """Every table as gzipped JSON. Returns (bytes, {table: rows})."""
    tables: dict[str, dict] = {}
    counts: dict[str, int] = {}
    async with get_engine().connect() as conn:
        for t in Base.metadata.sorted_tables:
            if t.name in NOT_DUMPED:
                continue
            cols = [c.name for c in t.columns]
            rows = (await conn.execute(select(t))).all()
            tables[t.name] = {"columns": cols, "rows": [[_cell(v) for v in r] for r in rows]}
            counts[t.name] = len(rows)
    doc = {"format": FORMAT, "format_version": 1, "app_version": VERSION, "created_at": utcnow().isoformat(),
           "tables": tables}
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return gzip.compress(raw, compresslevel=6), counts


def _parse_value(col, v):
    if v is None:
        return None
    if isinstance(col.type, DateTime) and isinstance(v, str):
        return datetime.fromisoformat(v)
    if isinstance(col.type, Date) and isinstance(v, str):
        return date.fromisoformat(v)
    if isinstance(col.type, Boolean):
        return bool(v)
    return v


def read_backup(data: bytes) -> dict:
    try:
        doc = json.loads(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
    except (OSError, ValueError) as e:
        raise ValueError(f"That is not a backup file made by this app ({e}).") from e
    if not isinstance(doc, dict) or doc.get("format") != FORMAT or not isinstance(doc.get("tables"), dict):
        raise ValueError("That is not a backup file made by this app.")
    return doc


async def restore(data: bytes) -> dict:
    """Replace the data tables with the backup's. All or nothing. Returns {table: rows restored}."""
    doc = read_backup(data)
    known = {t.name: t for t in Base.metadata.sorted_tables}
    wanted = [t for t in Base.metadata.sorted_tables if t.name in doc["tables"] and t.name not in NOT_RESTORED]
    counts: dict[str, int] = {}
    async with get_engine().begin() as conn:
        for t in reversed(wanted):
            await conn.execute(delete(t))
        for t in wanted:
            block = doc["tables"][t.name]
            cols = [c for c in block.get("columns", []) if c in t.c]
            rows = [{c: _parse_value(t.c[c], v) for c, v in zip(block.get("columns", []), r) if c in t.c}
                    for r in block.get("rows", [])]
            for i in range(0, len(rows), 500):
                await conn.execute(insert(t), rows[i:i + 500])
            counts[t.name] = len(rows)
            if get_settings().is_postgres and "id" in cols and isinstance(t.c["id"].type, Integer) and rows:
                await conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{t.name}', 'id'), "
                                        f"(SELECT COALESCE(MAX(id), 1) FROM {t.name}))"))
    unknown = sorted(set(doc["tables"]) - set(known))
    log.warning("database_restored", tables=len(counts), unknown=unknown)
    return {"restored": counts, "skipped_tables": sorted(NOT_RESTORED), "unknown_tables": unknown,
            "backup_created_at": doc.get("created_at"), "backup_app_version": doc.get("app_version")}


async def run(trigger: str = "schedule") -> SyncRun:
    """Dump, upload, prune. The result is a SyncRun(kind='backup')."""
    s = get_settings()
    row = SyncRun(kind="backup", started_at=utcnow(), source="google drive")
    problem = gdrive.configured(s)
    if problem and trigger == "schedule":
        # Drive not set up is a choice (a managed database such as Render Postgres keeps its own
        # backups), not a failure: no "BACKUP FAILED" email every night. Pressing "Back up now"
        # still says what is missing.
        log.info("backup_skipped_no_drive", reason=problem)
        row.ok, row.error, row.finished_at = False, problem, utcnow()
        return row
    try:
        if problem:
            raise RuntimeError(problem)
        data, counts = await dump()
        name = f"db-{utcnow():%Y%m%d-%H%M}.json.gz"
        f = await gdrive.upload(name, data, "application/gzip", s)
        row.total_rows = sum(counts.values())
        row.accepted = len(counts)
        row.backup_path = f"drive:{f.get('id')}:{name}"
        removed = await prune(s)
        row.warnings = json.dumps([f"{name} ({len(data) // 1024} KB, {row.total_rows} rows in {len(counts)} tables)",
                                   f"{removed} old file(s) removed (kept {s.db_backup_keep_days} days)"])
        row.ok = True
        await activity.record("data", "backup_done", target=name, actor=activity.Actor(name="system"),
                              detail={"trigger": trigger, "bytes": len(data), "tables": counts})
        await alerts.notify(f"Backup saved: {name}", f"{len(data) // 1024} KB, {row.total_rows} rows. Kept in Google "
                            f"Drive for {s.db_backup_keep_days} days.", level="info", topic="backup")
    except Exception as e:  # noqa: BLE001
        row.ok = False
        row.error = str(e)[:2000]
        await activity.record("data", "backup_failed", ok=False, actor=activity.Actor(name="system"),
                              detail={"trigger": trigger, "error": row.error})
        await alerts.notify("BACKUP FAILED", f"{row.error}\n\nNothing was lost, but today's data has no off-site copy "
                            "until this is fixed. System -> Backups has a 'Test' button.", topic="backup")
    row.finished_at = utcnow()
    async with session_scope() as db:
        db.add(row)
    return row


async def save_import(kind: str, data: bytes | None, suffix: str) -> None:
    """Keep each import file in Drive too - but only when it changed since the last one we kept."""
    if not data or gdrive.configured():
        return
    digest = hashlib.sha256(data).hexdigest()
    if _last_import_hash.get(kind) == digest:
        return
    ext = suffix if suffix.startswith(".") else f".{suffix}"
    name = f"import-{kind}-{utcnow():%Y%m%d-%H%M%S}-{digest[:8]}{ext}"
    try:
        await gdrive.upload(name, data)
        _last_import_hash[kind] = digest
    except Exception as e:  # noqa: BLE001 - the import itself already succeeded
        log.warning("import_upload_failed", kind=kind, error=str(e))
        await alerts.notify_throttled(f"import_upload_{kind}", f"The {kind} file could not be copied to Google Drive",
                                      str(e), level="warning", topic="backup")


async def prune(s=None) -> int:
    s = s or get_settings()
    cutoff = (utcnow() - timedelta(days=s.db_backup_keep_days)).isoformat()
    removed = 0
    for f in await gdrive.list_files("", s, limit=5000):
        if not f["name"].startswith(("db-", "import-")):
            continue
        if (f.get("createdTime") or "9999")[:19] < cutoff[:19]:
            await gdrive.delete(f["id"], s)
            removed += 1
    return removed


async def listing() -> list[dict]:
    files = await gdrive.list_files("db-", limit=400)
    return [{"id": f["id"], "name": f["name"], "size": int(f.get("size") or 0), "created": f.get("createdTime")}
            for f in files]


async def last_runs(limit: int = 20) -> list[dict]:
    async with session_scope() as db:
        rows = (await db.execute(select(SyncRun).where(SyncRun.kind == "backup").order_by(SyncRun.id.desc())
                                 .limit(limit))).scalars().all()
    return [{"id": r.id, "at": r.started_at.isoformat() if r.started_at else None, "ok": r.ok, "error": r.error,
             "file": (r.backup_path or "").split(":", 2)[-1] or None,
             "notes": json.loads(r.warnings or "[]")} for r in rows]
