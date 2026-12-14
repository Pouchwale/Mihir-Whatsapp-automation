"""Found by probing the live site (Dec 2026): what a hosted server must never do, even in dev mode."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import get_settings
from app.main import app
from app.services import auth


@pytest.mark.asyncio
async def test_a_sign_in_code_is_never_written_to_the_log_on_a_hosted_server(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "otp_channel", "email")
    monkeypatch.setattr(s, "mail_provider", "none")  # no email set up, like the live site was
    user = SimpleNamespace(username="owner", phone="", email="")
    assert await auth._deliver_code(user, "123456", "login") == "console"  # your own PC, dev mode
    monkeypatch.setenv("RENDER", "true")
    with pytest.raises(auth.AuthError) as e:
        await auth._deliver_code(user, "123456", "login")
    assert e.value.status == 503 and "123456" not in str(e.value)


@pytest.mark.asyncio
async def test_hosted_server_sends_hsts_and_unknown_admin_files_are_404(monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/admin/.env")
        assert r.status_code == 404
        r = await c.get("/admin/assets/index-OLDBUILD.js")
        assert r.status_code == 404
        r = await c.get("/admin/auto-updates")  # a dashboard page still loads the dashboard
        assert r.status_code in (200, 404) and (r.status_code == 404 or "<html" in r.text.lower())
        assert "strict-transport-security" not in r.headers  # local dev: no HSTS
        monkeypatch.setenv("RENDER", "true")
        r = await c.get("/health")
        assert r.headers.get("strict-transport-security", "").startswith("max-age=")


def test_api_docs_are_closed_on_a_hosted_server(monkeypatch):
    import importlib

    import app.main as main

    monkeypatch.setenv("RENDER", "true")
    try:
        fresh = importlib.reload(main)
        assert fresh.app.docs_url is None and fresh.app.openapi_url is None
    finally:
        monkeypatch.delenv("RENDER")
        importlib.reload(main)


@pytest.mark.asyncio
async def test_codes_go_to_every_otp_email_to_address(monkeypatch):
    from app.services import mailer

    s = get_settings()
    sent: list[tuple[str, str]] = []

    async def fake_send(to, subject, text, **k):
        sent.append((to, text))
        return "" if to != "down@pouchwale.com" else "mailbox down"

    monkeypatch.setattr(mailer, "send", fake_send)
    monkeypatch.setattr(mailer, "configured", lambda s=None: "")
    monkeypatch.setattr(s, "otp_channel", "email")
    monkeypatch.setattr(s, "otp_email_to", "ai@pouchwale.com, down@pouchwale.com;ai@pouchwale.com")
    user = SimpleNamespace(username="mihir", name="Mihir", phone="", email="own@example.com")
    assert auth.otp_emails() == ["ai@pouchwale.com", "down@pouchwale.com"]
    assert await auth._deliver_code(user, "654321", "login") == "email"  # one inbox reached is enough
    assert [t for t, _ in sent] == ["ai@pouchwale.com", "down@pouchwale.com"]  # not the person's own
    assert "for Mihir (mihir)" in sent[0][1] and "654321" in sent[0][1]

    sent.clear()
    monkeypatch.setattr(s, "otp_email_to", "")
    assert await auth._deliver_code(user, "654321", "login") == "email"
    assert [t for t, _ in sent] == ["own@example.com"]  # empty = each person's own email
