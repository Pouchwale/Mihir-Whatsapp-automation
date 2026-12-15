"""HTTP source: endpoint + API key, body is a table in any format."""
from __future__ import annotations

import asyncio
import json
import re

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from ..services import share_links, url_guard
from .orders_base import FetchResult, matched_columns
from .parsers import detect_format, parse_explained


class OrdersApiError(Exception):
    pass


PLACEHOLDER = re.compile(r"=(REPORT_ID|YOUR_[A-Z_]+|<[^>]*>|\{[^}]*\})(&|$)")


MAX_PAGES = 200  # 200 pages of 500 rows; the site allows 120 calls a minute


def _paged(body: bytes) -> tuple[dict, list] | None:
    """The JSON page and its rows, when the answer is a paged {"rows": [...], "nextOffset": ...}."""
    try:
        doc = json.loads(body)
    except (ValueError, UnicodeDecodeError):
        return None
    if isinstance(doc, dict) and "nextOffset" in doc and isinstance(doc.get("rows"), list):
        return doc, list(doc["rows"])
    return None


def urls(value: str | None) -> list[str]:
    """Every endpoint in the URL box, one per line: several reports (pouches, labels & sleeves) are read
    one after the other and their rows joined into one table."""
    return [u for u in re.split(r"\s+", value or "") if u]


def source_name(address: str) -> str:
    """A short name for one URL: its reportId (bom-pouch-open), else the last part of its path."""
    try:
        u = httpx.URL(address)
    except Exception:  # noqa: BLE001
        return address[:80]
    for k in ("reportId", "report", "id", "name"):
        if u.params.get(k):
            return u.params[k][:80]
    tail = [p for p in u.path.split("/") if p]
    return (tail[-1] if tail else u.host or address)[:80]


def clean_key(key: str | None, name: str | None = "") -> str:
    """The key as pasted can carry extras copied from an example: spaces or a line break, quotes, or a
    leading "Bearer " / "X-API-Key:". The server wants only the key itself."""
    k = (key or "").strip().strip("\"'").strip()
    for label in ("bearer ", "authorization:", f"{(name or '').strip().lower()}:", "x-api-key:"):
        if label != ":" and k.lower().startswith(label):
            k = k[len(label):].strip().strip("\"'").strip()
    if k.lower().startswith("bearer "):
        k = k[7:].strip()
    return k


class HttpSource:
    def __init__(self, settings) -> None:
        self.settings = settings

    def describe(self) -> str:
        addresses = urls(self.settings.orders_api_url)
        if len(addresses) > 1:  # several reports: their names, not every full URL (a run keeps 255 characters)
            return f"http {self.settings.orders_api_method} {len(addresses)} URLs: " + ", ".join(source_name(a) for a in addresses)
        return f"http {self.settings.orders_api_method} {addresses[0] if addresses else ''}"

    def _key(self) -> str:
        return clean_key(self.settings.orders_api_key, self.settings.orders_api_key_name)

    def _auth(self) -> tuple[dict, dict]:
        s = self.settings
        headers: dict[str, str] = {"Accept": "application/json, text/csv, text/html, */*"}
        params: dict[str, str] = {}
        key = self._key()
        if key:
            if s.orders_api_key_in == "bearer":
                headers["Authorization"] = f"Bearer {key}"
            elif s.orders_api_key_in == "query":
                params[s.orders_api_key_name or "apikey"] = key
            else:
                headers[(s.orders_api_key_name or "X-API-Key").strip()] = key
        return headers, params

    def _refused_hint(self, status: int) -> str:
        """Plain words for a 401/403, without ever showing the key itself."""
        s = self.settings
        key = self._key()
        if not key:
            return " - no API key is saved, so none was sent."
        where = {"bearer": "as Authorization: Bearer", "query": f"in the URL as {s.orders_api_key_name or 'apikey'}"}.get(
            s.orders_api_key_in, f"in the header {(s.orders_api_key_name or 'X-API-Key').strip()}")
        return (f" - the bot sent a {len(key)}-character key ending {key[-4:]} {where}, and the server refused it."
                " Check the key is still active, was copied in full when it was created, and was made on the"
                " same site as this URL (a key made in a test/preview copy does not work on the published one).")

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8), retry=retry_if_exception_type(OrdersApiError), reraise=True)
    async def _download(self, address: str | None = None, offset: int | None = None) -> tuple[bytes, str | None]:
        s = self.settings
        if address is None:
            address = (urls(s.orders_api_url) or [""])[0]
        if not address:
            raise RuntimeError("ORDERS_API_URL is empty")
        headers, params = self._auth()
        body_arg: dict = {}
        if s.orders_api_method == "POST" and s.orders_api_body:
            try:
                body_arg = {"json": json.loads(s.orders_api_body)}
            except ValueError:
                body_arg = {"content": s.orders_api_body}
        # A Dropbox / Drive / OneDrive share link answers with a preview page; turn it into the
        # direct-download form, exactly as the customer list does.
        blocked = share_links.refuse(address)
        if blocked:
            raise RuntimeError(blocked)
        link, _note = share_links.direct(address)
        # Merge the key into the URL rather than passing params=: httpx replaces a URL's whole query
        # string with params, so ".../orders?company=pouchwale&page=1" would lose both and the API
        # would answer a different question than the one on the page.
        url = httpx.URL(link)
        if params:
            url = url.copy_merge_params(params)
        if offset is not None:
            url = url.copy_set_param("offset", str(offset))
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True, event_hooks=url_guard.HOOKS) as client:
                r = await client.request(s.orders_api_method, url, headers=headers, **body_arg)
        except httpx.HTTPError as e:
            raise OrdersApiError(str(e)) from e
        if r.status_code >= 500 or r.status_code == 429:
            raise OrdersApiError(f"orders api {r.status_code}")
        if r.status_code >= 400:
            hint = self._refused_hint(r.status_code) if r.status_code in (401, 403) else ""
            if PLACEHOLDER.search(address):
                hint += " The URL still holds a placeholder (like REPORT_ID) - put the real value in."
            raise RuntimeError(f"orders api {r.status_code}: {r.text[:300]}{hint}")
        if share_links.is_share_link(link) and share_links.looks_like_a_web_page(r.content, r.headers.get("content-type")):
            raise RuntimeError(share_links.page_instead_of_file(link))
        return r.content, r.headers.get("content-type")

    async def _download_all(self, address: str | None = None) -> tuple[bytes, str | None]:
        """Reads every page when a JSON answer says there is more ({"rows": [...], "nextOffset": 500}).
        Any other answer is returned exactly as it came."""
        body, ctype = await self._download(address)
        page = _paged(body)
        if page is None:
            return body, ctype
        doc, rows = page
        seen: set[int] = set()
        # A page that cannot be read ends the load with an error, never with the rows so far: a half
        # order table would tell customers their orders are gone, and let an older archived copy of a
        # line win (see order_refresh.drop_older_copies) - which auto-updates would then send.
        while (nxt := doc.get("nextOffset")) is not None:
            try:
                nxt = int(nxt)
            except (TypeError, ValueError):
                raise RuntimeError(f"the report gave a next page we cannot read ({str(nxt)[:40]!r})") from None
            if nxt in seen:
                raise RuntimeError(f"the report sent page {nxt} twice - it would never end")
            if len(seen) >= MAX_PAGES:
                raise RuntimeError(f"the report has more than {MAX_PAGES} pages; only part of it could be read")
            seen.add(nxt)
            more, _ = await self._download(address, offset=nxt)
            nextpage = _paged(more)
            if nextpage is None:
                raise RuntimeError(f"page {len(seen) + 1} of the report was not the usual JSON "
                                   f"(it began: {more[:80]!r})")
            doc, extra = nextpage
            if not extra:
                break  # an empty last page is how some reports say "that was all"
            rows.extend(extra)
        if not seen:
            return body, ctype
        whole = {**json.loads(body), "rows": rows, "nextOffset": None, "pages": len(seen) + 1}
        return json.dumps(whole).encode("utf-8"), "application/json"

    async def _read(self, address: str) -> tuple[list[dict], bytes, str]:
        body, ctype = await self._download_all(address)
        fmt = self.settings.orders_format
        if fmt == "auto":
            fmt = detect_format(ctype, address, body)
        rows = await asyncio.to_thread(parse_explained, body, fmt, self.settings.orders_sheet or None,
                                       self.settings.orders_format == "auto", ctype, matched_columns(self.settings))
        return rows, body, fmt

    async def fetch(self) -> FetchResult:
        addresses = urls(self.settings.orders_api_url)
        if len(addresses) <= 1:
            address = addresses[0] if addresses else ""
            rows, body, fmt = await self._read(address)
            return FetchResult(rows, f"{self.describe()} ({fmt}, {len(body)} bytes)", raw=body, suffix=fmt,
                               sources=[{"name": source_name(address), "url": address, "rows": len(rows)}])
        # Several reports: one table. A failing report fails the whole load, so the last good orders
        # stay in place rather than half of them vanishing.
        rows: list[dict] = []
        parts: list[str] = []
        sources: list[dict] = []
        size = 0
        for n, address in enumerate(addresses, 1):
            try:
                got, body, fmt = await self._read(address)
            except Exception as e:  # noqa: BLE001
                raise RuntimeError(f"URL {n} of {len(addresses)}: {e}") from e
            rows.extend(got)
            sources.append({"name": source_name(address), "url": address, "rows": len(got)})
            size += len(body)
            parts.append(f"{len(got)} rows")
        raw = json.dumps({"rows": rows}, default=str).encode("utf-8")
        desc = f"http {self.settings.orders_api_method} {len(addresses)} URLs ({' + '.join(parts)}, {size} bytes)"
        return FetchResult(rows, desc, raw=raw, suffix="json", sources=sources)
