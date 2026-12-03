"""The dashboard route serves files from backend/app/static/admin - and nothing outside it.

`/admin/{path}` arrives URL-decoded, so `..%2f` becomes `../`. Before the fix, a request with no admin
key could walk out of the dashboard folder and download backend/.env (WATI token, admin key, webhook
secret). These requests must get the dashboard page instead, never the file.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import STATIC_DIR, app

pytestmark = pytest.mark.skipif(not (STATIC_DIR / "index.html").exists(), reason="dashboard not built")

ESCAPES = [
    "/admin/..%2f..%2f..%2frequirements.txt",
    "/admin/..%5c..%5c..%5crequirements.txt",
    "/admin/%2e%2e%2f%2e%2e%2f%2e%2e%2frequirements.txt",
    "/admin/assets%2f..%2f..%2f..%2f..%2frequirements.txt",
    "/admin/..%2f..%2f..%2f.env.example",
    "/admin/..%2f..%2fmain.py",
]


@pytest.mark.parametrize("path", ESCAPES)
async def test_no_file_outside_the_dashboard_folder_is_served(path):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get(path)
    assert "fastapi==" not in r.text and "WATI_TOKEN" not in r.text and "FastAPI(" not in r.text
    if r.status_code == 200:  # the single-page app's own index.html is the only acceptable answer
        assert r.text == (STATIC_DIR / "index.html").read_text(encoding="utf-8")


async def test_the_dashboard_and_its_own_files_still_load():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        page = await c.get("/admin/")
        deep_link = await c.get("/admin/workflows/some-flow")
    assert page.status_code == 200 and "<div id=\"root\">" in page.text
    assert deep_link.status_code == 200 and deep_link.text == page.text
    asset = next((STATIC_DIR / "assets").glob("*.css"), None)
    if asset is not None:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
            r = await c.get(f"/admin/assets/{asset.name}")
        assert r.status_code == 200 and r.content == asset.read_bytes()
