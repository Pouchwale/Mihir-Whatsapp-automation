"""A copy of every import, kept as a file wherever the owner says.

The bot's database holds the *current* order table and customer list; the moment a new import lands,
the old one is gone. That is right for answering customers and wrong for everything else: "what did
PPC say on Tuesday?", "the ERP sent us rubbish overnight - what exactly did it send?", "we need last
month's customer list back". So each successful import also drops the data it read into a folder,
exactly as it arrived, named by date.

The folder is BACKUP_DIR (Settings -> Data sources). Anything the machine can write to works: a local
folder, a network share, or a synced folder like Google Drive or OneDrive, which then carries the file
off the server by itself.

Two rules this file keeps:
  * A backup never breaks an import. A full disk, a disconnected share, a permission - any of it is
    reported and the import goes on. Customers must be answerable even when the backup folder is not.
  * The file is written under a temporary name and renamed into place, so a reader (or Google Drive's
    uploader) never picks up half a file.
"""
from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import structlog

from ..config import get_settings

log = structlog.get_logger(__name__)

KINDS = ("orders", "customers")
NAME = re.compile(r"^(orders|customers)-\d{8}-\d{6}(-\d+)?\.")
MAX_BYTES = 200 * 1024 * 1024  # a 200 MB "table" is a mistake somewhere, not an import


@dataclass
class Saved:
    """What happened, in words the Data sources page can show as it is."""

    ok: bool
    path: str = ""
    size: int = 0
    removed: int = 0  # older backups deleted by the keep-this-many rule
    error: str = ""

    def as_note(self) -> str:
        if self.ok:
            extra = f", {self.removed} older file(s) removed" if self.removed else ""
            return f"backup saved to {self.path} ({self.size // 1024 or 1} KB){extra}"
        return f"backup NOT saved: {self.error}"


def folder(settings=None) -> Path | None:
    """Where backups go, or None when the owner has not asked for them."""
    s = settings or get_settings()
    raw = (getattr(s, "backup_dir", "") or "").strip()
    return s.resolve_path(raw) if raw else None


def enabled(settings=None) -> bool:
    return folder(settings) is not None


def check(settings=None) -> Saved:
    """Can we write there? Used by the Test connection buttons, so a wrong path is found before the
    first import rather than at 6:10 tomorrow morning."""
    where = folder(settings)
    if where is None:
        return Saved(ok=True, path="", error="")
    try:
        where.mkdir(parents=True, exist_ok=True)
        probe = where / ".write-test"
        probe.write_bytes(b"ok")
        probe.unlink()
        return Saved(ok=True, path=str(where))
    except OSError as e:
        return Saved(ok=False, path=str(where), error=_explain(e, where))


def save(kind: str, body: bytes | None, suffix: str, settings=None) -> Saved | None:
    """Keep this import's data. None means backups are switched off; never raises."""
    s = settings or get_settings()
    where = folder(s)
    if where is None or kind not in KINDS:
        return None
    if not body:
        return Saved(ok=False, error="there was nothing to save (the source returned no file)")
    if len(body) > MAX_BYTES:
        return Saved(ok=False, error=f"{len(body) // (1024 * 1024)} MB is too big to back up "
                                     f"(the limit is {MAX_BYTES // (1024 * 1024)} MB)")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    ext = _suffix(suffix)
    try:
        where.mkdir(parents=True, exist_ok=True)
        # Two imports inside the same second (a scheduled one and a "Load data now") must not
        # overwrite each other - a backup that quietly replaces another backup is not a backup.
        target = where / f"{kind}-{stamp}{ext}"
        for n in range(2, 60):
            if not target.exists():
                break
            target = where / f"{kind}-{stamp}-{n}{ext}"
        # write beside the target, then rename: a half-written file is never visible to anything
        # watching the folder - and a Drive/OneDrive client watches it constantly
        fd, tmp = tempfile.mkstemp(dir=str(where), prefix=f".{kind}-", suffix=".part")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(body)
            os.replace(tmp, target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        removed = prune(kind, s)
        log.info("backup_saved", kind=kind, path=str(target), bytes=len(body), removed=removed)
        return Saved(ok=True, path=str(target), size=len(body), removed=removed)
    except OSError as e:
        log.warning("backup_failed", kind=kind, folder=str(where), error=str(e))
        return Saved(ok=False, path=str(where), error=_explain(e, where))


def prune(kind: str, settings=None) -> int:
    """Keep the newest N files of this kind; delete the rest. 0 = keep everything for ever."""
    s = settings or get_settings()
    keep = int(getattr(s, "backup_keep", 0) or 0)
    where = folder(s)
    if where is None or keep <= 0:
        return 0
    try:
        # by the time the file was written, not by its name: "…-145337-2.json" sorts before
        # "…-145337.json" as text, which would make the older one look like the newest
        files = sorted((p for p in where.glob(f"{kind}-*") if p.is_file() and NAME.match(p.name)),
                       key=_newest_first, reverse=True)
    except OSError:
        return 0
    removed = 0
    for old in files[keep:]:
        try:
            old.unlink()
            removed += 1
        except OSError:  # a file someone has open is not worth failing an import over
            continue
    return removed


def recent(limit: int = 20, settings=None) -> list[dict]:
    """The backups on disk right now, newest first - what the dashboard lists."""
    where = folder(settings)
    if where is None:
        return []
    try:
        files = sorted((p for p in where.iterdir() if p.is_file() and NAME.match(p.name)),
                       key=_newest_first, reverse=True)[:limit]
        return [{"name": p.name, "kind": p.name.split("-")[0], "size": p.stat().st_size,
                 "at": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
                for p in files]
    except OSError:
        return []


def _newest_first(p: Path) -> tuple[float, str]:
    try:
        return (p.stat().st_mtime, p.name)
    except OSError:
        return (0.0, p.name)


def _suffix(suffix: str) -> str:
    s = (suffix or "").strip().lower()
    if not s:
        return ".dat"
    if not s.startswith("."):
        s = "." + s
    return s if re.fullmatch(r"\.[a-z0-9]{1,8}", s) else ".dat"


def _explain(e: OSError, where: Path) -> str:
    """OSError numbers mean nothing to the person reading the page."""
    import errno

    if e.errno == errno.EACCES:
        return f"no permission to write in {where}. Give the account running the bot write access to that folder."
    if e.errno == errno.ENOENT:
        return f"{where} does not exist and could not be created. Check the path, and that the drive or share is connected."
    if e.errno == errno.ENOSPC:
        return f"the disk holding {where} is full."
    if e.errno in (errno.ENODEV, errno.EHOSTDOWN, errno.ENETDOWN, errno.ENETUNREACH):
        return f"{where} is not reachable right now (a network drive or share that is disconnected)."
    return f"{where}: {e.strerror or e}"
