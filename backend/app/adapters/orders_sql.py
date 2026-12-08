"""Direct SQL source when the 'API' is really a database query (MySQL / MSSQL / Postgres)."""
from __future__ import annotations

import asyncio
import csv
import io

from sqlalchemy import create_engine, text

from .orders_base import FetchResult


class SqlSource:
    def __init__(self, settings) -> None:
        self.settings = settings

    def describe(self) -> str:
        url = self.settings.orders_sql_url
        safe = url.split("@")[-1] if "@" in url else url
        return f"sql {safe}"

    def _run(self) -> list[dict]:
        s = self.settings
        if not s.orders_sql_url or not s.orders_sql_query:
            raise RuntimeError("ORDERS_SQL_URL / ORDERS_SQL_QUERY not set")
        engine = create_engine(s.orders_sql_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                res = conn.execute(text(s.orders_sql_query))
                cols = list(res.keys())
                return [dict(zip(cols, row)) for row in res.fetchall()]
        finally:
            engine.dispose()

    async def fetch(self) -> FetchResult:
        rows = await asyncio.to_thread(self._run)
        return FetchResult(rows, f"{self.describe()} ({len(rows)} rows)", raw=_as_csv(rows), suffix="csv")


def _as_csv(rows: list[dict]) -> bytes:
    """A query answers with rows, not a file, so the backup is written as CSV - openable anywhere."""
    if not rows:
        return b""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0]), extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow({k: ("" if v is None else v) for k, v in r.items()})
    return buf.getvalue().encode("utf-8-sig")  # the BOM keeps Excel happy with Gujarati / Hindi
