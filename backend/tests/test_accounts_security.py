"""Accounts, sign-in codes, lockout, step-up approvals, the bot switch, alert emails, the activity log,
automatic import recovery, live WATI status and database backups.

Everything here creates accounts, so the module removes them again at the end: the rest of the suite
signs in with the setup admin key, which only works while no account exists.
"""
from __future__ import annotations

import json
from datetime import timedelta

import pytest
import pytest_asyncio
import respx
from httpx import ASGITransport, AsyncClient, Response
from sqlalchemy import delete, select, update

from app.config import apply_overrides, get_settings, overrides
from app.db import session_scope
from app.main import app
from app.models import (ActivityLog, AgentHandover, AlertRecipient, AuthSession, EmailLog, MessageLog,
                        OtpChallenge, SyncRun, TeamMember, User, WatiStatusEvent, utcnow)
from app.security import forget_user_cache
from app.services import activity, auth, bot_mode, db_backup, gdrive, mailer, recovery, wati_status
from app.services.wati import wati

ADMIN_KEY = "test-admin"
OWNER_PW = "Owner-pass-2026!"
BREVO = "https://api.brevo.com/v3/smtp/email"


def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def _wipe_people():
    async with session_scope() as db:
        for t in (AuthSession, OtpChallenge, User, AlertRecipient):
            await db.execute(delete(t))
        await db.execute(delete(TeamMember).where(TeamMember.note == "dashboard employee"))
        await db.execute(delete(AgentHandover))
    forget_user_cache()


@pytest_asyncio.fixture(scope="module", autouse=True, loop_scope="session")
async def _people():
    saved = overrides()
    await _wipe_people()
    # email through Brevo (mocked per test) so alerts and codes can be observed
    apply_overrides({**saved, "mail_provider": "brevo", "mail_from": "bot@pouchwale.com", "mail_api_key": "test-key",
                     "workflow_test_numbers": "916666666666"})
    yield
    await mailer.drain()
    apply_overrides(saved)
    await _wipe_people()
    bot_mode._reset_for_tests()


async def _recipient(email: str, topics: list[str]):
    async with session_scope() as db:
        db.add(AlertRecipient(email=email, topics=json.dumps(topics)))


async def _setup_owner(c: AsyncClient) -> str:
    r = await c.post("/admin/api/auth/setup", json={"admin_key": ADMIN_KEY, "name": "Mihir Owner", "username": "mihir",
                                                     "phone": "9876500001", "email": "owner@pouchwale.com",
                                                     "password": OWNER_PW})
    assert r.status_code == 200, r.text
    return r.json()["token"]


async def _owner_token(c: AsyncClient, mock) -> str:
    """Sign in as the owner the normal way: password, then the code that was emailed."""
    r = await c.post("/admin/api/auth/login", json={"login": "9876500001", "password": OWNER_PW, "device_id": "dev-1"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["otp_required"] and "@" in body["sent_to"]
    code = _last_code(mock)
    r = await c.post("/admin/api/auth/otp", json={"challenge_id": body["challenge_id"], "code": code, "device_id": "dev-1"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


def _last_code(mock) -> str:
    for call in reversed(mock.calls):
        sent = json.loads(call.request.content)
        if sent["subject"].startswith("Your sign-in code: "):
            return sent["subject"].rsplit(" ", 1)[-1]
    raise AssertionError("no code was emailed")


def _h(token: str, **extra) -> dict:
    return {"Authorization": f"Bearer {token}", **extra}


async def _approve(c, token: str, action: str, mock) -> str:
    r = await c.post("/admin/api/auth/stepup/start", headers=_h(token), json={"action": action, "password": OWNER_PW})
    assert r.status_code == 200, r.text
    cid = r.json()["challenge_id"]
    r = await c.post("/admin/api/auth/stepup/finish", headers=_h(token),
                     json={"action": action, "challenge_id": cid, "code": _last_code(mock)})
    assert r.status_code == 200, r.text
    return r.json()["stepup_token"]


# ---------------------------------------------------------------- the whole sign-in story
async def test_setup_signin_roles_lockout_and_stepup():
    async with client() as c, respx.mock(assert_all_called=False) as mock:
        mock.post(BREVO).mock(return_value=Response(201, json={"messageId": "x"}))
        await _recipient("security@pouchwale.com", ["security", "bot_mode"])

        # 1. before any account: the setup page, and the admin key still opens the API
        assert (await c.get("/admin/api/auth/state")).json()["needs_setup"] is True
        assert (await c.get("/admin/api/overview", headers={"X-Admin-Key": ADMIN_KEY})).status_code == 200

        # 2. the owner is created with the admin key; from then on the key opens nothing
        bad = await c.post("/admin/api/auth/setup", json={"admin_key": "wrong", "name": "X", "username": "xx",
                                                           "phone": "9876500009", "email": "x@x.com", "password": OWNER_PW})
        assert bad.status_code == 401
        setup_token = await _setup_owner(c)
        assert (await c.get("/admin/api/overview", headers=_h(setup_token))).status_code == 200
        refused = await c.get("/admin/api/overview", headers={"X-Admin-Key": ADMIN_KEY})
        assert refused.status_code == 401 and "own account" in refused.json()["detail"]
        again = await c.post("/admin/api/auth/setup", json={"admin_key": ADMIN_KEY, "name": "Y", "username": "yy",
                                                             "phone": "9876500008", "email": "y@y.com", "password": OWNER_PW})
        assert again.status_code == 409

        # 3. an owner signs in with phone + password + a one-time code
        token = await _owner_token(c, mock)
        me = (await c.get("/admin/api/auth/me", headers=_h(token))).json()
        assert me["user"]["role"] == "owner"

        # 4. employees no longer get accounts here - they reply in WATI
        r = await c.post("/admin/api/users", headers=_h(token), json={"role": "agent", "name": "Riya Sales",
                                                                       "username": "riya", "password": "Start-pass-77x"})
        assert r.status_code == 400 and "WATI" in r.json()["detail"], r.text
        assert (await c.get("/agent/api/inbox", headers=_h(token))).status_code == 404

        # 5. an admin account needs the owner AND a password + code approval
        r = await c.post("/admin/api/users", headers=_h(token), json={"role": "admin", "name": "Second Admin",
                                                                       "username": "admin2", "phone": "9876500002",
                                                                       "email": "a2@pouchwale.com", "password": "Second-key-88x"})
        assert r.status_code == 428
        ok = await _approve(c, token, "change_admin", mock)
        r = await c.post("/admin/api/users", headers=_h(token, **{"X-Stepup-Token": ok}),
                         json={"role": "admin", "name": "Second Admin", "username": "admin2", "phone": "9876500002",
                               "email": "a2@pouchwale.com", "password": "Second-key-88x"})
        assert r.status_code == 200, r.text
        # an approval is good once
        r = await c.post("/admin/api/users", headers=_h(token, **{"X-Stepup-Token": ok}),
                         json={"role": "admin", "name": "Third", "username": "admin3", "phone": "9876500003",
                               "email": "a3@pouchwale.com", "password": "Third-key-88x"})
        assert r.status_code == 428

        # 6. five wrong passwords lock the account and email security
        for _ in range(5):
            r = await c.post("/admin/api/auth/login", json={"login": "admin2", "password": "nope-nope-nope"})
        assert r.status_code == 401
        r = await c.post("/admin/api/auth/login", json={"login": "admin2", "password": "Second-key-88x"})
        assert r.status_code == 423 and "locked" in r.json()["detail"]
        await mailer.drain()
        subjects = [json.loads(call.request.content)["subject"] for call in mock.calls]
        assert any("Account locked: Second Admin" in s for s in subjects)

        # 7. the owner unlocks; the admin can sign in again (password, then a code)
        people_now = (await c.get("/admin/api/users", headers=_h(token))).json()
        rid = next(u["id"] for u in people_now if u["username"] == "admin2")
        assert (await c.put(f"/admin/api/users/{rid}", headers=_h(token), json={"unlock": True})).status_code == 428
        ok = await _approve(c, token, "change_admin", mock)
        r = await c.put(f"/admin/api/users/{rid}", headers=_h(token, **{"X-Stepup-Token": ok}), json={"unlock": True})
        assert r.status_code == 200, r.text
        r = await c.post("/admin/api/auth/login", json={"login": "admin2", "password": "Second-key-88x"})
        assert r.status_code == 200 and r.json()["otp_required"] is True

        # 8. removing a person needs approval; they cannot sign in afterwards
        assert (await c.delete(f"/admin/api/users/{rid}", headers=_h(token))).status_code == 428
        ok = await _approve(c, token, "delete_user", mock)
        assert (await c.delete(f"/admin/api/users/{rid}", headers=_h(token, **{"X-Stepup-Token": ok}))).status_code == 200
        assert (await c.post("/admin/api/auth/login", json={"login": "admin2", "password": "Second-key-88x"})).status_code == 401

        # 9. a wrong code counts as a failed attempt too
        r = await c.post("/admin/api/auth/login", json={"login": "mihir", "password": OWNER_PW})
        cid = r.json()["challenge_id"]
        r = await c.post("/admin/api/auth/otp", json={"challenge_id": cid, "code": "000000"})
        assert r.status_code == 401

        # 10. everything above is in the activity log, the chain is intact, and no password is in it
        log = (await c.get("/admin/api/system/activity?limit=1000", headers=_h(token))).json()
        actions = {i["action"] for i in log["items"]}
        assert {"owner_created", "signed_in", "user_created", "account_locked", "user_removed", "action_approved",
                "sign_in_failed"} <= actions
        assert OWNER_PW not in json.dumps(log) and "Second-key-88x" not in json.dumps(log)
        assert (await c.get("/admin/api/system/activity/verify", headers=_h(token))).json()["ok"] is True
        exported = await c.get("/admin/api/system/activity/export.json", headers=_h(token))
        assert exported.status_code == 200 and exported.json()["count"] >= len(log["items"])
        csv = await c.get("/admin/api/system/activity/export.csv", headers=_h(token))
        assert csv.status_code == 200 and "account_locked" in csv.text


# ---------------------------------------------------------------- bot Live / Offline
async def test_offline_answers_only_test_numbers_and_needs_approval(clean_sessions):
    from app.routers.webhook import enqueue
    from app.jobs import queue_worker

    async with client() as c, respx.mock(assert_all_called=False) as mock:
        mock.post(BREVO).mock(return_value=Response(201, json={}))
        token = await _owner_token(c, mock)
        await _recipient("ops@pouchwale.com", ["bot_mode"])

        r = await c.post("/admin/api/system/bot", headers=_h(token), json={"mode": "offline"})
        assert r.status_code == 428
        ok = await _approve(c, token, "bot_offline", mock)
        r = await c.post("/admin/api/system/bot", headers=_h(token, **{"X-Stepup-Token": ok}),
                         json={"mode": "offline", "reason": "testing"})
        assert r.status_code == 200 and r.json()["mode"] == "offline"
        await mailer.drain()
        assert any("Bot switched OFFLINE" in json.loads(call.request.content)["subject"] for call in mock.calls)

        # a real customer: logged, not answered - only the one "our team will reply" note
        async with session_scope() as db:
            await enqueue(db, {"waId": "919167861236", "text": "hi", "id": "off-1"})
        item = await queue_worker._claim()
        await queue_worker._process(item)
        async with session_scope() as db:
            assert (await db.get(MessageLog, item.message_log_id)).outcome == "bot_offline"
        notes = [m for m in wati.outbox if m["phone"] == "919167861236" and not m.get("blocked")]
        assert len(notes) == 1 and "Our team will reply" in notes[0]["text"]
        # nothing can be sent to them by any path, either
        res = await wati.send_text("919167861236", "should not go")
        assert res.get("blocked") == "bot offline"
        # a test number still gets the full bot
        assert bot_mode.may_answer("916666666666") and bot_mode.may_send("916666666666")

        ok = await _approve(c, token, "bot_live", mock)
        r = await c.post("/admin/api/system/bot", headers=_h(token, **{"X-Stepup-Token": ok}), json={"mode": "live"})
        assert r.json()["mode"] == "live"


# ---------------------------------------------------------------- no employee sign-in
async def test_an_old_employee_account_cannot_sign_in_or_keep_a_session(clean_sessions):
    """Employees reply in the WATI dashboard. An employee account left over from before is refused at
    sign-in, and a session it already had stops working."""

    async with session_scope() as db:
        old = User(role="agent", username="olddesk", name="Old Desk", password_hash=auth.hash_password("Desk-pass-2026"),
                   active=True, must_change_password=False)
        db.add(old)
        await db.flush()
        token = "left-over-employee-session"
        db.add(AuthSession(token_hash=auth._sha(token), user_id=old.id, created_at=utcnow(), last_seen_at=utcnow(),
                           expires_at=utcnow() + timedelta(hours=8)))
    async with client() as c:
        r = await c.post("/admin/api/auth/login", json={"login": "olddesk", "password": "Desk-pass-2026"})
        assert r.status_code == 403 and "WATI" in r.json()["detail"]
        assert (await c.get("/admin/api/auth/me", headers=_h(token))).status_code == 401
        assert (await c.get("/agent/api/inbox", headers=_h(token))).status_code == 404
    async with session_scope() as db:
        await db.delete(await db.get(User, old.id))


# ---------------------------------------------------------------- alert emails choose their topics
async def test_each_address_gets_only_the_alerts_it_chose():
    from app.services import alerts

    await _recipient("data@pouchwale.com", ["data_failure"])
    await _recipient("guard@pouchwale.com", ["security"])
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(BREVO).mock(return_value=Response(201, json={}))
        await alerts.notify("Order data failed", "boom", topic="data_failure")
        await mailer.drain()
    to = [json.loads(c.request.content)["to"][0]["email"] for c in route.calls]
    assert "data@pouchwale.com" in to and "guard@pouchwale.com" not in to
    await activity.flush()
    async with session_scope() as db:
        assert await db.scalar(select(EmailLog).where(EmailLog.recipients == "data@pouchwale.com", EmailLog.ok.is_(True)))


# ---------------------------------------------------------------- automatic recovery of imports
async def test_failed_import_emails_at_once_retries_and_reports_recovery():
    await _recipient("fix@pouchwale.com", ["data_failure", "data_recovered"])
    failed = SyncRun(kind="orders", ok=False, error="orders api 503")
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(BREVO).mock(return_value=Response(201, json={}))
        await recovery.after("orders", failed)  # 1st failure: email now, retry planned
        st = recovery.status()["orders"]
        assert st["failing"] and st["retries_done"] == 1 and st["next_retry_at"]
        await recovery.after("orders", failed, "automatic retry")
        await recovery.after("orders", failed, "automatic retry")
        await recovery.after("orders", failed, "automatic retry")  # all 3 retries used
        assert recovery.status()["orders"]["gave_up"]
        ok = SyncRun(kind="orders", ok=True, accepted=10)
        await recovery.after("orders", ok, "schedule")
        await mailer.drain()
    subjects = [json.loads(c.request.content)["subject"] for c in route.calls
                if json.loads(c.request.content)["to"][0]["email"] == "fix@pouchwale.com"]
    assert any("FAILED: Order data" in s for s in subjects)
    assert any("STILL FAILING: Order data" in s for s in subjects)
    assert any("RECOVERED: Order data" in s for s in subjects)
    assert sum("FAILED: Order data" in s and "STILL" not in s for s in subjects) == 1  # not one per retry
    assert not recovery.status()["orders"]["failing"]


# ---------------------------------------------------------------- live WATI status
async def test_wati_status_goes_down_and_up_once_each():
    await _recipient("wa@pouchwale.com", ["wati_status"])
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(BREVO).mock(return_value=Response(201, json={}))
        await wati_status.note_ok("send")
        await wati_status.note_fail("send", "cannot reach WATI")
        assert wati_status.snapshot()["state"] in ("up", "simulated")  # one blip is not an outage
        await wati_status.note_fail("send", "cannot reach WATI")
        await wati_status.note_fail("send", "cannot reach WATI")
        await wati_status.note_ok("send")
        await mailer.drain()
    subjects = [json.loads(c.request.content)["subject"] for c in route.calls]
    assert sum("is DOWN" in s for s in subjects) == 1 and sum("back UP" in s for s in subjects) == 1
    await activity.flush()
    hist = await wati_status.history()
    assert [h["state"] for h in hist[:2]] == ["up", "down"]


# ---------------------------------------------------------------- backups
async def test_backup_round_trip_restores_data_but_never_the_activity_log():
    await activity.record("data", "before_backup_marker")
    await activity.flush()
    data, counts = await db_backup.dump()
    assert counts["customers"] > 0 and "auth_sessions" not in counts
    async with session_scope() as db:
        before_customers = len((await db.execute(select(__import__("app.models").models.Customer))).scalars().all())
        await db.execute(delete(__import__("app.models").models.Customer))
    await activity.record("data", "after_backup_marker")
    await activity.flush()
    result = await db_backup.restore(data)
    assert result["restored"]["customers"] == before_customers
    async with session_scope() as db:
        assert len((await db.execute(select(__import__("app.models").models.Customer))).scalars().all()) == before_customers
        actions = set((await db.execute(select(ActivityLog.action))).scalars())
    assert "after_backup_marker" in actions  # the trail was not rolled back
    assert (await activity.verify())["ok"]
    with pytest.raises(ValueError):
        db_backup.read_backup(b"not a backup")


async def test_backup_uploads_to_a_shared_drive_folder():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    pem = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    key = json.dumps({"client_email": "bot@proj.iam.gserviceaccount.com", "private_key": pem,
                      "token_uri": "https://oauth2.googleapis.com/token"})
    saved = overrides()
    apply_overrides({**saved, "gdrive_service_account": key, "gdrive_folder_id": "FOLDER1"})
    gdrive._token_cache["key"] = None
    try:
        with respx.mock(assert_all_called=False) as mock:
            mock.post(BREVO).mock(return_value=Response(201, json={}))
            mock.post("https://oauth2.googleapis.com/token").mock(return_value=Response(200, json={"access_token": "t"}))
            up = mock.post(url__startswith="https://www.googleapis.com/upload/drive/v3/files").mock(
                return_value=Response(200, json={"id": "F1", "name": "db.json.gz"}))
            mock.get(url__startswith="https://www.googleapis.com/drive/v3/files").mock(
                return_value=Response(200, json={"files": []}))
            row = await db_backup.run(trigger="test")
        assert row.ok, row.error
        assert up.called and dict(up.calls.last.request.url.params)["supportsAllDrives"] == "true"
        assert b'"parents": ["FOLDER1"]' in up.calls.last.request.content
    finally:
        apply_overrides(saved)
        gdrive._token_cache["key"] = None


# ---------------------------------------------------------------- headers
async def test_security_headers_on_the_dashboard_and_api():
    async with client() as c:
        r = await c.get("/admin/api/auth/state")
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert "server" not in {k.lower() for k in r.headers}
