"""Overview: who wrote in, who answered them, and every filter the page offers.

One number is one row, however many messages it sent - the page answers "how many customers", not
"how many rows in the log", and those are different questions.
"""
from __future__ import annotations

import csv
import io
from datetime import timedelta

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.db import session_scope
from app.main import app
from app.models import AgentHandover, Customer, MessageLog, NewCustomer, Session, utcnow

H = {"X-Admin-Key": "test-admin"}
BOT_ONLY = "918888888811"       # the bot answered, status delivered
TO_PERSON = "918888888822"      # started with the bot, a person took over
WORKFLOW_ONLY = "918888888833"  # a workflow answered, never in the customer list
MINE = (BOT_ONLY, TO_PERSON, WORKFLOW_ONLY)


async def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


async def get(path: str, **params):
    async with await client() as c:
        r = await c.get("/admin/api/" + path, params=params, headers=H)
    assert r.status_code == 200, r.text
    return r


@pytest.fixture(autouse=True)
async def _traffic():
    """A day of conversations: one answered by the bot, one handed to a person, one in a workflow."""
    now = utcnow()

    def log(phone, direction, outcome=None, minutes=0, step=None, kind="text"):
        return MessageLog(phone_e164=phone, direction=direction, msg_type=kind, text="x", outcome=outcome,
                          step_after=step, created_at=now - timedelta(minutes=minutes))

    async with session_scope() as db:
        for phone in MINE:
            await db.execute(delete(MessageLog).where(MessageLog.phone_e164 == phone))
        db.add(Customer(phone_e164=BOT_ONLY, customer_name="Alpha Pouches", customer_code="C-1"))
        db.add(Customer(phone_e164=TO_PERSON, customer_name="Beta Foods", customer_code="C-2"))
        db.add(NewCustomer(phone_e164=WORKFLOW_ONLY, whatsapp_name="Chandra", details="{}", workflow_key="signup"))
        db.add(Session(phone_e164=BOT_ONLY, step="DONE", language="en"))
        db.add(Session(phone_e164=TO_PERSON, step="START", language="hi"))
        db.add(Session(phone_e164=WORKFLOW_ONLY, step="START", language="gu"))
        db.add(AgentHandover(phone_e164=TO_PERSON, active=True, assignee="Ramesh Patel", source="the dashboard",
                             started_at=now, last_message_at=now))
        db.add_all([
            log(BOT_ONLY, "in", minutes=50), log(BOT_ONLY, "out", "welcome", 50),
            log(BOT_ONLY, "in", minutes=48), log(BOT_ONLY, "out", "status_delivered", 48),
            log(TO_PERSON, "in", minutes=30), log(TO_PERSON, "out", "not_found", 30),
            log(TO_PERSON, "in", minutes=20, kind="audio"), log(TO_PERSON, "out", "agent", 19, step="agent"),
            log(WORKFLOW_ONLY, "in", minutes=10), log(WORKFLOW_ONLY, "out", "workflow", 10, step="WF:signup"),
            log(WORKFLOW_ONLY, "in", minutes=9), log(WORKFLOW_ONLY, "out", "workflow_ai", 9, step="WF:signup"),
        ])
    yield
    async with session_scope() as db:
        for phone in MINE:
            await db.execute(delete(MessageLog).where(MessageLog.phone_e164 == phone))
            await db.execute(delete(Session).where(Session.phone_e164 == phone))
            await db.execute(delete(Customer).where(Customer.phone_e164 == phone))
            await db.execute(delete(AgentHandover).where(AgentHandover.phone_e164 == phone))
            await db.execute(delete(NewCustomer).where(NewCustomer.phone_e164 == phone))


def rows_of(data) -> dict[str, dict]:
    return {r["phone"]: r for r in data["rows"]}


async def test_every_number_is_one_row_with_who_answered_it():
    data = (await get("insights", days=1, limit=200)).json()
    rows = rows_of(data)
    assert rows[BOT_ONLY]["answered_by"] == ["bot"]
    assert rows[BOT_ONLY]["delivered"] == 1 and rows[BOT_ONLY]["inbound"] == 2
    assert rows[BOT_ONLY]["name"] == "Alpha Pouches" and rows[BOT_ONLY]["known"] is True

    assert rows[TO_PERSON]["answered_by"] == ["bot", "person"]  # started with the bot, ended with a person
    assert rows[TO_PERSON]["with_person_now"] is True and rows[TO_PERSON]["assignee"] == "Ramesh Patel"
    assert rows[TO_PERSON]["problems"] == 1 and rows[TO_PERSON]["voice"] == 1

    assert rows[WORKFLOW_ONLY]["answered_by"] == ["workflow"] and rows[WORKFLOW_ONLY]["ai"] == 1
    assert rows[WORKFLOW_ONLY]["known"] is False and rows[WORKFLOW_ONLY]["signed_up"] is True
    assert rows[WORKFLOW_ONLY]["workflows"] == ["signup"]


@pytest.mark.parametrize("filters,expected", [
    ({"answered": "bot"}, {BOT_ONLY}),
    ({"answered": "person"}, {TO_PERSON}),
    ({"answered": "workflow"}, {WORKFLOW_ONLY}),
    ({"answered": "ai"}, {WORKFLOW_ONLY}),
    ({"handover": "now"}, {TO_PERSON}),
    ({"handover": "never"}, {BOT_ONLY, WORKFLOW_ONLY}),
    ({"known": "yes"}, {BOT_ONLY, TO_PERSON}),
    ({"known": "no"}, {WORKFLOW_ONLY}),
    ({"delivered": "yes"}, {BOT_ONLY}),
    ({"problems": "yes"}, {TO_PERSON}),
    ({"language": "gu"}, {WORKFLOW_ONLY}),
    ({"workflow": "signup"}, {WORKFLOW_ONLY}),
    ({"outcome": "status_delivered"}, {BOT_ONLY}),
    ({"q": "ramesh"}, {TO_PERSON}),
    ({"q": "alpha"}, {BOT_ONLY}),
    ({"q": WORKFLOW_ONLY[-6:]}, {WORKFLOW_ONLY}),
])
async def test_each_filter_keeps_the_right_people(filters, expected):
    data = (await get("insights", days=1, limit=200, **filters)).json()
    assert {r["phone"] for r in data["rows"]} & set(MINE) == expected


async def test_the_totals_describe_the_whole_range_and_the_list_says_what_is_left():
    everything = (await get("insights", days=1, limit=200)).json()
    t = everything["totals"]
    assert t["people"] >= 3 and t["kept"] == t["people"]
    assert t["bot_only"] >= 1 and t["with_person"] >= 1 and t["with_workflow"] >= 1
    assert t["with_person_now"] >= 1 and t["unknown_numbers"] >= 1 and t["voice"] >= 1

    filtered = (await get("insights", days=1, limit=200, answered="person")).json()
    assert filtered["totals"]["people"] == t["people"]  # the headline still counts everyone
    assert filtered["totals"]["kept"] < t["people"]  # the list below says how many the filters kept


async def test_the_day_chart_splits_bot_workflow_and_person():
    data = (await get("insights", days=1)).json()
    today = [d for d in data["per_day"] if d["in"] or d["out"]]
    assert today, data["per_day"]
    assert sum(d["person"] for d in today) >= 1
    assert sum(d["workflow"] for d in today) >= 2
    assert sum(d["bot"] for d in today) >= 3
    for d in today:  # the three add up to what went out - no message counted twice or lost
        assert d["bot"] + d["workflow"] + d["person"] == d["out"]


async def test_the_page_can_group_by_workflow_and_by_team_member():
    data = (await get("insights", days=1)).json()
    assert {w["key"]: w["people"] for w in data["workflows"]}.get("signup") == 1
    assert {p["key"]: p["people"] for p in data["team"]}.get("Ramesh Patel") == 1
    assert {lang["key"] for lang in data["languages"]} >= {"en", "hi", "gu"}


async def test_older_conversations_are_outside_a_short_range():
    async with session_scope() as db:
        db.add(MessageLog(phone_e164=BOT_ONLY, direction="in", msg_type="text", text="old",
                          created_at=utcnow() - timedelta(days=40)))
    long_range = (await get("insights", days=60, limit=200)).json()
    short_range = (await get("insights", days=1, limit=200)).json()
    assert rows_of(long_range)[BOT_ONLY]["inbound"] == 3
    assert rows_of(short_range)[BOT_ONLY]["inbound"] == 2


async def test_the_list_pages_and_downloads_as_a_spreadsheet():
    one = (await get("insights", days=1, limit=1)).json()
    assert len(one["rows"]) == 1 and one["shown"] == 1
    two = (await get("insights", days=1, limit=1, offset=1)).json()
    assert two["rows"][0]["phone"] != one["rows"][0]["phone"]

    async with await client() as c:
        r = await c.get("/admin/api/insights.csv", params={"days": 1, "answered": "person"}, headers=H)
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    mine = [row for row in rows if row["Phone"] == TO_PERSON]
    assert len(mine) == 1
    assert mine[0]["Customer"] == "Beta Foods" and mine[0]["Assigned to"] == "Ramesh Patel"
    assert mine[0]["Answered by"] == "bot + person"


async def test_it_needs_the_admin_key():
    async with await client() as c:
        assert (await c.get("/admin/api/insights")).status_code == 401
        assert (await c.get("/admin/api/insights.csv")).status_code == 401
