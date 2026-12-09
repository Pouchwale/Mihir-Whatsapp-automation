"""Keep only the order rows whose chosen column holds the ticked parts - e.g. Panels must include Front.

A value like "Front+Back+Gusset" is read as its parts (Front, Back, Gusset), so ticking Front keeps
"Front", "Front+Back", "Back+Front" and "Front+Back+Gusset", and leaves out "Back", "Gusset",
"Roll Form" and a blank cell. Capitals and spaces do not matter.

A blank cell can be kept instead (`keep_blank`): labels and sleeves have no Panels at all, so
"Panels include Front, or are blank" keeps front-panel pouches plus every label and sleeve.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

_SPLIT = re.compile(r"\s*[+,/&;|]\s*")
MAX_CHOICES = 25  # a column with more different parts than this is not offered as a filter


def parts(value) -> list[str]:
    """The parts of one cell, as written (first spelling wins), without blanks."""
    if value is None:
        return []
    return [p.strip() for p in _SPLIT.split(str(value)) if p.strip()]


def wanted_list(values) -> list[str]:
    """The ticked parts as saved ("Front, Back" or a list)."""
    if isinstance(values, (list, tuple)):
        items = values
    else:
        items = str(values or "").split(",")
    return [str(v).strip() for v in items if str(v).strip()]


def _header(rows: list[dict], column: str) -> str | None:
    want = column.strip().lower()
    for r in rows:  # every row: joined reports can have the column only in some of them
        for k in r:
            if str(k).strip().lower() == want:
                return k
    return None


@dataclass
class Filtered:
    rows: list[dict]
    on: bool = False
    column: str = ""
    wanted: list[str] = field(default_factory=list)
    mode: str = "any"
    keep_blank: bool = False
    kept_blank: int = 0
    kept: int = 0
    left_out: int = 0
    left_out_by_value: dict[str, int] = field(default_factory=dict)
    error: str | None = None

    def note(self) -> str:
        if not self.on:
            return ""
        rule = (" and " if self.mode == "all" else " or ").join(self.wanted)
        out = f"{self.kept} of {self.kept + self.left_out} rows kept - {self.column} must include {rule}"
        if self.keep_blank:
            out += f", or be blank ({self.kept_blank} blank kept)"
        if self.left_out_by_value:
            out += "; left out: " + ", ".join(f"{v} {n}" for v, n in self.left_out_by_value.items())
        return out

    def to_dict(self) -> dict:
        return {"on": self.on, "column": self.column, "wanted": self.wanted, "mode": self.mode,
                "keep_blank": self.keep_blank, "kept_blank": self.kept_blank, "kept": self.kept,
                "left_out": self.left_out, "left_out_by_value": self.left_out_by_value, "note": self.note(),
                "error": self.error}


def apply(rows: list[dict], column: str, values, mode: str = "any", keep_blank: bool = False) -> Filtered:
    """Rows to keep. Off (everything kept) when no column or nothing is ticked. With keep_blank a row
    whose cell is empty is kept too (an item that has no such detail, like a label without Panels)."""
    column = (column or "").strip()
    wanted = wanted_list(values)
    if not column or not wanted:
        return Filtered(rows=rows, kept=len(rows))
    key = _header(rows, column)
    if key is None and rows:
        return Filtered(rows=rows, on=True, column=column, wanted=wanted, mode=mode, keep_blank=keep_blank, kept=len(rows),
                        error=f"the row filter column '{column}' is not in the table - pick it again or switch the filter off")
    want = {w.lower() for w in wanted}
    kept: list[dict] = []
    left: Counter = Counter()
    blank = 0
    for r in rows:
        have = {p.lower() for p in parts(r.get(key))}
        ok = want <= have if mode == "all" else bool(want & have)
        if not have and keep_blank:
            ok = True
            blank += 1
        if ok:
            kept.append(r)
        else:
            cell = str(r.get(key) or "").strip()
            left[cell or "(blank)"] += 1
    return Filtered(rows=kept, on=True, column=key or column, wanted=wanted, mode=mode, keep_blank=keep_blank,
                    kept_blank=blank, kept=len(kept),
                    left_out=sum(left.values()), left_out_by_value=dict(left.most_common()))


def choices(rows: list[dict]) -> dict[str, dict]:
    """For each column with a handful of different parts: {"parts": the parts and how many rows hold
    each, "values": each whole value and its row count} - the tick boxes on the dashboard, and what
    it needs to show exactly which values a choice keeps."""
    if not rows:
        return {}
    out: dict[str, dict] = {}
    headers: list[str] = []
    for r in rows:
        for k in r:
            if k not in headers:
                headers.append(k)
    for h in headers:
        count: Counter = Counter()
        spelling: dict[str, str] = {}
        blank = 0
        too_many = False
        for r in rows:
            ps = parts(r.get(h))
            if not ps:
                blank += 1
            for p in {p.lower(): p for p in ps}.values():
                spelling.setdefault(p.lower(), p)
                count[p.lower()] += 1
            if len(count) > MAX_CHOICES:
                too_many = True
                break
        if too_many or not count or len(count) == len(rows):
            continue
        whole = Counter(str(r.get(h) or "").strip() for r in rows)
        found = [{"value": spelling[k], "rows": n} for k, n in count.most_common()]
        if blank:
            found.append({"value": "", "rows": blank})
        out[h] = {"parts": found, "values": [{"value": v, "rows": n} for v, n in whole.most_common(60)]}
    return out
