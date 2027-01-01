"""Tables per spec section 5.3 plus inbound_queue and sync_runs."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Float, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Customer(Base):
    __tablename__ = "customers"
    phone_e164: Mapped[str] = mapped_column(String(15), primary_key=True)
    customer_code: Mapped[str | None] = mapped_column(String(20))
    customer_name: Mapped[str] = mapped_column(String(255))  # EXACTLY as in Excel; "" when the list has no name column
    raw_contact: Mapped[str | None] = mapped_column(String(50))
    extra: Mapped[str | None] = mapped_column(Text)  # JSON: the owner's added columns (app/columns.py)
    # JSON list: the SO numbers this customer's rows carried in the SAP export, when it has an SO
    # column. This is what they are offered and what they are allowed to ask about.
    so_numbers: Mapped[str | None] = mapped_column(Text)
    imported_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    # Added by hand on the Test data page. The daily customer import keeps these rows; a real customer
    # with the same number replaces one.
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)


class OrderCache(Base):
    __tablename__ = "orders_cache"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    so_no: Mapped[str] = mapped_column(String(50), index=True)
    po_no: Mapped[str | None] = mapped_column(String(50), index=True)
    fg_item_code: Mapped[str | None] = mapped_column(String(50))
    fg_description: Mapped[str | None] = mapped_column(String(255))  # what the item IS, for a customer to read
    customer_name: Mapped[str] = mapped_column(String(255), index=True)  # EXACTLY as returned by source; "" when not mapped
    customer_code: Mapped[str | None] = mapped_column(String(50), index=True)  # for matching orders by code
    connection_status: Mapped[str | None] = mapped_column(String(100))  # internal only, never sent
    extra: Mapped[str | None] = mapped_column(Text)  # JSON: the owner's added columns (app/columns.py)
    real_status: Mapped[str | None] = mapped_column(String(100))  # the only field shown to customer
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)  # Test data page; kept by the order refresh
    source_name: Mapped[str | None] = mapped_column(String(80))  # which report/URL the row came from


STEPS = ("START", "AWAIT_SO", "CONFIRM", "AWAIT_FG", "DONE", "FAILED")


class Session(Base):
    __tablename__ = "sessions"
    phone_e164: Mapped[str] = mapped_column(String(15), primary_key=True)
    step: Mapped[str] = mapped_column(String(20), default="START")
    so_no: Mapped[str | None] = mapped_column(String(50))
    po_no: Mapped[str | None] = mapped_column(String(50))
    fg_code: Mapped[str | None] = mapped_column(String(50))
    pending_value: Mapped[str | None] = mapped_column(String(100))  # awaiting Yes/No after STT
    pending_kind: Mapped[str | None] = mapped_column(String(10))  # so | po | fg
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    language: Mapped[str] = mapped_column(String(5), default="en")
    lang_chosen: Mapped[bool] = mapped_column(Boolean, default=False)  # picked from the language buttons this window
    # the same request, over and over: what it was, and how many times in a row (services/repeat.py)
    repeat_key: Mapped[str | None] = mapped_column(String(120))
    repeat_count: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class MessageLog(Base):
    __tablename__ = "message_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    wati_msg_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    phone_e164: Mapped[str] = mapped_column(String(15), index=True)
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    msg_type: Mapped[str] = mapped_column(String(20))  # text | audio | interactive | button | ...
    text: Mapped[str | None] = mapped_column(Text)
    transcript: Mapped[str | None] = mapped_column(Text)
    options: Mapped[str | None] = mapped_column(Text)  # JSON: interactive buttons/list sent with an outbound message
    outcome: Mapped[str | None] = mapped_column(String(30), index=True)
    step_after: Mapped[str | None] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class InboundQueue(Base):
    __tablename__ = "inbound_queue"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    message_log_id: Mapped[int | None] = mapped_column(BigInteger().with_variant(Integer, "sqlite"))
    phone_e164: Mapped[str] = mapped_column(String(15), index=True)
    payload: Mapped[str] = mapped_column(Text)  # raw WATI webhook JSON
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)  # queued|processing|done|failed
    # A "newContactMessageReceived" event waits this long: WATI usually reports the same message again
    # as "message", and then only that one is answered (routers/webhook.py).
    hold_until: Mapped[datetime | None] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class NameMismatchLog(Base):
    __tablename__ = "name_mismatch_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    phone_e164: Mapped[str] = mapped_column(String(15), index=True)
    excel_name: Mapped[str | None] = mapped_column(String(255))
    api_name: Mapped[str | None] = mapped_column(String(255))
    so_no: Mapped[str | None] = mapped_column(String(50))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(12), index=True)  # customers | orders
    source: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    accepted: Mapped[int] = mapped_column(Integer, default=0)
    rejected: Mapped[int] = mapped_column(Integer, default=0)
    rejected_rows: Mapped[str | None] = mapped_column(Text)  # JSON list
    raw_headers: Mapped[str | None] = mapped_column(Text)  # JSON list
    warnings: Mapped[str | None] = mapped_column(Text)  # JSON list
    error: Mapped[str | None] = mapped_column(Text)
    backup_path: Mapped[str | None] = mapped_column(String(500))  # the copy kept by services/backup.py
    sources: Mapped[str | None] = mapped_column(Text)  # JSON: per source URL, rows fetched/left out/skipped/kept


class Template(Base):
    """Admin overrides for customer-facing text. kind: template | label | custom.
    For custom replies, one row per language holds the text and a row with lang='meta' holds JSON
    {title, triggers, buttons, enabled}."""

    __tablename__ = "templates"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(10))
    key: Mapped[str] = mapped_column(String(60))
    lang: Mapped[str] = mapped_column(String(5))
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    __table_args__ = (UniqueConstraint("kind", "key", "lang", name="uq_templates_kind_key_lang"),)


class TemplateHistory(Base):
    __tablename__ = "template_history"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(10))
    key: Mapped[str] = mapped_column(String(60), index=True)
    lang: Mapped[str] = mapped_column(String(5))
    text: Mapped[str | None] = mapped_column(Text)  # the text that was replaced (None = was default)
    action: Mapped[str] = mapped_column(String(10))  # save | reset | delete
    changed_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AppSetting(Base):
    """Connection settings edited in the dashboard. Secrets are stored encrypted (see services.crypto).
    Values are JSON so types survive a round trip."""

    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    is_secret: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


Index("ix_orders_so_fg", OrderCache.so_no, OrderCache.fg_item_code)


class ShopMessage(Base):
    """One WhatsApp message the Pouchwale Mini shop handed over (services/shop_messages.py)."""

    __tablename__ = "shop_messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)  # the shop's own id: the same one is kept once
    phone_e164: Mapped[str] = mapped_column(String(15))
    template: Mapped[str] = mapped_column(String(120))
    language: Mapped[str | None] = mapped_column(String(20))
    params: Mapped[str] = mapped_column(Text, default="{}")  # JSON: variable -> value
    state: Mapped[str] = mapped_column(String(12), default="queued")  # queued|sending|sent|delivered|read|failed|skipped
    error: Mapped[str | None] = mapped_column(String(320))
    unsure: Mapped[bool] = mapped_column(Boolean, default=False)  # failed, but it may have gone out
    tries: Mapped[int] = mapped_column(Integer, default=0)
    next_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime)  # when the last try began
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    wati_msg_id: Mapped[str | None] = mapped_column(String(100), index=True)
    wati_local_id: Mapped[str | None] = mapped_column(String(100), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


Index("ix_shop_messages_due", ShopMessage.state, ShopMessage.next_at)


class WebhookLog(Base):
    """Every call WATI makes to /webhook/wati - including the ones we REFUSE.

    Without this a rejected call is invisible on both sides: WATI's log shows "401" and the bot shows
    nothing at all, so there is no way to tell whether the problem is the token WATI sends or the one
    the bot expects. The token itself is never stored, only whether it matched."""

    __tablename__ = "webhook_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    client_ip: Mapped[str | None] = mapped_column(String(45))
    status: Mapped[int] = mapped_column(Integer, index=True)  # HTTP status we replied with
    outcome: Mapped[str] = mapped_column(String(30), index=True)  # queued | duplicate | ignored | rejected
    reason: Mapped[str | None] = mapped_column(String(255))  # plain English, safe to show
    phone_e164: Mapped[str | None] = mapped_column(String(15))
    wati_msg_id: Mapped[str | None] = mapped_column(String(100))
    event_type: Mapped[str | None] = mapped_column(String(40))
    body_bytes: Mapped[int] = mapped_column(Integer, default=0)


class Workflow(Base):
    """One conversation the owner drew in the visual editor.

    The row is only identity plus which snapshot is live; the graph itself lives in
    WorkflowVersion, so publishing and rolling back never rewrite or lose a draft."""

    __tablename__ = "workflows"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(60), unique=True)  # slug, stable across renames
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)  # published is not the same as live
    published_version: Mapped[int | None] = mapped_column(Integer)
    draft_version: Mapped[int | None] = mapped_column(Integer)
    priority: Mapped[int] = mapped_column(Integer, default=100)  # lowest first, when triggers compete
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class WorkflowVersion(Base):
    """An immutable snapshot of a graph. Never updated once published.

    Rollback repoints Workflow.published_version at an older row rather than copying nodes back,
    so every version the owner ever published stays intact and inspectable."""

    __tablename__ = "workflow_versions"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    workflow_id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10), default="draft")  # draft | published | archived
    graph: Mapped[str] = mapped_column(Text)  # the JSON document the editor produced
    notes: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    published_at: Mapped[datetime | None] = mapped_column(DateTime)
    __table_args__ = (UniqueConstraint("workflow_id", "version", name="uq_wfver_workflow_version"),)


class WorkflowRun(Base):
    """Where one customer is inside a published workflow. One row per phone: a customer is in at most
    one workflow at a time, and the order-status bot's own `sessions` row is left untouched.

    The run is pinned to the version it started on, so publishing a change mid-conversation never
    pulls the ground from under a customer halfway through a question. `last_key` remembers the
    workflow that finished most recently, so a greeting for new numbers fires once per conversation
    rather than on every message."""

    __tablename__ = "workflow_runs"
    phone_e164: Mapped[str] = mapped_column(String(15), primary_key=True)
    workflow_key: Mapped[str] = mapped_column(String(60), index=True)
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(Text, default="{}")  # engine.RunState as JSON
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)  # active | waiting | running | done
    due_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # when a Wait step is over
    trigger: Mapped[str | None] = mapped_column(String(80))  # how it started, for the dashboard
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
    last_key: Mapped[str | None] = mapped_column(String(60))
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class WorkflowRunLog(Base):
    """One finished workflow run: who, which workflow, when it started and ended, and why it ended.

    `workflow_runs` holds only where each customer is now and is overwritten by their next run, so
    how long runs take is kept here. Written when a run ends (services/workflow/history.py)."""

    __tablename__ = "workflow_run_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    phone_e164: Mapped[str] = mapped_column(String(15), index=True)
    workflow_key: Mapped[str] = mapped_column(String(60), index=True)
    version: Mapped[int | None] = mapped_column(Integer)
    trigger: Mapped[str | None] = mapped_column(String(80))
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    outcome: Mapped[str | None] = mapped_column(String(120))


class AgentHandover(Base):
    """A person has the chat, so the bot stays quiet for this customer until it is handed back
    (services/handover.py says when)."""

    __tablename__ = "agent_handovers"
    phone_e164: Mapped[str] = mapped_column(String(15), primary_key=True)
    active: Mapped[bool] = mapped_column(Boolean, default=False, index=True)
    assignee: Mapped[str | None] = mapped_column(String(255))  # who has it, in words: a team member's name, or the email / team WATI was given
    assignee_id: Mapped[int | None] = mapped_column(Integer, index=True)  # team_members.id, when it was one of yours
    source: Mapped[str | None] = mapped_column(String(120))  # which workflow, or the dashboard
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime)  # when this person got it (a hand-over can be passed on)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime)  # the customer's latest message
    ended_at: Mapped[datetime | None] = mapped_column(DateTime)
    end_reason: Mapped[str | None] = mapped_column(String(120))


class TeamMember(Base):
    """Someone a chat can be given to: a person on your team, or one of your WATI teams.

    The name is what the dashboard shows; `wati_email` (one person) or `wati_team` (a WATI team) is
    who WATI is told to give the chat to, so the agent sees it in their own WATI inbox and gets
    WATI's notification. Neither is required - a member with neither is recorded here only.

    Deleting a member never rewrites the chats they had: AgentHandover keeps the name it was given.
    """

    __tablename__ = "team_members"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120))
    wati_email: Mapped[str | None] = mapped_column(String(255))  # WATI login: assigns the chat to that operator
    wati_team: Mapped[str | None] = mapped_column(String(120))  # WATI team name, spelled as in WATI
    note: Mapped[str | None] = mapped_column(String(255))  # "Sales, mornings" - for whoever is assigning
    active: Mapped[bool] = mapped_column(Boolean, default=True)  # off = keep the record, stop offering them
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class NewCustomer(Base):
    """A number that signed up through a workflow (the "numbers not in your customer list" trigger).

    Kept apart from `customers` on purpose: that table is replaced by every sync of the customer
    Excel, and it is what decides who may see orders - nothing a stranger types into a workflow may
    ever grant that."""

    __tablename__ = "new_customers"
    phone_e164: Mapped[str] = mapped_column(String(15), primary_key=True)
    whatsapp_name: Mapped[str | None] = mapped_column(String(255))
    details: Mapped[str] = mapped_column(Text, default="{}")  # the answers they gave, as JSON
    workflow_key: Mapped[str | None] = mapped_column(String(60))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class QuestionPreset(Base):
    """A question the owner saved to reuse: offered under "What are you asking?" in every workflow."""

    __tablename__ = "question_presets"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(40))
    spec: Mapped[str] = mapped_column(Text)  # the question's settings as JSON (see workflow/presets.py)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ======================= people, sign-in and the activity trail =======================
ROLES = ("owner", "admin", "agent")


class User(Base):
    """Someone who signs in to the dashboard.

    owner / admin: phone number + password + a one-time code (WhatsApp, email as the fallback).
    agent: their user ID + password, and they only ever see the chats handed to them.
    An agent is linked to a TeamMember, which is what a hand-over is assigned to."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(10), index=True)  # owner | admin | agent
    username: Mapped[str] = mapped_column(String(60), unique=True)  # an agent's sign-in ID; admins may use it too
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(15), unique=True)  # admins sign in with it
    email: Mapped[str | None] = mapped_column(String(255))
    password_hash: Mapped[str] = mapped_column(String(255))
    team_member_id: Mapped[int | None] = mapped_column(Integer, index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime)
    known_devices: Mapped[str] = mapped_column(Text, default="[]")  # JSON: fingerprints seen at sign-in
    must_change_password: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime)


class AuthSession(Base):
    """A signed-in browser. Only a hash of the token is stored, so a copy of the database cannot be
    used to sign in."""

    __tablename__ = "auth_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    revoked: Mapped[bool] = mapped_column(Boolean, default=False, index=True)


class OtpChallenge(Base):
    """A one-time code waiting to be typed in: to finish an admin sign-in, or to approve one
    dangerous action (bot live/offline, restore, removing a user...). Only a hash of the code is kept."""

    __tablename__ = "otp_challenges"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # random, given to the browser
    user_id: Mapped[int] = mapped_column(Integer, index=True)
    purpose: Mapped[str] = mapped_column(String(40))  # login | action:<name>
    code_hash: Mapped[str] = mapped_column(String(64))
    channel: Mapped[str | None] = mapped_column(String(20))  # whatsapp | email | console
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    ip: Mapped[str | None] = mapped_column(String(45))


class ActivityLog(Base):
    """Every action, by anyone or anything: who, when, from where, what, and what changed.

    Append-only: nothing in the app updates or deletes a row. Each row also carries a hash of itself
    chained to the row before (`prev_hash`), so an edit made straight in the database breaks the chain
    and the Activity page says so."""

    __tablename__ = "activity_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, index=True)
    actor: Mapped[str] = mapped_column(String(120))  # a person's name, or "system" / "webhook" / "customer"
    role: Mapped[str | None] = mapped_column(String(10))
    ip: Mapped[str | None] = mapped_column(String(45))
    user_agent: Mapped[str | None] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(20), index=True)  # auth | settings | bot | data | chat | security | system | api
    action: Mapped[str] = mapped_column(String(80), index=True)
    target: Mapped[str | None] = mapped_column(String(255))
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    detail: Mapped[str] = mapped_column(Text, default="{}")  # JSON: before / after / request ...
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))


ALERT_TOPICS = ("data_failure", "data_recovered", "wati_status", "security", "bot_mode", "backup", "staff", "system",
                "order_updates")


class AlertRecipient(Base):
    """An address that receives alert emails, and which kinds (topics, a JSON list of ALERT_TOPICS)."""

    __tablename__ = "alert_recipients"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True)
    name: Mapped[str | None] = mapped_column(String(120))
    topics: Mapped[str] = mapped_column(Text, default="[]")
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class EmailLog(Base):
    """Every email the app tried to send, and whether it went."""

    __tablename__ = "email_log"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    recipients: Mapped[str] = mapped_column(Text)
    topic: Mapped[str | None] = mapped_column(String(30))
    subject: Mapped[str] = mapped_column(String(255))
    ok: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)


class WatiStatusEvent(Base):
    """Each time the WATI connection changed state (up / down / simulated), and why."""

    __tablename__ = "wati_status_events"
    id: Mapped[int] = mapped_column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    state: Mapped[str] = mapped_column(String(12))  # up | down | degraded | simulated
    reason: Mapped[str | None] = mapped_column(Text)


class TemplateBroadcast(Base):
    """One approved WhatsApp template sent to many customers, and how each send went.

    `results` is a JSON list of {phone, name, state, error} where state is sent | failed | skipped;
    a running broadcast is updated as it goes, so the page can show progress."""

    __tablename__ = "template_broadcasts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    template: Mapped[str] = mapped_column(String(120))
    language: Mapped[str | None] = mapped_column(String(20))
    params: Mapped[str] = mapped_column(Text, default="{}")  # JSON: variable -> value, may use {customer_name}
    status: Mapped[str] = mapped_column(String(12), default="running")  # running | done | stopped | interrupted
    total: Mapped[int] = mapped_column(Integer, default=0)
    sent: Mapped[int] = mapped_column(Integer, default=0)
    failed: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    results: Mapped[str] = mapped_column(Text, default="[]")
    created_by: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class OrderUpdate(Base):
    """One order line whose watched details changed (or that is new), and what was done about it:
    the WhatsApp template sent to its customer by services/auto_updates.py.

    status: sent (handed to a broadcast; per-number results are in that broadcast) | held (waiting for a
    person: too many changes in one refresh, or sending is set to manual) | queued (waiting for the
    daily send) | replaced (a newer change of the line went in the daily send instead) | discarded |
    no_number (no customer number to send to, or only test numbers get updates yet) | repeat (the same
    change was already sent) | failed."""

    __tablename__ = "order_updates"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    source: Mapped[str] = mapped_column(String(30), default="order refresh")
    so_no: Mapped[str] = mapped_column(String(50), index=True)
    po_no: Mapped[str | None] = mapped_column(String(50))
    fg_item_code: Mapped[str | None] = mapped_column(String(50))
    customer_name: Mapped[str | None] = mapped_column(String(255))
    is_new: Mapped[bool] = mapped_column(Boolean, default=False)
    changes: Mapped[str] = mapped_column(Text, default="[]")  # JSON: [{field, label, old, new}]
    signature: Mapped[str] = mapped_column(String(64), index=True)  # the line + its new values, to never send one change twice
    status: Mapped[str] = mapped_column(String(12), default="held", index=True)
    detail: Mapped[str | None] = mapped_column(Text)
    order_id: Mapped[int | None] = mapped_column(Integer)  # the line's id when it was sent
    broadcast_id: Mapped[int | None] = mapped_column(Integer, index=True)
    handled_by: Mapped[str | None] = mapped_column(String(120))


class OrderDigestItem(Base):
    """One order line waiting for, or carried by, a customer's night digest (services/order_digest.py).

    A line that changed outside the sending hours is not sent on its own to a customer on the digest
    list; it waits here, and at the digest time every waiting line of that number goes out together in
    one template. status: pending | sent | failed | dropped (the line left the order table)."""

    __tablename__ = "order_digest_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    phone_e164: Mapped[str] = mapped_column(String(15), index=True)
    update_id: Mapped[int] = mapped_column(Integer, index=True)
    so_no: Mapped[str] = mapped_column(String(50))
    po_no: Mapped[str | None] = mapped_column(String(50))
    fg_item_code: Mapped[str | None] = mapped_column(String(50))
    status_text: Mapped[str | None] = mapped_column(String(255))  # the new status when it changed, if the line is gone by then
    status: Mapped[str] = mapped_column(String(10), default="pending", index=True)
    detail: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime)
    broadcast_id: Mapped[int | None] = mapped_column(Integer, index=True)


class WatiCredit(Base):
    """The WATI account's credit balance each time it was read (services/wati_credits.py): the
    balance history, and from it how much was spent and topped up each day."""

    __tablename__ = "wati_credits"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    credit: Mapped[float] = mapped_column(Float, default=0)
    welcome_credit: Mapped[float] = mapped_column(Float, default=0)
    free_left: Mapped[int | None] = mapped_column(Integer)  # free conversations left
    currency: Mapped[str | None] = mapped_column(String(10))
    auto_charge: Mapped[bool | None] = mapped_column(Boolean)


class PaidSend(Base):
    """One WhatsApp template this site handed to WATI: the messages WATI charges for. Kept apart from
    the chat log, which is cleaned up after a while, so the credits page can always show them."""

    __tablename__ = "paid_sends"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    template: Mapped[str] = mapped_column(String(120))
    category: Mapped[str] = mapped_column(String(20), default="")  # UTILITY | MARKETING | AUTHENTICATION | ""
    source: Mapped[str] = mapped_column(String(60), default="")  # the broadcast name WATI was given
