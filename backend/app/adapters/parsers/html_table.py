"""An HTML report page -> rows, the way a person reads it.

A PPC/ERP page is not a clean data file: the table is often wrapped in a layout table, has the report
name and the date in a row above the headings, pads cells with &nbsp;, breaks a line with <br>, and
shares the page with a navigation table that has more rows than the data does. All of that is normal,
and none of it should need the owner to edit anything - so the reader looks for the table that carries
the columns they matched, and for the row inside it that looks like the headings.

The one thing kept strict: a cell's text is not trimmed. The customer name is compared byte-for-byte
against the SAP list, so "Patel Agro Industries " (with its trailing space) has to survive.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Sequence

from lxml import html as lhtml

NBSP = " "
HEADER_LOOKAHEAD = 6  # a report title, a date line, a blank row - the headings are within a few rows


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace(NBSP, " ")).strip().casefold()


def _cell_text(el) -> str:
    """One cell's text. A <br> becomes a space (otherwise two lines glue into one word), &nbsp;
    becomes an ordinary space (it is padding, and it would never match the customer list), and the
    rest is left exactly as it is unless the page is pretty-printed."""
    for br in el.iter("br"):
        br.tail = "\n" + (br.tail or "")
    t = el.text_content().replace(NBSP, " ")
    if "\n" in t or "\r" in t or "\t" in t:
        return " ".join(t.split())
    return t


def _cells(tr) -> list:
    return tr.xpath("./td|./th")


def _rows_of(table) -> list:
    """The table's own rows - not the rows of a table nested inside it."""
    return table.xpath("./tr|./thead/tr|./tbody/tr|./tfoot/tr|./*[self::thead or self::tbody or self::tfoot]/tr")


def _widths(rows) -> list[int]:
    return [sum(_span(c) for c in _cells(r)) for r in rows]


def _span(cell) -> int:
    try:
        return max(1, min(int(cell.get("colspan") or 1), 50))
    except ValueError:
        return 1


def _header_index(rows, wanted: set[str]) -> int:
    """Which row holds the column names.

    First choice: the row that names the most columns the owner matched - that is the answer even when
    a title sits above it. Otherwise the first row as wide as the widest of the first few rows, which
    skips a one-cell title row without needing to know what it says.
    """
    look = rows[:HEADER_LOOKAHEAD]
    if wanted:
        scored = [(sum(1 for c in _cells(r) if _norm(_cell_text(c)) in wanted), -i, i) for i, r in enumerate(look)]
        best, _, index = max(scored)
        if best >= 2:
            return index
    widths = _widths(look) or [0]
    widest = max(widths)
    for i, w in enumerate(widths):
        if w == widest and w > 1:
            return i
    return 0


def _pick_table(tables, wanted: set[str]):
    """The table the data is in.

    A page can hold a navigation table with fifty rows and a data table with three, so the number of
    rows decides nothing on its own. A table that contains another table is a layout wrapper and is
    only used when there is nothing else.
    """
    best = None
    for t in tables:
        rows = _rows_of(t)
        if not rows:
            continue
        wraps = bool(t.xpath(".//table"))
        head = _cells(rows[_header_index(rows, wanted)])
        matched = sum(1 for c in head if _norm(_cell_text(c)) in wanted) if wanted else 0
        # matched columns first, then a real table over a wrapper, then size
        score = (matched, 0 if wraps else 1, len(rows), len(head))
        if best is None or score > best[0]:
            best = (score, t, rows)
    if best is None:
        return None, []
    return best[1], best[2]


def _header_names(cells) -> list[str]:
    """Column names, widened for colspan and made unique - two columns called "Customer Name" would
    otherwise silently become one, and the second one wins."""
    names: list[str] = []
    seen: Counter[str] = Counter()
    for cell in cells:
        raw = _cell_text(cell).strip() or f"column {len(names) + 1}"
        seen[raw.casefold()] += 1
        name = raw if seen[raw.casefold()] == 1 else f"{raw} ({seen[raw.casefold()]})"
        names.append(name)
        for extra in range(1, _span(cell)):
            names.append(f"{name} ({extra + 1})")
    return names


def parse(body: bytes, table_index: int | None = None, wanted: Sequence[str] | None = None) -> list[dict]:
    """Rows keyed by column name. `wanted` are the column names the owner matched on the Data sources
    page; given them, the right table and the right header row are found on a page full of both."""
    doc = lhtml.fromstring(body)
    tables = doc.xpath("//table")
    if not tables:
        raise ValueError("no <table> found in HTML")
    names = {_norm(str(w)) for w in (wanted or []) if str(w).strip()}
    if table_index is not None:
        table, rows = tables[table_index], _rows_of(tables[table_index])
    else:
        table, rows = _pick_table(tables, names)
    if table is None or not rows:
        return []

    start = _header_index(rows, names)
    header = _header_names(_cells(rows[start]))
    out: list[dict] = []
    for tr in rows[start + 1:]:
        cells = _cells(tr)
        if not cells:
            continue
        values: list[str | None] = []
        for cell in cells:
            values.append(_cell_text(cell))
            values.extend([None] * (_span(cell) - 1))  # a spanned cell fills its columns, once
        if not any(v and v.strip() for v in values):
            continue
        out.append({header[i]: (values[i] if i < len(values) else None) for i in range(len(header))})
    return out
