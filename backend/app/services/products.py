"""Which kinds of product the bot shares with customers: pouches, labels & sleeves, or both.

The kind is read from the report each row came from ("bom-pouch-open" is a pouch report,
"bom-label-sleeve-archived" a labels & sleeves one). A row from a report whose name says neither is
always shared, so a single-file source or a new report is never silently dropped.

Rows of a kind that is switched off are not loaded into the order cache at all, so no path that
answers customers - the order-status bot, auto-updates, a workflow's data step - can send them.
"""
from __future__ import annotations

KINDS: dict[str, str] = {"pouch": "Pouches", "label_sleeve": "Labels & sleeves"}


def kind_of(source_name: str | None) -> str:
    n = (source_name or "").lower()
    if "pouch" in n:
        return "pouch"
    if "label" in n or "sleeve" in n:
        return "label_sleeve"
    return ""


def parse(value: str | None) -> set[str]:
    return {p.strip() for p in str(value or "").split(",") if p.strip()}


def keep_shared(rows: list, names: list[str], per_source: list[dict], skip: set[str]) -> tuple[list, list[str]]:
    """Drop the rows of switched-off kinds; per report, count them as "not_shared" instead of "kept"."""
    for s in per_source:
        s["kind"] = kind_of(s.get("name"))
        s["not_shared"] = 0
    if not skip:
        return rows, names
    kept, kept_names, dropped = [], [], {}
    for r, n in zip(rows, names):
        if kind_of(n) in skip:
            dropped[n] = dropped.get(n, 0) + 1
            continue
        kept.append(r)
        kept_names.append(n)
    for s in per_source:
        s["not_shared"] = dropped.get(s.get("name") or "", 0)
        s["kept"] = max(0, int(s.get("kept") or 0) - s["not_shared"])
        if s["not_shared"]:
            s["so"] = 0 if not s["kept"] else s.get("so", 0)
    return kept, kept_names


def note(skip: set[str]) -> str:
    off = [KINDS[k] for k in KINDS if k in skip]
    return f"Not shared with customers: {', '.join(off)} (switched off on Data sources)" if off else ""
