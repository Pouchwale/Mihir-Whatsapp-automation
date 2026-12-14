"""Production guards: secrets kept out of logs, the real visitor address, an honest health check,
data-source limits and the nightly clean-up."""
from __future__ import annotations

import logging
from datetime import timedelta

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select

from app import security
from app.config import get_settings
from app.db import session_scope
from app.jobs import retention
from app.logging_setup import MaskSecrets
from app.main import app
from app.models import MessageLog, OtpChallenge, utcnow
from app.services import url_guard


def test_the_webhook_token_never_reaches_the_access_log():
    r = logging.LogRecord("uvicorn.access", 20, "", 0, '%s - "%s %s HTTP/%s" %d',
                          ("1.2.3.4", "POST", "/webhook/wati?token=s3cr3t&x=1", "1.1", 200), None)
    MaskSecrets().filter(r)
    assert "s3cr3t" not in r.getMessage() and "token=***&x=1" in r.getMessage()


def test_the_visitor_address_comes_from_the_edge_header():
    def req(headers):
        return type("R", (), {"headers": headers, "client": type("C", (), {"host": "6.6.6.6"})()})()
    assert security.client_ip(req({"cf-connecting-ip": "203.0.113.9"})) == "203.0.113.9"
    assert security.client_ip(req({"cf-connecting-ip": "not an ip"})) == "6.6.6.6"
    assert security.client_ip(req({})) == "6.6.6.6"


@pytest.mark.asyncio
async def test_health_says_little_and_fails_without_a_database(monkeypatch):
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/health")
        assert r.status_code == 200 and r.json()["db"] is True
        assert "version" not in r.json() and "orders_source" not in r.json()

        from app.routers import health
        real = health.status_payload

        async def down():
            got = await real()
            return {**got, "db": False, "status": "degraded"}
        monkeypatch.setattr(health, "status_payload", down)
        assert (await c.get("/health")).status_code == 503


@pytest.mark.asyncio
async def test_data_sources_cannot_reach_the_private_network(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "app_mode", "prod")
    with pytest.raises(url_guard.PrivateAddress):
        await url_guard._check(httpx.Request("GET", "http://169.254.169.254/latest/meta-data"))
    monkeypatch.setattr(s, "app_mode", "dev")
    await url_guard._check(httpx.Request("GET", "http://127.0.0.1:9/report.csv"))  # local runs may


@pytest.mark.asyncio
async def test_old_chat_logs_and_expired_codes_are_cleaned_up():
    old = utcnow() - timedelta(days=200)
    async with session_scope() as db:
        db.add(MessageLog(direction="in", msg_type="text", phone_e164="910000000001", text="old", created_at=old))
        db.add(MessageLog(direction="in", msg_type="text", phone_e164="910000000001", text="new"))
        db.add(OtpChallenge(id="retentiontest0001", user_id=1, code_hash="x", purpose="login", created_at=old, expires_at=old))
    gone = await retention.run()
    assert gone["messages"] >= 1 and gone["codes"] >= 1
    async with session_scope() as db:
        left = await db.scalar(select(func.count()).select_from(MessageLog).where(MessageLog.phone_e164 == "910000000001"))
    assert left == 1
