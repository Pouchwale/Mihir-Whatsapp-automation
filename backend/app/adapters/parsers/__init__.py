"""Table parsers: any of JSON / CSV / XLSX / HTML -> list[dict] keyed by header."""
from __future__ import annotations

from . import csv_table, excel_table, html_table, json_table

FORMATS = ("json", "csv", "xlsx", "html")
# .xlsm (macro-enabled) and the template forms are the same zip inside as .xlsx; openpyxl reads them all.
EXCEL_EXTS = (".xlsx", ".xlsm", ".xltx", ".xltm", ".xls")


def detect_format(content_type: str | None, name: str | None, body: bytes) -> str:
    ct = (content_type or "").lower()
    if "json" in ct:
        return "json"
    if "spreadsheetml" in ct or "ms-excel" in ct or "octet-stream" in ct and (name or "").lower().split("?")[0].endswith(EXCEL_EXTS):
        return "xlsx"
    if "csv" in ct or "tab-separated" in ct:
        return "csv"
    if "html" in ct:
        return "html"
    n = (name or "").lower().split("?")[0]
    if n.endswith(EXCEL_EXTS):
        return "xlsx"
    for ext, fmt in ((".json", "json"), (".csv", "csv"), (".tsv", "csv"), (".html", "html"), (".htm", "html")):
        if n.endswith(ext):
            return fmt
    # A UTF-8 byte-order mark (Windows / .NET APIs like to send one) is invisible but is not
    # whitespace, so without this a JSON body behind it looked like CSV.
    head = body[:2048].removeprefix(b"\xef\xbb\xbf").lstrip()
    if head.startswith(b"PK"):
        return "xlsx"
    if head.startswith(b"\xd0\xcf\x11\xe0"):  # legacy .xls OLE header
        return "xlsx"
    if head[:1] in (b"{", b"["):
        return "json"
    low = head.lower()
    if b"<table" in low or b"<html" in low or b"<!doctype" in low:
        return "html"
    return "csv"


_NAMES = {"json": "JSON", "csv": "CSV", "xlsx": "Excel", "html": "an HTML table"}


def parse_explained(body: bytes, fmt: str, sheet: str | None = None, detected: bool = False,
                    content_type: str | None = None, wanted: list[str] | None = None) -> list[dict]:
    """parse(), but a body that is not what it was taken for says so in words - "Extra data: line 1
    column 8" tells the owner nothing about what to change."""
    try:
        return parse(body, fmt, sheet, wanted)
    except Exception as e:  # noqa: BLE001 - every parser has its own exception types
        how = "was detected as" if detected else "is set to"
        seen = f" (the server said it is {content_type.split(';')[0]})" if content_type else ""
        start = body[:60].decode("utf-8", "replace").strip().replace("\n", " ")
        fix = "choose the right one under File format" if detected else "choose Detect automatically or the right one under File format"
        raise ValueError(f"The response could not be read: it {how} {_NAMES.get(fmt, fmt)}{seen}, but reading it "
                         f"failed ({e}). It starts with: {start!r}. If the format is wrong, {fix}.") from e


def parse(body: bytes, fmt: str, sheet: str | None = None, wanted: list[str] | None = None) -> list[dict]:
    """`wanted` are the column names matched on the Data sources page. Only the HTML reader needs them:
    a report page can hold several tables, and the headings say which one the data is in."""
    if fmt == "json":
        return json_table.parse(body)
    if fmt == "csv":
        return csv_table.parse(body)
    if fmt == "xlsx":
        return excel_table.parse(body, sheet=sheet)
    if fmt == "html":
        return html_table.parse(body, wanted=wanted)
    raise ValueError(f"unsupported format {fmt}")
