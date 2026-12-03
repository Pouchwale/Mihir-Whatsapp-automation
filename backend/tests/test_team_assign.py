"""Giving a chat to somebody by name, and seeing whose it is.

"A person has this chat" was true but anonymous: the bot went quiet and nobody could tell who was
supposed to answer. These cover the team list, the assignment (here and in WATI), passing a chat on,
and what the dashboard is shown.
"""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete

from app.db import session_scope
from app.main import app
from app.models import AgentHandover, TeamMember
from app.services.wati import wati
from tests.flow import GUJ, MEHTA, SHREE

H = {"X-Admin-Key": "test-admin"}


async def client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://t")


@pytest.fixture(autouse=True)
async def _clean_team():
    async def wipe():
        async with session_scope() as db:
            await db.execute(delete(TeamMember))
            await db.execute(delete(AgentHandover))
    await wipe()
    yield
    await wipe()


async def add(c: AsyncClient, name: str, **rest) -> dict:
    r = await c.post("/admin/api/team", json={"name": name, **rest}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def wati_actions(phone: str) -> list[dict]:
    return [o for o in wati.outbox if o["phone"] == phone and o.get("kind", "").startswith("assign")]


# ---------------- the list ----------------
async def test_the_team_is_a_list_you_keep_yourself():
    async with await client() as c:
        ramesh = await add(c, "Ramesh Patel", wati_email="ramesh@pouchwale.test", note="Sales, mornings")
        await add(c, "Dispatch team", wati_team="Dispatch")
        await add(c, "Nikhil (no WATI login)")
        listed = (await c.get("/admin/api/team", headers=H)).json()

    assert [m["name"] for m in listed] == ["Dispatch team", "Nikhil (no WATI login)", "Ramesh Patel"]
    assert ramesh["wati_kind"] == "operator" and ramesh["wati_target"] == "ramesh@pouchwale.test"
    by_name = {m["name"]: m for m in listed}
    assert by_name["Dispatch team"]["wati_kind"] == "team"
    assert by_name["Nikhil (no WATI login)"]["wati_kind"] == ""  # recorded here, WATI is not told
    assert all(m["chats"] == 0 for m in listed)


@pytest.mark.parametrize("body,says", [
    ({"name": "  "}, "Give this person or team a name"),
    ({"name": "Both", "wati_email": "a@b.com", "wati_team": "Sales"}, "Choose one"),
    ({"name": "Typo", "wati_email": "ramesh at pouchwale"}, "is not an email address"),
])
async def test_details_that_cannot_work_are_refused_in_words(body, says):
    async with await client() as c:
        r = await c.post("/admin/api/team", json=body, headers=H)
    assert r.status_code == 400 and says in r.json()["detail"]


async def test_two_people_cannot_share_a_name():
    """Otherwise "with Ramesh" answers nothing."""
    async with await client() as c:
        await add(c, "Ramesh Patel")
        clash = await c.post("/admin/api/team", json={"name": "ramesh patel"}, headers=H)
    assert clash.status_code == 400 and "already someone called" in clash.json()["detail"]


async def test_a_member_can_be_corrected_or_switched_off():
    async with await client() as c:
        m = await add(c, "Ramesh", wati_email="old@pouchwale.test")
        edited = await c.put(f"/admin/api/team/{m['id']}",
                             json={"name": "Ramesh Patel", "wati_email": "ramesh@pouchwale.test", "active": False},
                             headers=H)
        listed = (await c.get("/admin/api/team", headers=H)).json()
    assert edited.status_code == 200, edited.text
    assert listed[0]["name"] == "Ramesh Patel" and listed[0]["wati_target"] == "ramesh@pouchwale.test"
    assert listed[0]["active"] is False


# ---------------- assigning a chat ----------------
async def test_assigning_a_chat_names_the_person_and_tells_wati():
    async with await client() as c:
        m = await add(c, "Ramesh Patel", wati_email="ramesh@pouchwale.test")
        r = await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": m["id"]}, headers=H)
        chats = (await c.get("/admin/api/handovers", headers=H)).json()
        team = (await c.get("/admin/api/team", headers=H)).json()

    assert r.json() == {"ok": True, "assignee": "Ramesh Patel", "passed_on": False, "wati_error": ""}
    mine = [x for x in chats if x["phone"] == MEHTA]
    assert len(mine) == 1
    assert mine[0]["assignee"] == "Ramesh Patel" and mine[0]["assignee_id"] == m["id"]
    assert (mine[0]["wati_kind"], mine[0]["wati_target"]) == ("operator", "ramesh@pouchwale.test")
    assert mine[0]["assigned_at"]
    assert team[0]["chats"] == 1  # the dashboard can see the load per person

    sent = wati_actions(MEHTA)
    assert [a["kind"] for a in sent] == ["assign_operator"]
    assert sent[0]["detail"] == {"email": "ramesh@pouchwale.test"}


async def test_a_whole_team_is_assigned_as_a_team_in_wati():
    async with await client() as c:
        m = await add(c, "Dispatch team", wati_team="Dispatch")
        await c.post(f"/admin/api/handovers/{SHREE}", json={"member_id": m["id"]}, headers=H)
    sent = wati_actions(SHREE)
    assert [a["kind"] for a in sent] == ["assign_teams"]
    assert sent[0]["detail"] == {"teams": ["Dispatch"]}


async def test_nothing_is_sent_to_wati_when_there_is_nowhere_to_send_it():
    async with await client() as c:
        nikhil = await add(c, "Nikhil")
        await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": nikhil["id"]}, headers=H)
        with_email = await add(c, "Ramesh", wati_email="ramesh@pouchwale.test")
        await c.post(f"/admin/api/handovers/{SHREE}", json={"member_id": with_email["id"], "notify_wati": False},
                     headers=H)
        chats = {x["phone"]: x for x in (await c.get("/admin/api/handovers", headers=H)).json()}

    assert wati_actions(MEHTA) == [] and wati_actions(SHREE) == []  # neither reached WATI
    assert chats[MEHTA]["assignee"] == "Nikhil" and chats[SHREE]["assignee"] == "Ramesh"  # both stand here


async def test_a_name_can_still_be_typed_for_somebody_not_on_the_list():
    async with await client() as c:
        r = await c.post(f"/admin/api/handovers/{MEHTA}", json={"assignee": "Priya (walk-in)"}, headers=H)
        chats = (await c.get("/admin/api/handovers", headers=H)).json()
    assert r.status_code == 200
    assert chats[0]["assignee"] == "Priya (walk-in)" and chats[0]["assignee_id"] is None


async def test_passing_a_chat_on_keeps_the_customers_wait_intact():
    async with await client() as c:
        first = await add(c, "Ramesh", wati_email="ramesh@pouchwale.test")
        second = await add(c, "Anita", wati_email="anita@pouchwale.test")
        await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": first["id"]}, headers=H)
        before = (await c.get("/admin/api/handovers", headers=H)).json()[0]
        passed = await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": second["id"]}, headers=H)
        after = (await c.get("/admin/api/handovers", headers=H)).json()[0]

    assert passed.json()["passed_on"] is True and passed.json()["assignee"] == "Anita"
    assert after["started_at"] == before["started_at"]  # they have been waiting since the hand-over
    assert after["assignee"] == "Anita" and after["assignee_id"] == second["id"]
    assert [a["detail"]["email"] for a in wati_actions(MEHTA)] == ["ramesh@pouchwale.test", "anita@pouchwale.test"]


async def test_an_unknown_member_id_is_refused_rather_than_assigned_to_nobody():
    async with await client() as c:
        r = await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": 9999}, headers=H)
        chats = (await c.get("/admin/api/handovers", headers=H)).json()
    assert r.status_code == 404 and "no longer on your team list" in r.json()["detail"]
    assert chats == []  # and the bot still has the chat


async def test_removing_someone_leaves_the_chats_they_handled_alone():
    async with await client() as c:
        m = await add(c, "Ramesh Patel", wati_email="ramesh@pouchwale.test")
        await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": m["id"]}, headers=H)
        gone = await c.delete(f"/admin/api/team/{m['id']}", headers=H)
        chats = (await c.get("/admin/api/handovers", headers=H)).json()
        listed = (await c.get("/admin/api/team", headers=H)).json()

    assert gone.json() == {"ok": True} and listed == []
    assert chats[0]["assignee"] == "Ramesh Patel"  # who dealt with this customer is not rewritten
    assert chats[0]["assignee_id"] is None and chats[0]["wati_target"] == ""


async def test_wati_refusing_does_not_lose_the_assignment():
    """A WATI plan without assignment, or a wrong email: the chat is still this person's here, and
    the reason comes back rather than a silent half-success."""
    from app.services import wati as wati_mod

    async def refuse(phone, email):
        raise wati_mod.WatiRejected("wati 403: not on your plan -- Assigning chats needs WATI Pro.")

    async with await client() as c:
        m = await add(c, "Ramesh", wati_email="ramesh@pouchwale.test")
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(wati_mod.wati, "assign_operator", refuse)
            r = await c.post(f"/admin/api/handovers/{MEHTA}", json={"member_id": m["id"]}, headers=H)
        chats = (await c.get("/admin/api/handovers", headers=H)).json()

    assert r.status_code == 200 and "WATI Pro" in r.json()["wati_error"]
    assert chats[0]["assignee"] == "Ramesh"


# ---------------- a workflow doing the assigning ----------------
async def test_a_workflow_assignment_shows_the_persons_name_too():
    """"Assign to Sales" in a workflow writes a team name into WATI; Live sessions should still say
    who that is when Sales is on your list."""
    from app.services.workflow import store
    from tests.flow import send
    from tests.test_workflow_runtime import doc_of, en, publish

    doc = doc_of(
        [{"id": "hi", "type": "message", "text": en("One moment, connecting you to dispatch.")},
         {"id": "a", "type": "assign", "title": "To dispatch", "to": "team", "teams": ["Dispatch"]},
         {"id": "e", "type": "end", "text": en("Sorry, something went wrong.")}],
        [("hi", "next", "a"), ("a", "on_error", "e")], "hi",
        triggers={"keywords": [{"text": "dispatch", "match": "exact"}]})
    key = await publish("Talk to dispatch", doc)
    try:
        async with await client() as c:
            await add(c, "Dispatch team", wati_team="Dispatch")
            assert (await send(GUJ, "dispatch")).outcome == "workflow"
            chats = (await c.get("/admin/api/handovers", headers=H)).json()
    finally:
        await store.remove(key)

    mine = [x for x in chats if x["phone"] == GUJ]
    assert mine and mine[0]["assignee"] == "Dispatch team"  # not the bare "Dispatch"
    assert mine[0]["assignee_id"] is not None
    assert "Talk to dispatch" in mine[0]["source"]
