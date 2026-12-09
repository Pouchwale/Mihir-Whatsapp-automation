"""Common pieces for every orders source: the row shape and the column map."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Protocol

from ..columns import VALUE_MAX

# What the order-status bot needs to answer a customer. None of it is required to import - a table
# without an SO number can still feed a workflow - but a column that IS named and cannot be found is
# an error, because that is a typo, and importing it would empty the column for every customer.
REQUIRED = ("so_no", "customer_name", "real_status")
OPTIONAL = ("po_no", "fg_item_code", "fg_description", "customer_code", "connection_status")
FIELDS = REQUIRED + OPTIONAL

# Said when one of them is left out, so the owner knows what they gave up.
WITHOUT = {
    "so_no": "no order number column: the order-status bot cannot look an order up (workflows can still use the rest)",
    "real_status": "no real status column: there is no status to tell a customer",
    "customer_name": "no customer name column: orders are matched to customers by name, so no customer will see "
                     "an order - match it, or match orders by customer code",
    "customer_code": "no customer code column: orders are matched to customers by code, so no customer will see "
                     "an order - match it, or match orders by name",
}


def matched_columns(settings) -> list[str]:
    """Every column name the owner matched, their own added ones included. An HTML report page can
    hold several tables; these names are how the reader tells the data from the navigation."""
    out = [str(v) for v in (settings.orders_column_map or {}).values() if str(v or "").strip()]
    out += [str(c.get("header") or "") for c in (settings.orders_custom_columns or []) if c.get("header")]
    return out


def needed(match_by: str = "name") -> tuple[str, ...]:
    """The columns the order-status bot relies on under the chosen way of matching orders."""
    return ("so_no", "real_status", "customer_code" if match_by == "code" else "customer_name")


@dataclass
class OrderRow:
    so_no: str = ""
    customer_name: str = ""
    real_status: str | None = None
    po_no: str | None = None
    fg_item_code: str | None = None
    fg_description: str | None = None
    customer_code: str | None = None
    connection_status: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


@dataclass
class FetchResult:
    raw_rows: list[dict]
    description: str  # e.g. "http GET https://... (json)"
    headers: list[str] = field(default_factory=list)
    # exactly what the source sent, for the backup folder (services/backup.py). A SQL source has no
    # file of its own, so it writes its rows out as CSV.
    raw: bytes | None = None
    suffix: str = ""
    # Where the rows came from, in order: [{"name", "url", "rows"}]. Several URLs give one entry each,
    # and their rows follow one another in raw_rows. Empty for a source with a single origin.
    sources: list[dict] = field(default_factory=list)


@dataclass
class MappedResult:
    rows: list[OrderRow]
    headers: list[str]
    resolved: dict[str, str]  # field -> actual header used
    warnings: list[str]
    missing: list[str]  # required fields with no header
    skipped: int = 0
    # the first few skipped rows, with the reason - a count on its own cannot be acted on
    skipped_rows: list[dict] = field(default_factory=list)
    # for each row kept, its position in the input (so a row can be traced back to its source)
    kept_index: list[int] = field(default_factory=list)


SKIPPED_SHOWN = 50


class Source(Protocol):
    async def fetch(self) -> FetchResult: ...

    def describe(self) -> str: ...


def _norm_header(h: object) -> str:
    return re.sub(r"\s+", " ", str(h or "")).strip().casefold()


def cell_to_str(v: object, *, preserve: bool = False) -> str | None:
    """Excel/JSON cells to text. `preserve=True` keeps the string byte-exact (customer_name)."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    if isinstance(v, (int,)):
        return str(v)
    s = str(v)
    if preserve:
        return s
    return s.strip()


def _find(headers: list[str], normed: dict[str, str], wanted: str) -> tuple[str, bool]:
    """(header, exact). Exact first, then ignoring case and spacing."""
    if wanted in headers:
        return wanted, True
    alt = normed.get(_norm_header(wanted))
    return (alt, False) if alt is not None else ("", False)


def resolve_headers(headers: list[str], column_map: dict[str, str],
                    match_by: str = "name") -> tuple[dict[str, str], list[str], list[str]]:
    """field -> header, plus warnings, plus `missing`: columns the bot relies on that are named but are
    not in the table. Leaving a column out is allowed and only warned about."""
    resolved: dict[str, str] = {}
    warnings: list[str] = []
    missing: list[str] = []
    normed = {_norm_header(h): h for h in headers}
    relied_on = needed(match_by)
    for fld in FIELDS:
        wanted = column_map.get(fld)
        if not wanted:
            if fld in relied_on:
                warnings.append(WITHOUT[fld])
            continue
        got, exact = _find(headers, normed, wanted)
        if got:
            resolved[fld] = got
            if not exact:
                warnings.append(f"column '{wanted}' matched '{got}' case/space-insensitively")
        elif fld in relied_on:
            missing.append(fld)
        else:
            warnings.append(f"optional column '{wanted}' ({fld}) not found")
    return resolved, warnings, missing


def map_rows(raw_rows: list[dict], column_map: dict[str, str], custom: list[dict] | None = None,
             match_by: str = "name") -> MappedResult:
    headers: list[str] = []
    seen = set()
    for r in raw_rows:
        for k in r.keys():
            if k not in seen:
                seen.add(k)
                headers.append(str(k))
    if not raw_rows:
        # Nothing came back at all: there are no columns to be missing, and saying "SO No not found"
        # would send the owner to fix a column map that is fine.
        return MappedResult([], [], {}, ["the source returned no rows"], [], 0)
    resolved, warnings, missing = resolve_headers(headers, column_map, match_by)
    normed = {_norm_header(h): h for h in headers}
    added: dict[str, str] = {}  # key -> header, for the owner's own columns
    for col in custom or []:
        got, exact = _find(headers, normed, col["header"])
        if got:
            added[col["key"]] = got
            if not exact:
                warnings.append(f"column '{col['header']}' matched '{got}' case/space-insensitively")
        else:
            warnings.append(f"your column '{col['label']}' ('{col['header']}') not found")
    if missing:
        return MappedResult([], headers, resolved, warnings, missing, 0)
    if not resolved and not added:
        return MappedResult([], headers, resolved, warnings + ["none of the matched columns are in this table"],
                            [], 0)

    rows: list[OrderRow] = []
    kept_index: list[int] = []
    skipped = 0
    skipped_rows: list[dict] = []
    why: dict[str, int] = {}  # counted for EVERY skipped row, not just the ones listed below
    link_label = "customer code" if match_by == "code" else "customer name"
    for line_no, r in enumerate(raw_rows, start=2):  # 1 is the header row, as a spreadsheet counts
        def cell(fld: str, preserve: bool = False) -> str | None:
            return cell_to_str(r.get(resolved[fld]), preserve=preserve) if fld in resolved else None

        extra = {k: (cell_to_str(r.get(h)) or "")[:VALUE_MAX] for k, h in added.items()}
        row = OrderRow(
            so_no=cell("so_no") or "",
            # byte-exact: the name is compared as written, trailing space and all
            customer_name=cell("customer_name", preserve=True) or "",
            real_status=cell("real_status"),
            po_no=cell("po_no"),
            fg_item_code=cell("fg_item_code"),
            fg_description=cell("fg_description"),
            customer_code=cell("customer_code"),
            connection_status=cell("connection_status"),
            extra={k: v for k, v in extra.items() if v},
        )
        # A blank line in the sheet is nothing to keep. Nor is a row missing the SO number or the
        # customer it belongs to, when the table has those columns: the bot could never show it.
        link = "customer_code" if match_by == "code" else "customer_name"
        blank = not any((row.so_no, row.customer_name, row.real_status, row.po_no, row.fg_item_code,
                         row.fg_description, row.customer_code, row.connection_status, row.extra))
        why_row = ("empty row" if blank
               else "no order number" if ("so_no" in resolved and not row.so_no)
               else f"no {link_label}" if (link in resolved and not getattr(row, link)) else "")
        if why_row:
            skipped += 1
            why[why_row] = why.get(why_row, 0) + 1
            if len(skipped_rows) < SKIPPED_SHOWN:
                shown = {column_map.get(f) or f: str(r.get(resolved[f], "") or "")[:60]
                         for f in ("so_no", "po_no", "fg_item_code", "customer_name", "customer_code", "real_status")
                         if f in resolved}
                skipped_rows.append({"row": line_no, "reason": why_row, **shown})
            continue
        rows.append(row)
        kept_index.append(line_no - 2)
    if skipped:
        said = {"empty row": "empty", "no order number": "without an order number",
                "no customer name": "without a customer name", "no customer code": "without a customer code"}
        detail = ", ".join(f"{n} {said.get(reason, reason)}" for reason, n in why.items())
        more = " (the first 50 are listed)" if skipped > SKIPPED_SHOWN else ""
        warnings.append(f"{skipped} row(s) skipped: {detail}{more}")
    return MappedResult(rows, headers, resolved, warnings, missing, skipped, skipped_rows, kept_index)
