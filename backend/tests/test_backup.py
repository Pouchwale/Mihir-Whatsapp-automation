"""A copy of every import, kept as a file wherever the owner points BACKUP_DIR.

The rule that matters most is the negative one: a backup folder that is full, missing, disconnected or
read-only must never stop a customer being answered.
"""
from __future__ import annotations

import json
import pathlib

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, desc, select

from app.config import apply_overrides, get_settings, overrides
from app.db import session_scope
from app.jobs import customer_sync, order_refresh
from app.main import app
from app.models import SyncRun
from app.services import backup

H = {"X-Admin-Key": "test-admin"}


@pytest.fixture
async def folder(tmp_path):
    before = overrides()
    apply_overrides({**before, "backup_dir": str(tmp_path), "backup_keep": 3,
                     "orders_source": "file", "orders_file_path": "fixtures/orders_dummy.json",
                     "customers_source": "local", "customers_file_path": "fixtures/customers_dummy.xlsx"})
    yield tmp_path
    apply_overrides(before)
    async with session_scope() as db:
        await db.execute(delete(SyncRun))


async def last_run(kind: str) -> SyncRun:
    async with session_scope() as db:
        return (await db.execute(select(SyncRun).where(SyncRun.kind == kind)
                                 .order_by(desc(SyncRun.id)).limit(1))).scalar_one()


async def test_an_order_import_leaves_the_data_it_read_in_the_folder(folder):
    run = await order_refresh.run()
    assert run.ok and run.accepted == 10

    files = list(folder.glob("orders-*.json"))
    assert len(files) == 1
    assert files[0].read_bytes() == pathlib.Path("fixtures/orders_dummy.json").read_bytes()  # byte for byte
    saved = await last_run("orders")
    assert saved.backup_path == str(files[0])
    assert any("backup saved to" in w for w in json.loads(saved.warnings or "[]"))


async def test_a_customer_import_keeps_the_excel_itself(folder):
    run = await customer_sync.run()
    assert run.ok
    files = list(folder.glob("customers-*.xlsx"))
    assert len(files) == 1 and files[0].read_bytes()[:2] == b"PK"  # a real workbook, not a rendering
    assert (await last_run("customers")).backup_path == str(files[0])


async def test_only_the_newest_files_are_kept(folder):
    for _ in range(5):
        await order_refresh.run()
    kept = sorted(p.name for p in folder.glob("orders-*"))
    assert len(kept) == 3  # backup_keep
    assert len(set(kept)) == 3  # and no import quietly overwrote another's file


async def test_keeping_everything_is_possible(folder):
    apply_overrides({**overrides(), "backup_keep": 0})
    for _ in range(4):
        await order_refresh.run()
    assert len(list(folder.glob("orders-*"))) == 4


async def test_a_folder_that_cannot_be_written_to_never_stops_the_import(folder):
    blocker = folder / "not-a-folder"
    blocker.write_text("I am a file")  # so the backup folder cannot be created inside it
    apply_overrides({**overrides(), "backup_dir": str(blocker / "backups")})
    run = await order_refresh.run()
    assert run.ok and run.accepted == 10  # the customers are still answerable
    assert run.backup_path is None
    assert any("backup NOT saved" in w for w in json.loads(run.warnings or "[]"))


async def test_switched_off_means_nothing_is_written(folder):
    apply_overrides({**overrides(), "backup_dir": ""})
    run = await order_refresh.run()
    assert run.ok and run.backup_path is None
    assert list(folder.iterdir()) == []
    assert backup.enabled() is False


def test_a_half_written_file_is_never_left_behind(folder):
    saved = backup.save("orders", b"x" * 1000, "json")
    assert saved and saved.ok
    assert [p.suffix for p in folder.iterdir()] == [".json"]  # no .part left over


def test_the_folder_is_checked_before_the_first_import_not_after(folder):
    assert backup.check().ok
    apply_overrides({**overrides(), "backup_dir": str(folder / "a-file-not-a-folder")})
    (folder / "a-file-not-a-folder").write_text("x")
    state = backup.check()
    assert not state.ok and "a-file-not-a-folder" in state.error


def test_a_strange_file_type_never_becomes_a_strange_file_name(folder):
    saved = backup.save("orders", b"{}", "../../etc/passwd")
    assert saved and saved.ok and saved.path.endswith(".dat")
    assert all(p.parent == folder for p in folder.iterdir())


async def test_the_dashboard_can_see_the_folder_and_what_is_in_it(folder):
    await order_refresh.run()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        page = (await c.get("/admin/api/connections", headers=H)).json()
        test = (await c.post("/admin/api/connections/orders/test", json={"values": {}}, headers=H)).json()

    assert page["backup"]["on"] is True and page["backup"]["writable"] is True
    assert page["backup"]["dir"] == str(folder) and page["backup"]["keep"] == 3
    assert [f["kind"] for f in page["backup"]["files"]] == ["orders"]
    assert test["backup"]["writable"] is True  # the Test button checks it too


async def test_the_folder_can_be_changed_from_the_dashboard(folder, tmp_path):
    other = tmp_path / "somewhere-else"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as c:
        r = await c.put("/admin/api/connections", json={"values": {"backup_dir": str(other), "backup_keep": 5}},
                        headers=H)
        assert r.json()["ok"], r.text
        assert get_settings().backup_dir == str(other) and get_settings().backup_keep == 5
        bad = await c.put("/admin/api/connections", json={"values": {"backup_keep": -1}}, headers=H)
        assert "backup_keep" in bad.json()["errors"]
    from app.services import settings_store

    await settings_store.reset(["backup_dir", "backup_keep"])
