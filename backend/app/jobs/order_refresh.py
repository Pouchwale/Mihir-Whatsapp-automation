"""Order refresh: pull the whole table from the configured source, map columns, replace orders_cache."""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass, field
from datetime import timedelta

import structlog
from sqlalchemy import delete, func, select

from ..adapters import get_source, map_rows
from ..config import get_settings
from ..db import session_scope
from ..models import OrderCache, SyncRun, utcnow
from ..services import alerts, auto_updates, backup, products, row_filter

log = structlog.get_logger(__name__)
_lock = asyncio.Lock()


@dataclass
class Preview:
    ok: bool
    source: str = ""
    headers: list[str] = field(default_factory=list)
    resolved: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    total_raw: int = 0
    mapped: int = 0
    skipped: int = 0
    skipped_rows: list[dict] = field(default_factory=list)
    sample: list[dict] = field(default_factory=list)
    row_filter: dict = field(default_factory=dict)
    # per column: the different parts found and how many rows hold each (for the filter tick boxes)
    column_choices: dict = field(default_factory=dict)
    # per source URL: rows fetched, left out by the filter, skipped, kept (see by_source)
    sources: list[dict] = field(default_factory=list)
    error: str | None = None
    at: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


last_preview: Preview | None = None


def _missing_text(missing: list[str], s) -> str:
    return ("column(s) not found in the table: " + ", ".join(f"{m} -> '{s.orders_column_map.get(m)}'" for m in missing)
            + " - pick the right column, or remove it if your table does not have one")


def _filter(raw_rows: list[dict], s) -> row_filter.Filtered:
    return row_filter.apply(raw_rows, s.orders_filter_column, s.orders_filter_values, s.orders_filter_mode,
                            keep_blank=s.orders_filter_blank == "keep")


def by_source(fr, flt, mr, fallback: str = "") -> tuple[list[dict], list[str]]:
    """Where every row came from and what became of it: per source URL, how many rows were fetched,
    how many the row filter left out, how many were skipped (and why) and how many were kept - plus,
    for each kept row, its source's name.

    Rows from several URLs follow one another in the fetched table, and the filter and the column
    matching keep the rows they keep in order, so each kept row is traced back by its position."""
    srcs = list(fr.sources or []) or [{"name": fallback or "orders", "url": "", "rows": len(fr.raw_rows)}]
    owner: list[int] = []
    for i, src in enumerate(srcs):
        owner += [i] * int(src.get("rows") or 0)
    owner += [len(srcs) - 1] * (len(fr.raw_rows) - len(owner))  # never short, whatever a source said
    pos = {id(r): i for i, r in enumerate(fr.raw_rows)}
    after_filter = [owner[pos[id(r)]] for r in flt.rows]
    kept_from = [after_filter[k] for k in mr.kept_index] if mr.kept_index or not mr.rows else after_filter[:len(mr.rows)]
    out = [{"name": s.get("name") or "", "url": s.get("url") or "", "fetched": 0, "left_out": 0, "skipped": 0,
            "kept": 0, "so": 0} for s in srcs]
    for i in owner[:len(fr.raw_rows)]:
        out[i]["fetched"] += 1
    for i in after_filter:
        out[i]["skipped"] += 1  # passed the filter; the kept ones are taken off below
    sos: list[set] = [set() for _ in srcs]
    for k, i in enumerate(kept_from):
        out[i]["kept"] += 1
        out[i]["skipped"] -= 1
        sos[i].add(mr.rows[k].so_no)
    for i, o in enumerate(out):
        o["left_out"] = o["fetched"] - o["skipped"] - o["kept"]
        o["so"] = len(sos[i])
    return out, [out[i]["name"] for i in kept_from]


def _rank(name: str, order: int) -> tuple[int, int]:
    """Which copy of a line wins: an open/current report before an archived one, then URL order."""
    return (1 if "archiv" in (name or "").lower() else 0, order)


def drop_older_copies(rows: list, names: list[str], per_source: list[dict]) -> tuple[list, list[str]]:
    """One row per order line (SO + item code) across reports. The same line in an open and an archived
    report is the same order at two moments; keeping both lets a customer get the old status. Rows
    inside one report are left as they are, and a row without an item code is never merged."""
    if len(per_source) < 2:
        return rows, names
    order = {s["name"]: i for i, s in enumerate(per_source)}
    best: dict[tuple[str, str], tuple[tuple[int, int], str]] = {}
    for r, n in zip(rows, names):
        fg = (r.fg_item_code or "").strip().upper()
        if not fg:
            continue
        key = ((r.so_no or "").strip().upper(), fg)
        rank = _rank(n, order.get(n, 999))
        if key not in best or rank < best[key][0]:
            best[key] = (rank, n)
    kept, kept_names = [], []
    dup = {s["name"]: 0 for s in per_source}
    for r, n in zip(rows, names):
        fg = (r.fg_item_code or "").strip().upper()
        if fg and best[((r.so_no or "").strip().upper(), fg)][1] != n:
            dup[n] = dup.get(n, 0) + 1
            continue
        kept.append(r)
        kept_names.append(n)
    for s in per_source:
        s["older_copy"] = dup.get(s["name"], 0)
        s["kept"] -= s["older_copy"]
        if s["older_copy"]:  # SO numbers of what is really kept
            s["so"] = len({r.so_no for r, n in zip(kept, kept_names) if n == s["name"]})
    return kept, kept_names


def _sample(row, s) -> dict:
    """One row as the Test result shows it: the bot's columns that are matched, then the owner's own
    under their labels."""
    mapped = {k for k, v in (s.orders_column_map or {}).items() if v}
    out = {k: v for k, v in asdict(row).items() if k != "extra" and k in mapped}
    for col in s.orders_custom_columns or []:
        out[col["label"]] = row.extra.get(col["key"]) or None
    return out


async def test_fetch(settings=None) -> Preview:
    """Fetch + map without writing anything. Used by the dashboard 'Test' buttons.
    Pass a draft settings object to try values that have not been saved yet."""
    global last_preview
    s = settings or get_settings()
    src = get_source(s)
    try:
        fr = await src.fetch()
        flt = _filter(fr.raw_rows, s)
        mr = map_rows(flt.rows, s.orders_column_map, s.orders_custom_columns, s.orders_match_by)
        per_source, names = by_source(fr, flt, mr, src.describe())
        mr.rows, names = drop_older_copies(mr.rows, names, per_source)
        skip = products.parse(s.orders_skip_products)
        mr.rows, _ = products.keep_shared(mr.rows, names, per_source, skip)
        sample = [_sample(r, s) for r in mr.rows[:5]]
        warnings = ([flt.note()] if flt.on and not flt.error else []) + mr.warnings
        older = sum(x.get("older_copy", 0) for x in per_source)
        if older:
            warnings.append(f"{older} row(s) were an older copy of an order line also in another report - the open/current one is kept")
        if products.note(skip):
            warnings.append(products.note(skip))
        p = Preview(ok=not mr.missing and not flt.error, source=fr.description, headers=mr.headers, resolved=mr.resolved,
                    warnings=warnings, missing=mr.missing, total_raw=len(fr.raw_rows), mapped=len(mr.rows),
                    skipped=mr.skipped, skipped_rows=mr.skipped_rows, sample=sample, row_filter=flt.to_dict(),
                    column_choices=row_filter.choices(fr.raw_rows), sources=per_source, at=utcnow().isoformat())
        if mr.missing:
            p.error = _missing_text(mr.missing, s)
        elif flt.error:
            p.error = flt.error
    except Exception as e:  # noqa: BLE001
        p = Preview(ok=False, source=src.describe(), error=str(e), at=utcnow().isoformat())
    if settings is None:
        last_preview = p
    return p


# A report that suddenly answers with far fewer rows is far more likely broken (an error page, a
# half-finished export) than a factory that shipped half its orders in five minutes. Customers would be
# told their orders are gone, and auto-updates would send whatever changed. So a sharp drop is refused,
# and believed only once it has come back the same for DROP_CONFIRM refreshes in a row.
DROP_MIN_ROWS = 20      # smaller reports swing too much to judge
DROP_RATIO = 0.5        # fewer than half of the last good count is a drop
DROP_CONFIRM = 3        # the same drop this many times in a row is real
_drops: dict[str, tuple[int, int]] = {}  # report name -> (rows it now gives, times in a row)


async def _check_drop(per_source: list[dict]) -> None:
    async with session_scope() as db:
        last = await db.scalar(select(SyncRun).where(SyncRun.kind == "orders", SyncRun.ok.is_(True))
                               .order_by(SyncRun.id.desc()).limit(1))
    before = {x.get("name") or x.get("url") or "": int(x.get("fetched") or 0)
              for x in json.loads((last.sources if last else None) or "[]")}
    problems = []
    for src in per_source:
        name = src.get("name") or src.get("url") or ""
        had, now = before.get(name, 0), int(src.get("fetched") or 0)
        if had < DROP_MIN_ROWS or now >= had * DROP_RATIO:
            _drops.pop(name, None)
            continue
        seen, times = _drops.get(name, (-1, 0))
        times = times + 1 if seen == now else 1
        _drops[name] = (now, times)
        if times < DROP_CONFIRM:
            problems.append(f"{name or 'the report'} gave {now} rows, down from {had}")
        else:
            _drops.pop(name, None)  # the same for 15 minutes: believe it
    if problems:
        raise ValueError("; ".join(problems) + f". Refused as a likely broken report - kept the last good orders. "
                         f"If it is right, it is taken after {DROP_CONFIRM} refreshes in a row.")


async def run() -> SyncRun:
    s = get_settings()
    async with _lock:
        run_row = SyncRun(kind="orders", started_at=utcnow())
        src = get_source(s)
        run_row.source = src.describe()[:255]
        try:
            fr = await src.fetch()
            flt = _filter(fr.raw_rows, s)
            if flt.error:
                raise ValueError(flt.error)
            mr = map_rows(flt.rows, s.orders_column_map, s.orders_custom_columns, s.orders_match_by)
            run_row.raw_headers = json.dumps(mr.headers, ensure_ascii=False)
            run_row.warnings = json.dumps(([flt.note()] if flt.on else []) + mr.warnings, ensure_ascii=False)
            run_row.total_rows = len(fr.raw_rows)
            run_row.accepted = len(mr.rows)
            run_row.rejected = mr.skipped
            # which rows, not just how many: the same detail the customer import already keeps
            run_row.rejected_rows = json.dumps(mr.skipped_rows, ensure_ascii=False)
            per_source, row_source = by_source(fr, flt, mr, src.describe())
            mr.rows, row_source = drop_older_copies(mr.rows, row_source, per_source)
            skip = products.parse(s.orders_skip_products)
            shared_before = len(mr.rows)
            mr.rows, row_source = products.keep_shared(mr.rows, row_source, per_source, skip)
            run_row.accepted = len(mr.rows)
            run_row.sources = json.dumps(per_source, ensure_ascii=False)
            older = sum(x.get("older_copy", 0) for x in per_source)
            if older:
                run_row.warnings = json.dumps(json.loads(run_row.warnings or "[]") + [
                    f"{older} row(s) were an older copy of an order line also in another report - "
                    "the open/current one was kept"], ensure_ascii=False)
            if products.note(skip):
                run_row.warnings = json.dumps(json.loads(run_row.warnings or "[]") + [products.note(skip)], ensure_ascii=False)
            if mr.missing:
                raise ValueError(_missing_text(mr.missing, s) + f". Headers seen: {mr.headers}")
            await _check_drop(per_source)
            # every row was a switched-off product: the report is fine, so an empty cache is the truth -
            # keeping the last one would go on sending the products the owner just switched off
            if not mr.rows and not shared_before:
                if flt.on and fr.raw_rows:
                    raise ValueError(f"the row filter left no rows ({flt.note()}); keeping last good cache")
                raise ValueError("source returned 0 usable rows; keeping last good cache")
            now = utcnow()
            async with session_scope() as db:
                # the lines as they were, so auto-updates can tell what changed (None when switched off)
                before = await auto_updates.snapshot(db)
                await db.execute(delete(OrderCache).where(OrderCache.is_test.isnot(True)))  # test orders stay
                db.add_all(
                    OrderCache(so_no=r.so_no, po_no=r.po_no, fg_item_code=r.fg_item_code,
                               fg_description=r.fg_description, customer_name=r.customer_name,
                               customer_code=r.customer_code, connection_status=r.connection_status,
                               real_status=r.real_status, extra=json.dumps(r.extra, ensure_ascii=False) if r.extra else None,
                               source_name=name or None, fetched_at=now)
                    for r, name in zip(mr.rows, row_source)
                )
                run_row.ok = True
                run_row.finished_at = utcnow()
                db.add(run_row)
            from ..services import db_backup  # off-site copy of the file, when it changed

            await db_backup.save_import("orders", fr.raw, fr.suffix)
            kept = backup.save("orders", fr.raw, fr.suffix)
            if kept is not None:
                run_row.backup_path = kept.path if kept.ok else None
                warnings = json.loads(run_row.warnings or "[]")
                warnings.append(kept.as_note())
                run_row.warnings = json.dumps(warnings, ensure_ascii=False)
                async with session_scope() as db:
                    db.add(run_row)
                if not kept.ok:
                    await alerts.notify("Order data imported, but the backup was not saved", kept.error, level="warning", topic="backup")
            log.info("order_refresh_done", rows=len(mr.rows), source=fr.description)
            await auto_updates.after_refresh(before)
        except Exception as e:  # noqa: BLE001
            run_row.ok = False
            run_row.error = str(e)
            run_row.finished_at = utcnow()
            async with session_scope() as db:
                db.add(run_row)
            log.error("order_refresh_failed", error=str(e))
            await alerts.notify("Order refresh failed (last good cache kept)", str(e), topic=None)  # emailed by services/recovery.py
        return run_row


async def last_fetched_at():
    async with session_scope() as db:
        return await db.scalar(select(func.max(OrderCache.fetched_at)))


async def check_stale() -> bool:
    s = get_settings()
    last = await last_fetched_at()
    if last is None:
        return True
    stale = utcnow() - last > timedelta(minutes=s.orders_stale_minutes)
    if stale:
        # checked every 5 minutes: once an hour is plenty while it stays stale.
        # Stored times are UTC; people read India time, so say it in India time.
        ist = last + timedelta(hours=5, minutes=30)
        await alerts.notify_throttled("orders_stale", "Orders cache is stale",
                                      f"last fetch {ist:%d %b %Y, %I:%M %p} IST (more than {s.orders_stale_minutes} min ago)",
                                      level="warning",
                                      min_interval_s=3600, topic="data_failure")
    return stale


async def count() -> int:
    async with session_scope() as db:
        return (await db.scalar(select(func.count(OrderCache.id)))) or 0
