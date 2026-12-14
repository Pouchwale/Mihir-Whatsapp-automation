"""Security fixes from the Dec 2026 audit: what an admin (not the owner) may no longer do."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
import respx
from fastapi import HTTPException
from httpx import Response

from app.config import get_settings
from app.routers import connections
from app.services import settings_store as store
from app.services.wati import wati
from tests.test_workflow_runtime import BASE, live_wati  # noqa: F401 - fixture

ADMIN = SimpleNamespace(role="admin")
OWNER = SimpleNamespace(role="owner")


# data sources, files, backups, email and sign-in security: owner only (save and Test alike)
def test_an_admin_cannot_change_where_data_comes_from_or_goes_to():
    for values in ({"orders_api_url": "https://evil.example.com/x"},
                   {"orders_source": "file", "orders_file_path": "/etc/passwd.csv"},
                   {"backup_dir": "C:/somewhere"},
                   {"gdrive_folder_id": "someone-elses-folder"},
                   {"smtp_host": "mail.evil.example.com"},
                   {"login_max_attempts": 20},
                   {"orders_api_key": "a new key"}):
        with pytest.raises(HTTPException) as e:
            connections._owner_only(ADMIN, values)
        assert e.value.status_code == 403
        connections._owner_only(OWNER, values)  # the owner may
        connections._owner_only(None, values)  # first set-up with the admin key may


def test_an_admin_may_still_tune_columns_and_resend_unchanged_values():
    cur = store.current_values()
    connections._owner_only(ADMIN, {"orders_column_map": {"so_no": "SO"}, "order_refresh_minutes": 10,
                                    "orders_api_url": cur["orders_api_url"], "orders_source": cur["orders_source"],
                                    "orders_api_key": ""})  # blank secret = keep: not a change


# a saved key only ever goes to the address it was saved for
def test_test_button_does_not_send_the_saved_key_to_a_new_address(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "orders_api_url", "https://erp.example.com/orders")
    monkeypatch.setattr(s, "orders_api_key", "saved-secret")
    same = store.draft_settings({"orders_api_url": "https://erp.example.com/orders", "orders_api_key": ""})
    assert same.orders_api_key == "saved-secret"
    other = store.draft_settings({"orders_api_url": "https://evil.example.com/grab", "orders_api_key": ""})
    assert other.orders_api_key == ""
    typed = store.draft_settings({"orders_api_url": "https://new.example.com/x", "orders_api_key": "typed"})
    assert typed.orders_api_key == "typed"


# local file sources read data files only; backups never inside the app folder
def test_only_data_files_and_no_backups_in_the_app_folder():
    _, errors = store.validate({"orders_file_path": "/proc/self/environ"})
    assert "orders_file_path" in errors
    _, errors = store.validate({"customers_file_path": ".secret_key"})
    assert "customers_file_path" in errors
    _, errors = store.validate({"orders_file_path": "fixtures/orders_dummy.json", "customers_file_path": "C:/SAP/cust.xlsx"})
    assert "orders_file_path" not in errors and "customers_file_path" not in errors
    _, errors = store.validate({"backup_dir": "app/static/admin/assets"})
    assert "backup_dir" in errors


# sign-in codes never reach what every admin can read
@pytest.mark.asyncio
async def test_sign_in_codes_are_hidden_from_the_outbox_and_the_sent_email_list(monkeypatch):
    from app.services import mailer

    wati.outbox.clear()
    await wati.send_template_message("919876500001", "login_code", {"1": "482913"}, "admin-otp")
    assert "482913" not in str(list(wati.outbox))
    await wati.send_template_message("919876500001", "order_ready", {"1": "SO 45231"}, "auto")
    assert "SO 45231" in str(list(wati.outbox))  # ordinary templates still show their values

    logged = []
    monkeypatch.setattr(mailer, "configured", lambda s=None: "")

    async def deliver(s, to, subject, text):
        logged.append(("sent", subject))
    monkeypatch.setattr(mailer, "_deliver", deliver)
    from app.services import activity
    monkeypatch.setattr(activity, "submit_write", lambda fn: logged.append(("log", fn)))
    await mailer.send("owner@example.com", "Your sign-in code: 482913", "body", topic="security")
    assert logged[0] == ("sent", "Your sign-in code: 482913")  # the email itself still carries it
    closure = logged[1][1]
    assert "482913" not in str([c.cell_contents for c in closure.__closure__ or []])


# a file link is checked again at every redirect
async def test_a_file_link_that_redirects_inside_the_network_is_refused(live_wati, monkeypatch):  # noqa: F811
    from app.services.workflow import actions

    monkeypatch.setattr(actions, "check_url", lambda url: "internal" if "169.254" in url else "")
    phone = "919876543210"
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://cdn.example.com/a.jpg").mock(
            return_value=Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"}))
        inside = mock.get("http://169.254.169.254/latest/meta-data").mock(return_value=Response(200, content=b"secret"))
        text = mock.post(f"{BASE}/api/v1/sendSessionMessage/{phone}").mock(return_value=Response(200, json={"result": True}))
        await live_wati.send_file_url(phone, "https://cdn.example.com/a.jpg", "pic")
    assert not inside.called  # the internal address is never fetched
    assert text.called  # the customer gets the link as text instead


def test_the_shared_address_range_is_not_public():
    import ipaddress
    assert not ipaddress.ip_address("100.64.1.1").is_global
