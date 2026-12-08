"""HTTP source: endpoint + API key, body is a table in any format."""
from __future__ import annotations

import asyncio
import json
import re

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from ..services import share_links
from .orders_base import FetchResult, matched_columns
from .parsers import detect_format, parse_explained


class OrdersApiError(Exception):
    pass


PLACEHOLDER = re.compile(r"=(REPORT_ID|YOUR_[A-Z_]+|<[^>]*>|\{[^}]*\})(&|$)")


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
        return f"http {self.settings.orders_api_method} {self.settings.orders_api_url}"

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
    async def _download(self) -> tuple[bytes, str | None]:
        s = self.settings
        if not s.orders_api_url:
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
        blocked = share_links.refuse(s.orders_api_url)
        if blocked:
            raise RuntimeError(blocked)
        link, _note = share_links.direct(s.orders_api_url)
        # Merge the key into the URL rather than passing params=: httpx replaces a URL's whole query
        # string with params, so ".../orders?company=pouchwale&page=1" would lose both and the API
        # would answer a different question than the one on the page.
        url = httpx.URL(link)
        if params:
            url = url.copy_merge_params(params)
        try:
            async with httpx.AsyncClient(timeout=120, follow_redirects=True) as client:
                r = await client.request(s.orders_api_method, url, headers=headers, **body_arg)
        except httpx.HTTPError as e:
            raise OrdersApiError(str(e)) from e
        if r.status_code >= 500 or r.status_code == 429:
            raise OrdersApiError(f"orders api {r.status_code}")
        if r.status_code >= 400:
            hint = self._refused_hint(r.status_code) if r.status_code in (401, 403) else ""
            if PLACEHOLDER.search(s.orders_api_url):
                hint += " The URL still holds a placeholder (like REPORT_ID) - put the real value in."
            raise RuntimeError(f"orders api {r.status_code}: {r.text[:300]}{hint}")
        if share_links.is_share_link(link) and share_links.looks_like_a_web_page(r.content, r.headers.get("content-type")):
            raise RuntimeError(share_links.page_instead_of_file(link))
        return r.content, r.headers.get("content-type")

    async def fetch(self) -> FetchResult:
        body, ctype = await self._download()
        fmt = self.settings.orders_format
        if fmt == "auto":
            fmt = detect_format(ctype, self.settings.orders_api_url, body)
        rows = await asyncio.to_thread(parse_explained, body, fmt, self.settings.orders_sheet or None,
                                       self.settings.orders_format == "auto", ctype, matched_columns(self.settings))
        return FetchResult(rows, f"{self.describe()} ({fmt}, {len(body)} bytes)", raw=body, suffix=fmt)
