"""The main workflow: ONE workflow answers every message - customers and new numbers alike - and the
order-status bot only steps in when a workflow fails.

The conversations use the shipped "PouchWale main" example, exactly as an owner would start from it,
and go through the real processor (WATI in dry-run mode, sends land in the outbox).
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import delete

from app.config import get_settings
from app.db import session_scope
from app.models import AgentHandover, NewCustomer
from app.services.workflow import engine, runtime, store
from app.services.workflow.schema import describe_triggers
from tests.flow import MEHTA, SHREE, UNKNOWN, send, tap, titles
from tests.test_workflow_runtime import _clean, publish, run_of  # noqa: F401 - _clean is an autouse fixture

pytestmark = pytest.mark.asyncio

MENU = "How can we help you today?"


def main_doc() -> dict:
    ex = store.example("pouchwale_main")
    assert ex is not None, "the PouchWale main example is missing"
    return json.loads(json.dumps(ex["doc"]))


FACILITIES = ("order_status", "all_orders", "invoice", "complaint", "artwork", "ask_question",
              "talk_to_team", "callback", "contact_details", "new_enquiry")
LEFT_OFF = ("reorder", "dispatch_details")   # built, but not in the menu until the owner switches them on
TOP_CUSTOMER = ["My orders", "Products & designs", "Help & contact", "Change language"]
BACK = "⬅ Back"


def example_doc(key: str) -> dict:
    ex = store.example(key)
    assert ex is not None, key
    return json.loads(json.dumps(ex["doc"]))


@pytest.fixture
async def main():
    """The main workflow and every facility in the menu, each switched on, as the owner would set it up."""
    keys = {}
    for k in FACILITIES:
        keys[k] = await publish(store.example(k)["title"], example_doc(k))
    keys["main"] = await publish("PouchWale main", main_doc())
    return keys


def wf_only(*results) -> None:
    """Every answer came from the workflow - never the order-status bot."""
    for r in results:
        assert r.outcome.startswith("workflow"), (r.outcome, r.replies)


async def test_the_example_is_marked_main_and_says_so():
    doc = main_doc()
    assert doc["settings"]["triggers"]["main"] is True
    assert "Every other message (main workflow)" in describe_triggers(doc)


async def test_every_facility_example_is_a_menu_row_with_a_group_and_audience():
    from app.services.workflow.schema import FACILITY_AUDIENCES, FACILITY_GROUPS, triggers_of
    from app.services.workflow.validate import validate_graph
    for k in (*FACILITIES, "catalogue", *LEFT_OFF):
        doc = example_doc(k)
        menu = triggers_of(doc)["menu"]
        assert menu["enabled"] and menu["label"]["en"], k
        assert menu["group"] in ("", *FACILITY_GROUPS) and menu["audience"] in FACILITY_AUDIENCES, k
        assert all(len(v) <= 24 for v in menu["label"].values()), k
        fails = [i.message for i in validate_graph(doc) if i.level == "fail"]
        # the catalogue cannot go live until the owner adds their PDF's address
        assert fails == ([] if k != "catalogue" else [fails[0]]) and (k != "catalogue" or "file address" in fails[0]), (k, fails)
        jumps = {n.get("workflow") for n in doc["nodes"] if n["type"] == "jump"}
        assert jumps <= {"@order-status"}, (k, jumps)            # never a key the owner may have renamed


async def test_a_customer_sees_the_groups_opens_one_goes_back_and_checks_an_order(main):
    first = await send(SHREE, "hi")
    assert first.replies[0].startswith("Hello Shree Packaging Pvt Ltd, welcome to PouchWale!")
    assert first.replies[-1] == "Please choose your language."
    menu = await tap(SHREE, "English")
    assert menu.replies == [MENU]
    assert titles(menu) == TOP_CUSTOMER
    group = next(i for i in menu.options["items"] if i["title"] == "My orders")
    assert not group.get("description")  # WhatsApp would repeat it in the customer's bubble on a tap
    orders = await tap(SHREE, "My orders")
    assert orders.replies == ["*My orders*\nChoose an option:"]
    assert titles(orders) == ["Order status", "All my orders", "Invoice / statement", "Raise a complaint", BACK]
    back = await tap(SHREE, BACK)
    assert back.replies == [MENU] and titles(back) == TOP_CUSTOMER
    await tap(SHREE, "My orders")
    pick = await tap(SHREE, "Order status")                       # the Order status workflow takes over
    assert sorted(titles(pick)) == ["45231", "45232"]
    status = await tap(SHREE, "45231")
    assert "*SO 45231 · FG-1001*" in status.replies[0] and "In Production" in status.replies[0]
    assert status.replies[-1] == "Anything else?"
    assert titles(status) == ["Another order", "Main menu", "No, thanks"]
    home = await tap(SHREE, "Main menu")                          # back to the main workflow's menu
    assert home.replies == [MENU] and titles(home) == TOP_CUSTOMER
    await tap(SHREE, "Help & contact")
    contact = await tap(SHREE, "Contact details")
    assert get_settings().support_contact in contact.replies[0]
    bye = await tap(SHREE, "No, thanks")
    assert bye.replies == ["Thank you for choosing PouchWale! 🙏 Send *hi* any time."]
    wf_only(first, menu, orders, back, pick, status, home, contact, bye)
    thanks = await send(SHREE, "thanks")                           # nothing to answer after the goodbye
    assert thanks.replies in (None, []) and thanks.outcome == "workflow_quiet"
    again = await send(SHREE, "hi")                                # language known: straight to the menu
    assert again.replies == [MENU]
    wf_only(again)


async def test_typing_back_in_a_group_goes_back(main):
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    await tap(SHREE, "Help & contact")
    r = await send(SHREE, "back")
    assert r.replies == [MENU] and titles(r) == TOP_CUSTOMER


async def test_a_facility_switched_off_leaves_the_menu_and_a_group_of_one_opens_it_directly(main):
    await store.set_live(main["all_orders"], False)
    await store.set_live(main["contact_details"], False)
    await store.set_live(main["callback"], False)
    await send(SHREE, "hi")
    menu = await tap(SHREE, "English")
    # Help & contact has only Talk to our team left: the row is the facility itself
    assert titles(menu) == ["My orders", "Products & designs", "Talk to our team", "Change language"]
    orders = await tap(SHREE, "My orders")
    assert "All my orders" not in titles(orders)


async def test_with_no_facility_on_the_menu_hands_over_to_a_person():
    await publish("PouchWale main", main_doc())
    await send(SHREE, "hi")
    r = await tap(SHREE, "English")
    assert r.replies[-1] == "Please write your question here - a person from our team will reply."
    wf_only(r)


async def test_one_order_with_several_items_skips_the_order_list(main):
    await send(MEHTA, "hi")
    await tap(MEHTA, "English")
    await tap(MEHTA, "My orders")
    items = await tap(MEHTA, "Order status")
    assert titles(items) == ["FG-2001", "FG-2002", "FG-2003"] and "Which item in SO 45240?" in items.replies[-1]
    status = await tap(MEHTA, "FG-2002")
    assert "Printing" in status.replies[0]
    wf_only(items, status)


async def test_all_my_orders_lists_every_line_in_one_message(main):
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    await tap(SHREE, "My orders")
    r = await tap(SHREE, "All my orders")
    assert r.replies[0].startswith("*Your orders*\nSO 4523")
    assert "45231" in r.replies[0] and "45232" in r.replies[0]
    assert titles(r) == ["Main menu", "No, thanks"]
    wf_only(r)


async def test_menu_in_the_middle_starts_the_main_workflow_again_and_bye_says_goodbye(main):
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    await tap(SHREE, "My orders")
    await tap(SHREE, "Order status")                               # waiting for an order to be picked
    r = await send(SHREE, "menu")
    assert r.replies == [MENU]
    r2 = await send(SHREE, "bye")
    assert len(r2.replies) == 1 and r2.replies[0].startswith("Thank you Shree Packaging Pvt Ltd")
    assert (await run_of(SHREE)).status == "done"
    wf_only(r, r2)


async def test_change_language_asks_again_even_though_one_was_picked(main):
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    r = await tap(SHREE, "Change language")
    assert r.replies[-1] == "Please choose your language."
    hindi = await tap(SHREE, "हिंदी")
    assert hindi.replies == ["आज हम आपकी क्या मदद कर सकते हैं?"]
    assert titles(hindi) == ["मेरे ऑर्डर", "प्रोडक्ट और डिज़ाइन", "मदद और संपर्क", "भाषा बदलें"]
    wf_only(r, hindi)


async def test_a_question_the_ai_cannot_answer_goes_to_a_person(main):
    await send(SHREE, "hi")
    await tap(SHREE, "English")
    await tap(SHREE, "Products & designs")
    ask = await tap(SHREE, "Ask a question")
    assert ask.replies[-1] == "Please type your question."
    r = await send(SHREE, "do you make zipper pouches with a window?")
    assert r.replies[0].startswith("Good question")
    wf_only(ask, r)


async def test_a_new_number_sees_its_own_menu_leaves_an_enquiry_and_is_welcomed_back(main):
    first = await send(UNKNOWN, "hello")
    assert first.replies[-1] == "Please choose your language."
    menu = await tap(UNKNOWN, "English")
    assert menu.replies[0].startswith("This number is not on our customer list yet.")
    assert menu.replies[-1] == MENU
    # no order facilities for a number we do not know
    assert titles(menu) == ["New enquiry / sample", "Products & designs", "Help & contact", "Change language"]
    need = await tap(UNKNOWN, "New enquiry / sample")
    assert titles(need) == ["Price / new order", "Get a sample"]
    await tap(UNKNOWN, "Price / new order")
    await send(UNKNOWN, "Ravi, Ravi Foods")
    done = await send(UNKNOWN, "5000 stand-up pouches")
    assert done.replies[0] == "Thank you, Ravi, Ravi Foods! Our sales team will contact you soon."
    wf_only(first, menu, need, done)
    async with session_scope() as db:
        row = await db.get(NewCustomer, UNKNOWN)
        assert row is not None and json.loads(row.details)["requirement"] == "5000 stand-up pouches"
        await db.execute(delete(AgentHandover))                    # the team finished with the chat
    back = await send(UNKNOWN, "hi")
    assert back.replies[0].startswith("Welcome back!") and back.replies[-1] == MENU
    wf_only(back)


async def test_a_new_number_tapping_through_the_menu_is_not_listed(main):
    await send(UNKNOWN, "hi")
    await tap(UNKNOWN, "English")
    await tap(UNKNOWN, "Help & contact")
    r = await tap(UNKNOWN, "Contact details")
    assert get_settings().support_contact in r.replies[0]
    await tap(UNKNOWN, "No, thanks")
    async with session_scope() as db:
        assert await db.get(NewCustomer, UNKNOWN) is None          # nothing to follow up: not listed


async def test_until_switched_on_only_test_numbers_get_the_main_workflow(monkeypatch):
    await publish("PouchWale main", main_doc(), for_everyone=False)
    monkeypatch.setattr(get_settings(), "workflow_test_numbers", SHREE)
    assert (await send(SHREE, "hi")).outcome == "workflow"
    assert (await send(MEHTA, "hi")).outcome == "ask_language"      # everyone else: the order-status bot


async def test_the_bot_steps_in_if_the_main_workflow_fails(main, monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(engine, "start", broken)
    r = await send(SHREE, "hi")
    assert r.outcome == "ask_language" and r.replies                # the customer still gets an answer


async def test_two_main_workflows_are_flagged(main):
    await publish("Another main", main_doc())
    conflicts = (await runtime.overview())["conflicts"]
    assert any("marked main" in c for c in conflicts)
    issues = await runtime.check_routing(main_doc(), key="")
    assert any("also marked as the main workflow" in i.message for i in issues)


async def test_a_hand_off_to_the_order_status_menu_lands_in_the_main_workflow(main):
    from app.services.workflow.schema import BUILTIN_ORDER_STATUS
    from tests.test_workflow_runtime import doc_of, en

    side = doc_of([{"id": "hi", "type": "message", "text": en("Here is our sample kit.")},
                   {"id": "go", "type": "jump", "workflow": BUILTIN_ORDER_STATUS}],
                  [("hi", "next", "go")], "hi", triggers={"keywords": ["sample"]})
    await publish("Sample kit", side)
    r = await send(SHREE, "sample")
    assert r.replies[0] == "Here is our sample kit." and r.replies[-1] == "Please choose your language."
    wf_only(r)


async def test_the_workflows_page_previews_the_main_menu_for_customers_and_new_numbers(main):
    menu = (await runtime.overview())["facility_menu"]
    assert [r["title"] for r in menu["customers"]] == ["My orders", "Products & designs", "Help & contact"]
    assert menu["customers"][0]["items"] == ["Order status", "All my orders", "Invoice / statement", "Raise a complaint"]
    assert [r["title"] for r in menu["new"]] == ["New enquiry / sample", "Products & designs", "Help & contact"]


async def test_a_menu_row_description_longer_than_whatsapp_allows_stops_publishing():
    doc = example_doc("contact_details")
    doc["settings"]["triggers"]["menu"]["description"]["en"] = "x" * 80
    issues = await runtime.check_routing(doc, key="")
    assert any(i.level == "fail" for i in issues), [i.message for i in issues]
