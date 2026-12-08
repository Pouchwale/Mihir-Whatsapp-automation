"""Columns the owner adds to either data set, beyond the ones the bot knows by name.

A PPC table or a SAP export carries whatever the business needs - a delivery date, a quantity, a
sales person - and none of it should need a code change to read. Each added column is stored as
{key, label, header}:

  * key    - the name a workflow uses ({delivery_date}). Made once from the label and then kept, so
             renaming the label never breaks a workflow that already reads it.
  * label  - what the dashboard calls it.
  * header - the column in the owner's table it comes from.

Pure on purpose: config.py validates saved values with it, and config is imported by everything.
"""
from __future__ import annotations

import json
import re

# The bot's own field names, and the names its workflows already use for other things. An added
# column may not take one of these, or {so_no} would silently mean two different values.
STANDARD_FIELDS = ("so_no", "po_no", "fg_item_code", "fg_description", "customer_name", "customer_code",
                   "connection_status", "real_status")
RESERVED = frozenset(STANDARD_FIELDS) | {"phone", "contact", "id", "extra", "count", "list", "value", "status",
                                         "so", "po", "items", "name", "language"}

CUSTOM_MAX = 20
LABEL_MAX = 60
KEY_MAX = 40
VALUE_MAX = 255  # one cell of one row
# A customer's rows are merged, so one added column can hold every row's value ("SO No" on an export
# with one row per order). That list is never cut in the middle of a value; this is only a ceiling to
# stop a broken file filling the database.
MERGED_MAX = 20000
_KEY = re.compile(r"^[a-z][a-z0-9_]*$")


class ColumnError(ValueError):
    """A column the owner added that cannot be saved, in a sentence they can act on."""


def slug(label: str) -> str:
    """"Delivery Date (planned)" -> "delivery_date_planned". Empty for a label with no latin letters
    or digits at all; the caller numbers those instead."""
    s = re.sub(r"[^a-z0-9]+", "_", str(label or "").casefold()).strip("_")[:KEY_MAX].strip("_")
    return s if s and s[0].isalpha() else (f"col_{s}"[:KEY_MAX] if s else "")


def clean_custom(value, *, strict: bool = True) -> list[dict]:
    """The added columns, checked. `strict=False` (reading .env at boot) drops a bad entry instead of
    refusing the lot - a typo in a setting should never be a service that does not start."""
    if value is None or value == "":
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            if strict:
                raise ColumnError("The added columns could not be read. Remove them and add them again.") from None
            return []
    if not isinstance(value, list):
        if strict:
            raise ColumnError("The added columns must be a list.")
        return []
    if strict and len(value) > CUSTOM_MAX:
        raise ColumnError(f"You can add up to {CUSTOM_MAX} columns of your own; that is {len(value)}.")

    out: list[dict] = []
    keys: set[str] = set()
    labels: set[str] = set()
    for n, item in enumerate(value[:CUSTOM_MAX], start=1):
        if not isinstance(item, dict):
            if strict:
                raise ColumnError("An added column is missing its name and its column.")
            continue
        label = " ".join(str(item.get("label") or "").split())[:LABEL_MAX]
        header = str(item.get("header") or "").strip()
        problem = ""
        if not label:
            problem = "Give every column you add a name - it is what you will pick in a workflow."
        elif not header:
            problem = f"Choose which column in your table “{label}” comes from, or remove it."
        elif label.casefold() in labels:
            problem = f"Two added columns are both called “{label}”. Give them names you can tell apart."
        if problem:
            if strict:
                raise ColumnError(problem)
            continue
        labels.add(label.casefold())

        key = str(item.get("key") or "")
        if not (_KEY.match(key) and len(key) <= KEY_MAX) or key in RESERVED or key in keys:
            base = slug(label) or f"column_{n}"
            key, i = base, 2
            while key in RESERVED or key in keys:
                key = f"{base[:KEY_MAX - 3]}_{i}"
                i += 1
        keys.add(key)
        out.append({"key": key, "label": label, "header": header})
    return out


def keys_of(columns: list[dict]) -> tuple[str, ...]:
    return tuple(c["key"] for c in columns or [] if isinstance(c, dict) and c.get("key"))


def read_extra(raw: str | None, allowed: tuple[str, ...]) -> dict[str, str]:
    """Stored added-column values, cut down to the columns that are still configured - a column the
    owner removed stops being readable at once, without waiting for the next import."""
    if not raw or not allowed:
        return {}
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: str(data.get(k) or "")[:MERGED_MAX] for k in allowed}
