"""What the customer reads for each production status.

PPC sends raw values such as "DONE|Slitting", "QUEUED|2026-11-24T05:02:34.498Z|2026-12-02T04:55:45.547Z"
or "PRINTING_DONE_M|...". The timestamps are dropped to get the status *key* ("DONE|Slitting",
"QUEUED", "PRINTING_DONE_M"); the owner writes the wording for each key in each language on the
dashboard (Order status wording). A key with no wording of its own uses the wording of its first part
("DONE" covers every "DONE|..."), and with none at all a tidied version of the key is shown
("Done - Slitting"), never the raw value with timestamps.

Stored in app_settings under "status_names": {"names": {key: {"en": "...", "hi": "...", "gu": "..."}}}.
"""
from __future__ import annotations

import json
import re
from collections import Counter

import structlog
from sqlalchemy import func, select

from ..db import session_scope
from ..models import AppSetting, OrderCache

log = structlog.get_logger(__name__)

KEY = "status_names"
LANGS = ("en", "hi", "gu")
MAX_TEXT = 300
_names: dict[str, dict[str, str]] = {}

# a date or date-time part: 2026-11-24T05:02:34.498Z, 2026-11-24 05:02, 24/11/2026 ...
_STAMP = re.compile(r"^\s*(\d{4}-\d{1,2}-\d{1,2}([T ][\d:.]+)?Z?|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}([T ][\d:.]+)?|\d{10,13})\s*$")


def status_key(raw: str | None) -> str:
    """The status without its timestamps: "QUEUED|2026-..|2026-.." -> "QUEUED"."""
    parts = [p.strip() for p in str(raw or "").split("|")]
    kept = [p for p in parts if p and not _STAMP.match(p)]
    return "|".join(kept)


def tidy(key: str) -> str:
    """A readable default for a key nobody has worded yet: "PRINTING_DONE_M|x" -> "Printing Done M - X"."""
    parts = [re.sub(r"[_\s]+", " ", p).strip() for p in key.split("|")]
    return " - ".join(p[:1].upper() + p[1:].lower() if p.isupper() or p.islower() else p for p in parts if p)


def _worded(key: str, lang: str) -> str:
    got = _names.get(key) or {}
    return (got.get(lang) or got.get("en") or "").strip()


def display(raw: str | None, lang: str = "en") -> str:
    """The text a customer sees for this raw status, in their language."""
    lang = lang if lang in LANGS else "en"
    key = status_key(raw)
    if not key:
        return ""
    text = _worded(key, lang)
    if not text and "|" in key:
        text = _worded(key.split("|", 1)[0], lang)
    return text or tidy(key)


def names() -> dict[str, dict[str, str]]:
    return {k: dict(v) for k, v in _names.items()}


async def load() -> None:
    try:
        async with session_scope() as db:
            row = await db.get(AppSetting, KEY)
        if row is not None:
            saved = json.loads(row.value)
            if isinstance(saved, dict) and isinstance(saved.get("names"), dict):
                _names.clear()
                _names.update(_clean(saved["names"]))
    except Exception as e:  # noqa: BLE001 - a broken row must not stop the server; tidy keys still show
        log.warning("status_names_load_failed", error=str(e))


def _clean(given: dict) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for k, v in (given or {}).items():
        key = status_key(str(k))
        if not key or not isinstance(v, dict):
            continue
        texts = {lg: str(v.get(lg) or "").strip()[:MAX_TEXT] for lg in LANGS}
        texts = {lg: t for lg, t in texts.items() if t}
        if texts:
            out[key] = texts
    return out


async def save(given: dict) -> dict[str, dict[str, str]]:
    new = _clean(given)
    async with session_scope() as db:
        row = await db.get(AppSetting, KEY)
        value = json.dumps({"names": new}, ensure_ascii=False)
        if row is None:
            db.add(AppSetting(key=KEY, value=value, is_secret=False))
        else:
            row.value = value
    _names.clear()
    _names.update(new)
    return names()


async def seen(db) -> list[dict]:
    """Every status key in the order table now, with how many lines have it and one raw example."""
    rows = (await db.execute(select(OrderCache.real_status, func.count()).group_by(OrderCache.real_status))).all()
    counts: Counter[str] = Counter()
    example: dict[str, str] = {}
    for raw, n in rows:
        key = status_key(raw)
        if not key:
            continue
        counts[key] += n
        example.setdefault(key, raw)
    return [{"key": k, "lines": n, "example": example[k], "default": tidy(k)} for k, n in counts.most_common()]
