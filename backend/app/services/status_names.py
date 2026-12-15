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
from datetime import datetime, timedelta

import structlog
from sqlalchemy import func, select

from ..db import session_scope
from ..models import AppSetting, OrderCache

log = structlog.get_logger(__name__)

KEY = "status_names"
LANGS = ("en", "hi", "gu")
MAX_TEXT = 300
_names: dict[str, dict[str, str]] = {}
# How the status is put together, chosen on the Status wording page:
#   time    - "datetime" (6 Dec 2026, 4:56 PM), "date" (6 Dec 2026), "off" (no date) or "custom": the
#             owner's own line per language, with the blanks {status}, {date} and {time}
#   style   - how an order reads wherever a workflow step uses Order display: "short" (SO 34544 - Wait) or
#             "detailed" (SO, item, description and status on their own lines)
#   date    - how every date reads, in statuses and {sys.date}: "text" (6 Dec 2026), "slash" (06/12/2026),
#             "dash" (06-12-2026) or "custom": the owner's own, with {d} {dd} {mm} {mon} {month} {yyyy} {yy}
OPTIONS = {"time": ("datetime", "date", "off", "custom"), "style": ("short", "detailed"),
           "date": ("text", "slash", "dash", "custom")}
DEFAULT_OPTIONS = {"time": "datetime", "style": "short", "date": "text"}
DEFAULT_DATE_FORMAT = "{d} {mon} {yyyy}"
_MONTH_NAMES = ("January", "February", "March", "April", "May", "June", "July", "August", "September",
                "October", "November", "December")
DEFAULT_FORMAT = {"en": "{status} (since {date}, {time})"}
MAX_FORMAT = 200
#   hidden      - stages customers are not told about (e.g. "DONE|Doctoring"); they read hidden_text instead
#   hidden_text - that general wording per language, "In production" unless changed; all of it left
#                 empty means a hidden stage shows no status at all
#   quiet       - stages that never start an auto-update: still shown when asked, just not announced
DEFAULT_HIDDEN_TEXT = {"en": "In production", "hi": "उत्पादन में", "gu": "ઉત્પાદનમાં"}
MAX_HIDDEN = 500
_options: dict = {**DEFAULT_OPTIONS, "format": dict(DEFAULT_FORMAT), "date_format": DEFAULT_DATE_FORMAT,
                  "hidden": [], "hidden_text": dict(DEFAULT_HIDDEN_TEXT), "quiet": []}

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


def is_hidden(raw: str | None) -> bool:
    """A stage the owner chose not to show customers (Status wording page)."""
    key = status_key(raw)
    return bool(key) and key in (_options.get("hidden") or ())


def hidden_text(lang: str = "en") -> str:
    """What a hidden stage reads as: "" when the owner left the wording empty (show no status)."""
    got = _options.get("hidden_text")
    if got == {}:
        return ""  # every box emptied on purpose: no status at all
    got = got or DEFAULT_HIDDEN_TEXT
    return (got.get(lang) or got.get("en") or DEFAULT_HIDDEN_TEXT.get(lang) or DEFAULT_HIDDEN_TEXT["en"]).strip()


def is_quiet(raw: str | None) -> bool:
    """A stage the owner chose not to send auto-updates for (Status wording page)."""
    key = status_key(raw)
    return bool(key) and key in (_options.get("quiet") or ())


def worth_telling(old: str | None, new: str | None) -> bool:
    """Whether a move from `old` to `new` is news an auto-update may carry. Not when the new stage is
    quiet, and not when the customer would read nothing new: hidden to hidden reads the same, and a
    hidden stage with no wording reads nothing at all."""
    if is_quiet(new):
        return False
    return not (is_hidden(new) and (is_hidden(old) or not hidden_text("en")))


def display(raw: str | None, lang: str = "en") -> str:
    """The text a customer sees for this raw status, in their language."""
    lang = lang if lang in LANGS else "en"
    key = status_key(raw)
    if not key:
        return ""
    if is_hidden(raw):
        return hidden_text(lang)
    text = _worded(key, lang)
    if not text and "|" in key:
        text = _worded(key.split("|", 1)[0], lang)
    return text or tidy(key)


_ISO = re.compile(r"^\s*(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ](\d{1,2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?)?\s*(Z)?\s*$")
_IST = timedelta(hours=5, minutes=30)
_SINCE = {"en": "since {t}", "hi": "{t} से", "gu": "{t} થી"}
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def stamp(raw: str | None) -> datetime | None:
    """The latest date-time inside a raw status ("WAIT|2026-12-06T11:26:59.138Z"), in India time.
    PPC writes UTC with a Z; a stamp without a time is a plain date."""
    best = None
    for part in str(raw or "").split("|"):
        m = _ISO.match(part)
        if not m:
            continue
        y, mo, d, hh, mm, ss, z = m.groups()
        try:
            t = datetime(int(y), int(mo), int(d), int(hh or 0), int(mm or 0), int(ss or 0))
        except ValueError:
            continue
        if z:
            t += _IST
        best = t if best is None or t > best else best
    return best


def when_text(t: datetime, with_clock: bool = True) -> str:
    """6 Dec 2026, 4:56 PM - the way a customer reads a date, in India time."""
    hour = t.hour % 12 or 12
    has_clock = with_clock and (t.hour, t.minute, t.second) != (0, 0, 0)
    clock = f", {hour}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}" if has_clock else ""
    return f"{date_text(t)}{clock}"


def date_text(t: datetime) -> str:
    """A date in the style chosen on the Status wording page (6 Dec 2026 unless changed)."""
    how = _options.get("date", "text")
    fmt = {"slash": "{dd}/{mm}/{yyyy}", "dash": "{dd}-{mm}-{yyyy}"}.get(how) or (
        (_options.get("date_format") or DEFAULT_DATE_FORMAT) if how == "custom" else DEFAULT_DATE_FORMAT)
    parts = {"{dd}": f"{t.day:02d}", "{d}": str(t.day), "{mm}": f"{t.month:02d}", "{month}": _MONTH_NAMES[t.month - 1],
             "{mon}": _MONTHS[t.month - 1], "{yyyy}": str(t.year), "{yy}": f"{t.year % 100:02d}"}
    for blank, value in parts.items():
        fmt = fmt.replace(blank, value)
    return fmt


def with_time(raw: str | None, lang: str = "en") -> str:
    """The worded status and, when PPC gave a time, since when: "Waiting (since 6 Dec 2026, 4:56 PM)"."""
    text = display(raw, lang)
    how = _options.get("time", "datetime")
    # a hidden stage's date would tell when that stage began, so it goes too
    t = stamp(raw) if how != "off" and not is_hidden(raw) else None
    if not text or t is None:
        return text
    if how == "custom":
        return fill(own_format(lang), text, t)
    return f"{text} ({_SINCE.get(lang, _SINCE['en']).format(t=when_text(t, how == 'datetime'))})"


def own_format(lang: str) -> str:
    """The owner's own line for this language; another language's is used when this one is empty."""
    fmt = _options.get("format") or {}
    return (fmt.get(lang) or fmt.get("en") or DEFAULT_FORMAT["en"]).strip()


def fill(fmt: str, status: str, t: datetime) -> str:
    """The owner's line with its blanks filled in. A line without {status} still names the status."""
    hour = t.hour % 12 or 12
    out = (fmt.replace("{date}", when_text(t, False))
              .replace("{time}", f"{hour}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}")
              .replace("{status}", status))
    return out if "{status}" in fmt else f"{status} {out}".strip()


def now_date() -> str:
    """Today in India, in the chosen date style - {sys.date} in workflows."""
    return date_text(datetime.utcnow() + _IST)


def newest_per_item(rows: list) -> list:
    """One row per item code (or per SO when there is no item code) when PPC's own times say which is
    current: the same line can appear again for a later job, and the customer should hear where it
    stands now, once. Rows without a time cannot be ranked, so they are all kept."""
    out: list = []
    seen: dict[tuple[str, str], int] = {}  # key -> index in out of the dated row kept for it
    for r in rows:
        key = ((getattr(r, "so_no", "") or "").strip().upper(), (getattr(r, "fg_item_code", "") or "").strip().upper())
        mine = stamp(getattr(r, "real_status", None))
        if mine is None:
            out.append(r)
            continue
        if key not in seen:
            seen[key] = len(out)
            out.append(r)
        elif mine > stamp(getattr(out[seen[key]], "real_status", None)):
            out[seen[key]] = r
    return out


def names() -> dict[str, dict[str, str]]:
    return {k: dict(v) for k, v in _names.items()}


def options() -> dict:
    return {**_options, "format": dict(_options.get("format") or {}), "hidden": list(_options.get("hidden") or []),
            "hidden_text": dict(_options.get("hidden_text") or {}), "quiet": list(_options.get("quiet") or [])}


def _clean_options(given) -> dict:
    given = given if isinstance(given, dict) else {}
    out: dict = {k: (str(given.get(k)) if str(given.get(k)) in allowed else DEFAULT_OPTIONS[k]) for k, allowed in OPTIONS.items()}
    fmt = given.get("format") if isinstance(given.get("format"), dict) else {}
    fmt = {lg: " ".join(str(fmt.get(lg) or "").split())[:MAX_FORMAT] for lg in LANGS}
    out["format"] = {lg: v for lg, v in fmt.items() if v} or dict(DEFAULT_FORMAT)
    out["date_format"] = " ".join(str(given.get("date_format") or "").split())[:40] or DEFAULT_DATE_FORMAT
    hidden = given.get("hidden") if isinstance(given.get("hidden"), list) else []
    out["hidden"] = sorted({k for k in (status_key(str(h))[:200] for h in hidden[:MAX_HIDDEN]) if k})
    words = given.get("hidden_text")
    if isinstance(words, dict):
        # every box emptied on purpose = show no status; a missing key (older saves) keeps the default
        words = {lg: " ".join(str(words.get(lg) or "").split())[:MAX_TEXT] for lg in LANGS}
        out["hidden_text"] = {lg: v for lg, v in words.items() if v}
    else:
        out["hidden_text"] = dict(DEFAULT_HIDDEN_TEXT)
    quiet = given.get("quiet") if isinstance(given.get("quiet"), list) else []
    out["quiet"] = sorted({k for k in (status_key(str(q))[:200] for q in quiet[:MAX_HIDDEN]) if k})
    return out


async def load() -> None:
    try:
        async with session_scope() as db:
            row = await db.get(AppSetting, KEY)
        if row is not None:
            saved = json.loads(row.value)
            if isinstance(saved, dict) and isinstance(saved.get("names"), dict):
                _names.clear()
                _names.update(_clean(saved["names"]))
            if isinstance(saved, dict):
                _options.clear()
                _options.update(_clean_options(saved.get("options")))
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


async def save(given: dict, opts: dict | None = None) -> dict[str, dict[str, str]]:
    """Save the wording, and the options when given (left out = keep the current ones)."""
    new = _clean(given)
    chosen = _clean_options(opts) if opts is not None else dict(_options)
    async with session_scope() as db:
        row = await db.get(AppSetting, KEY)
        value = json.dumps({"names": new, "options": chosen}, ensure_ascii=False)
        if row is None:
            db.add(AppSetting(key=KEY, value=value, is_secret=False))
        else:
            row.value = value
    _names.clear()
    _names.update(new)
    _options.clear()
    _options.update(chosen)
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
    return [{"key": k, "lines": n, "example": example[k], "default": tidy(k), "hidden": k in (_options.get("hidden") or ()),
             "quiet": k in (_options.get("quiet") or ())}
            for k, n in counts.most_common()]


# ---------------- Order display: how an order reads in workflow steps that follow it ----------------
_STATUS_WORD = {"en": "Status", "hi": "स्टेटस", "gu": "સ્ટેટસ"}
NL = chr(10)


def _get(row, field: str) -> str:
    v = row.get(field) if isinstance(row, dict) else getattr(row, field, "")
    return " ".join(str(v or "").split())


def row_title(row, per_item: bool, with_so: bool = False) -> str:
    """A list row's title: the item code when the list has one row per item, else the SO. An item that
    is in more than one of the customer's orders (`with_so`) also names its SO, or the rows would read
    the same and only one could ever be picked."""
    fg, so = _get(row, "fg_item_code"), _get(row, "so_no")
    if per_item and fg:
        return f"SO {so} · {fg}" if with_so and so else fg
    return f"SO {so}"


def row_description(row, per_item: bool) -> str:
    """The smaller line under a list row. The status is already the worded one (find_rows)."""
    status = _get(row, "real_status")
    if _options.get("style") != "detailed":
        return status
    desc = _get(row, "fg_description") if per_item else _get(row, "fg_item_code")
    # status first: WhatsApp cuts this line at 72 characters, and the status is what they came for
    return f"{status} · {desc}" if desc and status else (desc or status)


def list_line(row, per_item: bool) -> str:
    """One line of {orders_list}."""
    so, fg, status = _get(row, "so_no"), _get(row, "fg_item_code"), _get(row, "real_status")
    head = f"SO {so}"
    if per_item and fg:
        head += f" · {fg}"
    if _options.get("style") == "detailed":
        extra = _get(row, "fg_description") if per_item else fg
        if extra:
            head += f" ({extra})"
    return f"{head}: {status}" if status else head


def _bold_lines(text: str) -> str:
    """WhatsApp bold stops at a line break, so each line gets its own pair."""
    return NL.join(f"*{t.strip()}*" if t.strip() else t for t in text.split(NL))


def order_reply(so: str, items: str, po: str, desc: str, status: str, lang: str = "en") -> str:
    """{answer_reply}: a checked order as the customer reads it, in the chosen style. Empty parts are
    left out, never shown as a bare "PO" or "()"."""
    lang = lang if lang in LANGS else "en"
    one_item = bool(items) and "," not in items
    several = NL in status
    # no SO when the rows span several orders: each status line then names its own SO
    head = (f"SO {so}" + (f" · {items}" if one_item else "")) if so else (items if one_item else "")
    if _options.get("style") != "detailed":
        if not head:
            return status
        if several:
            return f"*{head}*{NL}{status}"
        return f"*{head}* - {status}" if status else f"*{head}*"
    lines = [f"*{head}*"] if head else []
    if po:
        lines.append(f"PO {po}")
    if desc and one_item:
        lines.append(desc)
    word = _STATUS_WORD.get(lang, _STATUS_WORD["en"])
    if several:
        lines += [f"{word}:", _bold_lines(status)]
    elif status:
        lines.append(f"{word}: *{status}*")
    return NL.join(lines)


def with_options(chosen: dict | None):
    """Use these (unsaved) choices for a moment - for the preview on the Order display page. The caller
    must not await while they are in place: one process serves everyone."""
    class _Swap:
        def __enter__(self):
            self.saved = options()
            if chosen is not None:
                _options.clear()
                _options.update(_clean_options(chosen))
            return self

        def __exit__(self, *exc):
            _options.clear()
            _options.update(self.saved)
            return False
    return _Swap()
