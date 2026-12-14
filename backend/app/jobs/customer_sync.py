"""Customer sync: SAP B1 Excel -> normalize -> replace `customers`.

The Excel can come from a folder / network share, Dropbox, or an HTTPS link. Which one is used is
set in the dashboard (Imports -> Customer Excel) and stored in app_settings.
"""
from __future__ import annotations

import asyncio
import json

import httpx
import structlog
from sqlalchemy import delete, func, select

# _norm_header is shared on purpose: "Customer  Name" must match a header the same way here as it
# does for the order table, or the two pages would disagree about what counts as the same column.
from ..adapters.orders_base import _norm_header, cell_to_str
from ..columns import MERGED_MAX, VALUE_MAX
from ..adapters.parsers import excel_table
from ..config import get_settings
from ..db import session_scope
from ..models import Customer, SyncRun, utcnow
from ..services import alerts, backup, share_links, url_guard
from ..utils.phone import normalize_phone

log = structlog.get_logger(__name__)

_lock = asyncio.Lock()


# ---------------- fetching ----------------
def _download_dropbox(s) -> bytes:
    import dropbox

    dbx = dropbox.Dropbox(app_key=s.dropbox_app_key, app_secret=s.dropbox_app_secret, oauth2_refresh_token=s.dropbox_refresh_token)
    _, res = dbx.files_download(s.dropbox_file_path)
    return res.content


async def _download_url(s) -> tuple[bytes, str]:
    """Returns (bytes, what was done to the link). A share link from Dropbox, Google Drive, OneDrive or
    SharePoint is meant for a browser and answers with a preview PAGE; each has a direct-download form
    and share_links.direct() turns it into that, so a read-only link needs no app keys at all."""
    blocked = share_links.refuse(s.customers_url)
    if blocked:
        raise RuntimeError(blocked)
    url, note = share_links.direct(s.customers_url)
    headers: dict[str, str] = {}
    params: dict[str, str] = {}
    if s.customers_url_key:
        if s.customers_url_key_in == "bearer":
            headers["Authorization"] = f"Bearer {s.customers_url_key}"
        elif s.customers_url_key_in == "query":
            params[s.customers_url_key_name or "apikey"] = s.customers_url_key
        else:
            headers[s.customers_url_key_name or "X-API-Key"] = s.customers_url_key
    # Merge the key into the URL instead of passing params=: httpx REPLACES a URL's whole query
    # string with params, which would drop Dropbox's ?rlkey= (the link then refuses) and SharePoint's
    # ?download=1 - even when there is no key and params is empty.
    target = httpx.URL(url)
    if params:
        target = target.copy_merge_params(params)
    async with httpx.AsyncClient(timeout=120, follow_redirects=True, event_hooks=url_guard.HOOKS) as client:
        r = await client.get(target, headers=headers)
    if r.status_code >= 400:
        raise RuntimeError(f"download failed with {r.status_code}: {r.text[:200]}")
    if share_links.looks_like_a_web_page(r.content, r.headers.get("content-type")):
        raise RuntimeError(share_links.page_instead_of_file(url))
    return r.content, note


async def fetch_excel(s) -> tuple[bytes, str]:
    """Downloads the customer Excel from wherever it is configured. Returns (bytes, description)."""
    source = s.customers_source_effective
    if source == "dropbox":
        if not s.dropbox_configured:
            raise RuntimeError("Dropbox is selected but the app key / secret / refresh token are not all set")
        return await asyncio.to_thread(_download_dropbox, s), f"dropbox {s.dropbox_file_path}"
    if source == "url":
        if not s.customers_url:
            raise RuntimeError("A download link is selected but no URL is set")
        body, note = await _download_url(s)
        return body, f"link {s.customers_url.split('?')[0]}" + (f" ({note})" if note else "")
    path = s.resolve_path(s.customers_file_path)
    if not path.exists():
        raise RuntimeError(f"file not found: {path}")
    return await asyncio.to_thread(path.read_bytes), f"file {path}"


# ---------------- parsing ----------------
def _resolve(headers: list[str], s) -> tuple[dict[str, str], dict[str, str], list[str]]:
    """Which header holds the phone, the name, the customer code and each of the owner's own columns.

    The phone is the one column that cannot be left out - it is how the bot knows who is writing, and a
    customer without one is nobody it can answer. Everything else is optional. A column that is named
    but not in the file is a warning, so the import still happens and the owner is told what was
    ignored - except the column orders are matched on, whose absence means no customer sees an order."""
    normed = {_norm_header(h): h for h in headers}

    def find(wanted: str) -> str:
        if not wanted:
            return ""
        return wanted if wanted in headers else normed.get(_norm_header(wanted), "")

    wanted = {"contact": s.customers_col_contact, "name": s.customers_col_name, "code": s.customers_col_code,
              "so": s.customers_col_so}
    cols = {k: find(v) for k, v in wanted.items()}
    warnings: list[str] = []
    if not wanted["contact"]:
        raise ValueError("no WhatsApp number column is set. It is the one column the customer list cannot do "
                         "without - choose it under Match the columns.")
    if not cols["contact"]:
        raise ValueError(f"missing column(s): {wanted['contact']}. Headers seen: {headers}")
    for key, label in (("contact", "WhatsApp number"), ("name", "customer name"), ("code", "customer code"),
                       ("so", "SO number")):
        if wanted[key] and cols[key] and cols[key] != wanted[key]:
            warnings.append(f"column '{wanted[key]}' matched '{cols[key]}' case/space-insensitively")
        elif wanted[key] and not cols[key] and key != "contact":
            warnings.append(f"optional column '{wanted[key]}' ({label}) not found")
    link = "code" if s.orders_match_by == "code" else "name"
    if wanted[link] and not cols[link]:
        # Named, but not in the file: a typo, not a choice. Importing would leave every customer
        # unable to see an order, so keep the list that works and say which column is wrong.
        raise ValueError(f"missing column(s): {wanted[link]}. Headers seen: {headers}")
    if not cols[link]:
        warnings.append(f"no customer {'code' if link == 'code' else 'name'} column: orders are matched to customers by "
                        f"{'code' if link == 'code' else 'name'}, so no customer will see an order")

    added: dict[str, str] = {}
    for col in s.customers_custom_columns or []:
        got = find(col["header"])
        if got:
            added[col["key"]] = got
        else:
            warnings.append(f"your column '{col['label']}' ('{col['header']}') not found")
    return cols, added, warnings


SO_MAX = 5000  # every order a customer has is kept; this only stops a broken file filling the table


def _merge_extra(customer: Customer, values: dict[str, str]) -> None:
    """Rows of the same customer often differ in the owner's own columns (one row per order), so the
    column keeps every distinct value it saw rather than only the first row's."""
    have = json.loads(customer.extra or "{}")
    for key, value in values.items():
        if not value:
            continue
        seen = [p for p in str(have.get(key, "")).split(", ") if p]
        if value in seen:
            continue
        joined = ", ".join(seen + [value])
        if len(joined) > MERGED_MAX:
            continue  # full: keep what is there rather than cut a value in half
        have[key] = joined
    customer.extra = json.dumps(have, ensure_ascii=False) if have else None


def _add_so(customer: Customer, so_no: str) -> None:
    """Keep the SO numbers from a customer's rows, in the order the file lists them, without repeats."""
    have = json.loads(customer.so_numbers or "[]")
    so = so_no.strip()
    if so and so not in have and len(have) < SO_MAX:
        have.append(so)
        customer.so_numbers = json.dumps(have, ensure_ascii=False)


def parse_customers(body: bytes, s=None) -> tuple[list[Customer], list[dict], list[str], list[str]]:
    """Returns (accepted, rejected_rows, headers, warnings)."""
    s = s or get_settings()
    raw = excel_table.parse(body, sheet=s.customers_sheet or None)
    headers: list[str] = []
    for r in raw:
        for k in r:
            if k not in headers:
                headers.append(k)
    cols, added, warnings = _resolve(headers, s)
    by_code = s.orders_match_by == "code"
    accepted: list[Customer] = []
    rejected: list[dict] = []
    seen: dict[str, Customer] = {}  # phone -> the customer built so far, so repeated rows merge
    for i, r in enumerate(raw, start=2):  # Excel row number (1 = header)
        raw_contact = r.get(cols["contact"])
        name = r.get(cols["name"]) if cols["name"] else None
        code = r.get(cols["code"]) if cols["code"] else None
        name_s = None if name is None else str(name)  # EXACT, no strip
        if isinstance(code, float) and code.is_integer():
            code = int(code)
        code_s = None if code is None else (str(code).strip() or None)
        pr = normalize_phone(raw_contact)
        if not pr.ok:
            rejected.append({"row": i, "contact": str(raw_contact), "name": name_s, "code": code_s, "reason": f"invalid phone: {pr.reason}"})
            continue
        # The value orders are matched on, when the file has that column: a customer without it could
        # never be shown an order, and an empty value must never be what two records "share".
        if not by_code and cols["name"] and (not name_s or not name_s.strip()):
            rejected.append({"row": i, "contact": str(raw_contact), "name": name_s, "code": code_s, "reason": "empty customer name"})
            continue
        if by_code and cols["code"] and not code_s:
            rejected.append({"row": i, "contact": str(raw_contact), "name": name_s, "code": code_s, "reason": "empty customer code"})
            continue
        so_s = cell_to_str(r.get(cols["so"])) if cols["so"] else None
        first = seen.get(pr.phone)
        if first is not None:
            # The same number again. With an SO column that is normal - one row per order - and those
            # rows belong together. Under a DIFFERENT name it is a data problem, and merging them
            # would hand one company's orders to another, so the row is left out and reported.
            if (first.customer_name or "") != (name_s or ""):
                rejected.append({"row": i, "contact": str(raw_contact), "name": name_s, "code": code_s,
                                 "reason": f"same number as the row for '{first.customer_name}' but a different name"})
                continue
            if so_s:
                _add_so(first, so_s)
            _merge_extra(first, {k: (cell_to_str(r.get(h)) or "")[:VALUE_MAX] for k, h in added.items()})
            continue
        extra = {k: (cell_to_str(r.get(h)) or "")[:VALUE_MAX] for k, h in added.items()}
        extra = {k: v for k, v in extra.items() if v}
        customer = Customer(phone_e164=pr.phone, customer_code=(code_s or None) and code_s[:20],
                            customer_name=name_s or "", raw_contact=str(raw_contact),
                            extra=json.dumps(extra, ensure_ascii=False) if extra else None)
        if so_s:
            _add_so(customer, so_s)
        seen[pr.phone] = customer
        accepted.append(customer)
    if cols["so"]:
        orders = sum(len(json.loads(c.so_numbers or "[]")) for c in accepted)
        warnings.append(f"{orders} order number(s) across {len(accepted)} customer(s) - each customer is offered "
                        "only the SO numbers on their own rows")
    if rejected:
        # the same sentence the order table gives, so both pages report a skip the same way
        why: dict[str, int] = {}
        for row in rejected:
            reason = str(row["reason"]).split(" (")[0].split(":")[0]
            why[reason] = why.get(reason, 0) + 1
        warnings.append(f"{len(rejected)} row(s) skipped: "
                        + ", ".join(f"{n} with {reason}" for reason, n in why.items()))
    return accepted, rejected, headers, warnings


# ---------------- run ----------------
async def run(file_bytes: bytes | None = None, source_desc: str | None = None) -> SyncRun:
    s = get_settings()
    async with _lock:
        run_row = SyncRun(kind="customers", started_at=utcnow())
        try:
            if file_bytes is None:
                file_bytes, source_desc = await fetch_excel(s)
            run_row.source = source_desc
            accepted, rejected, headers, warnings = await asyncio.to_thread(parse_customers, file_bytes, s)
            run_row.total_rows = len(accepted) + len(rejected)
            run_row.accepted = len(accepted)
            run_row.rejected = len(rejected)
            run_row.rejected_rows = json.dumps(rejected, ensure_ascii=False)
            run_row.raw_headers = json.dumps(headers, ensure_ascii=False)
            run_row.warnings = json.dumps(warnings, ensure_ascii=False)
            if not accepted:
                raise ValueError("no valid customer rows; keeping existing customers table")
            async with session_scope() as db:
                # Test customers (Test data page) stay, unless the list now has a real customer on that number.
                await db.execute(delete(Customer).where(Customer.is_test.isnot(True)))
                tests = set((await db.execute(select(Customer.phone_e164).where(Customer.is_test.is_(True)))).scalars())
                replaced = tests & {c.phone_e164 for c in accepted}
                if replaced:
                    await db.execute(delete(Customer).where(Customer.phone_e164.in_(replaced)))
                    warnings.append(f"{len(replaced)} test customer(s) replaced by a real customer with the same number")
                    run_row.warnings = json.dumps(warnings, ensure_ascii=False)
                db.add_all(accepted)
                run_row.ok = True
                run_row.finished_at = utcnow()
                db.add(run_row)
            from ..services import db_backup  # off-site copy of the file, when it changed

            await db_backup.save_import("customers", file_bytes, ".xlsx")
            kept = backup.save("customers", file_bytes, ".xlsx")
            if kept is not None:
                run_row.backup_path = kept.path if kept.ok else None
                warnings.append(kept.as_note())
                run_row.warnings = json.dumps(warnings, ensure_ascii=False)
                async with session_scope() as db:
                    db.add(run_row)
                if not kept.ok:
                    await alerts.notify("Customers imported, but the backup was not saved", kept.error, level="warning", topic="backup")
            if rejected:
                await alerts.notify("Customer import: rejected rows", json.dumps(rejected, ensure_ascii=False)[:1500], level="warning", topic=None)
            log.info("customer_sync_done", accepted=len(accepted), rejected=len(rejected), source=source_desc)
        except Exception as e:  # noqa: BLE001
            run_row.ok = False
            run_row.error = str(e)
            run_row.finished_at = utcnow()
            async with session_scope() as db:
                db.add(run_row)
            log.error("customer_sync_failed", error=str(e))
            await alerts.notify("Customer sync failed", str(e), topic=None)  # emailed by services/recovery.py
        return run_row


async def test_connection(s) -> dict:
    """Download + parse without writing anything. Used by the Test button in the dashboard."""
    try:
        body, desc = await fetch_excel(s)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "source": "", "error": str(e), "headers": [], "sample": [], "accepted": 0, "rejected": 0, "rejected_rows": []}
    try:
        accepted, rejected, headers, warnings = await asyncio.to_thread(parse_customers, body, s)
    except Exception as e:  # noqa: BLE001
        # still show the headers we found, so the column names can be fixed
        try:
            raw = excel_table.parse(body, sheet=s.customers_sheet or None)
            headers = list(raw[0].keys()) if raw else []
        except Exception:  # noqa: BLE001
            headers = []
        return {"ok": False, "source": desc, "error": str(e), "headers": headers, "sample": [], "accepted": 0, "rejected": 0, "rejected_rows": []}
    return {
        "ok": True,
        "source": desc,
        "error": None,
        "headers": headers,
        "warnings": warnings,
        "accepted": len(accepted),
        "rejected": len(rejected),
        "rejected_rows": rejected[:20],
        "sample": [{"phone": c.phone_e164, "code": c.customer_code, "name": c.customer_name, "raw_contact": c.raw_contact,
                    "so_numbers": ", ".join(json.loads(c.so_numbers or "[]")),
                    "extra": {col["label"]: json.loads(c.extra or "{}").get(col["key"], "")
                              for col in s.customers_custom_columns or []}} for c in accepted[:5]],
    }


async def count() -> int:
    async with session_scope() as db:
        return (await db.scalar(select(func.count(Customer.phone_e164)))) or 0
