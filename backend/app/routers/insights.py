"""Overview: who wrote in, who the bot answered, who a person answered - and the filters to ask.

One query does the counting, grouped by phone number over the chat log, and everything the page shows
(the stat row, the per-day chart, the outcome split, the per-workflow and per-person tables, and the
conversation list itself) is worked out from the same rows. That is on purpose: a page whose headline
number and whose table are two different queries will eventually disagree with itself, and then nobody
trusts either.

Scale here is one business's WhatsApp traffic, so the grouping is done in SQL and the filtering,
sorting and paging in Python. That keeps every filter readable and identical on SQLite and Postgres.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

import structlog
from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import day_of, get_db
from ..models import AgentHandover, Customer, MessageLog, NewCustomer, Session, Workflow, utcnow
from .admin import require_admin

log = structlog.get_logger(__name__)
router = APIRouter(prefix="/admin/api", dependencies=[Depends(require_admin)])

ROWS_MAX = 500  # one page of the conversation list
PEOPLE_MAX = 5000  # the most numbers one range will summarise

# How an outbound message was produced. Everything the bot sends carries one of these outcomes
# (services/processor.py, services/workflow/runtime.py, routers/admin.py reply_as_person).
AGENT_OUTCOMES = ("agent",)
WORKFLOW_OUTCOMES = ("workflow", "workflow_ai")
AI_OUTCOMES = ("workflow_ai",)
# Outcomes that mean the customer did not get what they came for.
PROBLEM_OUTCOMES = ("verify_failed", "mismatch", "not_found", "service_down", "rate_limited", "repeat_stopped")


@dataclass
class Row:
    """One number's whole story inside the chosen dates."""

    phone: str
    first_at: datetime | None = None
    last_at: datetime | None = None
    inbound: int = 0
    outbound: int = 0
    bot: int = 0
    workflow: int = 0
    ai: int = 0
    agent: int = 0
    delivered: int = 0
    problems: int = 0
    voice: int = 0
    last_outcome: str = ""
    workflows: list[str] = field(default_factory=list)

    @property
    def answered_by(self) -> list[str]:
        out = []
        if self.bot:
            out.append("bot")
        if self.workflow:
            out.append("workflow")
        if self.agent:
            out.append("person")
        return out


def _range(days: int, date_from: str | None, date_to: str | None) -> tuple[datetime, datetime, int]:
    """(start, end, days). Dates are read as whole days in the server's own clock, which is what a
    person means by "from the 1st to the 7th"."""
    now = utcnow()
    end = now
    start = now - timedelta(days=max(1, min(days, 365)))
    try:
        if date_from:
            start = datetime.combine(date.fromisoformat(date_from), time.min)
        if date_to:
            end = datetime.combine(date.fromisoformat(date_to), time.max)
    except ValueError:
        pass  # a half-typed date in the box just means "keep the last range"
    if end < start:
        start, end = end, start
    return start, end, max(1, (end - start).days or 1)


def _count(condition) -> object:
    return func.sum(case((condition, 1), else_=0))


async def _rows(db: AsyncSession, start: datetime, end: datetime) -> dict[str, Row]:
    """Every number that wrote in or was written to, counted by how it was answered."""
    m = MessageLog
    out_of = lambda cond: _count((m.direction == "out") & cond)  # noqa: E731 - reads better inline
    stmt = (
        select(
            m.phone_e164,
            func.min(m.created_at), func.max(m.created_at),
            _count(m.direction == "in"), _count(m.direction == "out"),
            out_of(m.outcome.in_(WORKFLOW_OUTCOMES)),
            out_of(m.outcome.in_(AI_OUTCOMES)),
            out_of(m.outcome.in_(AGENT_OUTCOMES)),
            out_of(m.outcome == "status_delivered"),
            out_of(m.outcome.in_(PROBLEM_OUTCOMES)),
            _count((m.direction == "in") & (m.msg_type == "audio")),
        )
        .where(m.created_at >= start, m.created_at <= end)
        .group_by(m.phone_e164)
        .order_by(func.max(m.created_at).desc())
        .limit(PEOPLE_MAX)
    )
    rows: dict[str, Row] = {}
    for phone, first, last, n_in, n_out, wf, ai, agent, delivered, problems, voice in (await db.execute(stmt)).all():
        r = Row(phone=phone, first_at=first, last_at=last, inbound=n_in or 0, outbound=n_out or 0,
                workflow=wf or 0, ai=ai or 0, agent=agent or 0, delivered=delivered or 0,
                problems=problems or 0, voice=voice or 0)
        # "the bot" means the order-status bot itself: what is left once workflows and people are out
        r.bot = max(0, r.outbound - r.workflow - r.agent)
        rows[phone] = r
    if not rows:
        return rows

    # which workflows each number met, from the step recorded on every workflow message ("WF:<key>")
    wf_rows = (await db.execute(
        select(m.phone_e164, m.step_after, func.count(m.id))
        .where(m.created_at >= start, m.created_at <= end, m.step_after.like("WF:%"))
        .group_by(m.phone_e164, m.step_after))).all()
    for phone, step, _n in wf_rows:
        if phone in rows:
            rows[phone].workflows.append(str(step)[3:])

    # the last thing that happened to each number
    last_out = (await db.execute(
        select(m.phone_e164, m.outcome, m.id)
        .where(m.created_at >= start, m.created_at <= end, m.direction == "out", m.outcome.is_not(None))
        .order_by(m.phone_e164, m.id.desc()))).all()
    seen: set[str] = set()
    for phone, outcome, _id in last_out:
        if phone in rows and phone not in seen:
            seen.add(phone)
            rows[phone].last_outcome = outcome or ""
    return rows


def _matches(item: dict, f: dict) -> bool:
    """The filters, in one place, so the table, the totals and the CSV can never disagree."""
    if f["q"]:
        hay = f"{item['phone']} {item['name'] or ''} {item['assignee'] or ''}".casefold()
        if f["q"] not in hay:
            return False
    if f["answered"] == "bot" and not (item["answered_by"] == ["bot"]):
        return False
    if f["answered"] == "person" and "person" not in item["answered_by"]:
        return False
    if f["answered"] == "workflow" and "workflow" not in item["answered_by"]:
        return False
    if f["answered"] == "ai" and not item["ai"]:
        return False
    if f["answered"] == "none" and item["answered_by"]:
        return False
    if f["outcome"] and item["last_outcome"] != f["outcome"]:
        return False
    if f["language"] and item["language"] != f["language"]:
        return False
    if f["known"] == "yes" and not item["known"]:
        return False
    if f["known"] == "no" and item["known"]:
        return False
    if f["handover"] == "now" and not item["with_person_now"]:
        return False
    if f["handover"] == "never" and (item["agent"] or item["with_person_now"]):
        return False
    if f["workflow"] and f["workflow"] not in item["workflows"]:
        return False
    if f["delivered"] == "yes" and not item["delivered"]:
        return False
    if f["delivered"] == "no" and item["delivered"]:
        return False
    if f["problems"] == "yes" and not item["problems"]:
        return False
    return True


SORTS = {
    "recent": lambda i: (i["last_at"] or "", i["phone"]),
    "oldest": lambda i: (i["first_at"] or "", i["phone"]),
    "messages": lambda i: (i["inbound"] + i["outbound"], i["phone"]),
    "delivered": lambda i: (i["delivered"], i["phone"]),
    "name": lambda i: ((i["name"] or "~").casefold(), i["phone"]),
}


async def _build(db: AsyncSession, start: datetime, end: datetime, f: dict) -> dict:
    rows = await _rows(db, start, end)
    phones = set(rows)
    customers = {c.phone_e164: c for c in (await db.execute(select(Customer))).scalars() if c.phone_e164 in phones}
    sessions = {s.phone_e164: s for s in (await db.execute(select(Session))).scalars() if s.phone_e164 in phones}
    handovers = {h.phone_e164: h for h in (await db.execute(select(AgentHandover))).scalars() if h.phone_e164 in phones}
    signups = {n.phone_e164 for n in (await db.execute(select(NewCustomer))).scalars() if n.phone_e164 in phones}
    titles = {w.key: w.title for w in (await db.execute(select(Workflow))).scalars()}

    items: list[dict] = []
    for phone, r in rows.items():
        c, sess, hand = customers.get(phone), sessions.get(phone), handovers.get(phone)
        items.append({
            "phone": phone, "name": c.customer_name if c else None, "known": c is not None,
            "signed_up": phone in signups,
            "language": sess.language if sess else "", "step": sess.step if sess else "",
            "first_at": r.first_at.isoformat() if r.first_at else None,
            "last_at": r.last_at.isoformat() if r.last_at else None,
            "inbound": r.inbound, "outbound": r.outbound, "bot": r.bot, "workflow": r.workflow,
            "ai": r.ai, "agent": r.agent, "delivered": r.delivered, "problems": r.problems, "voice": r.voice,
            "answered_by": r.answered_by, "last_outcome": r.last_outcome,
            "workflows": sorted(set(r.workflows)),
            "workflow_titles": [titles.get(k, k) for k in sorted(set(r.workflows))],
            "with_person_now": bool(hand and hand.active),
            "assignee": (hand.assignee if hand else None) or None,
        })

    kept = [i for i in items if _matches(i, f)]
    kept.sort(key=SORTS.get(f["sort"], SORTS["recent"]), reverse=f["sort"] != "oldest" and f["sort"] != "name")
    return {"items": items, "kept": kept}


@router.get("/insights")
async def insights(
    db: AsyncSession = Depends(get_db),
    days: int = Query(7, ge=1, le=365),
    date_from: str | None = None,
    date_to: str | None = None,
    q: str = "",
    answered: str = "",  # bot | workflow | person | ai | none
    outcome: str = "",
    language: str = "",
    known: str = "",  # yes | no
    handover: str = "",  # now | never
    workflow: str = "",
    delivered: str = "",  # yes | no
    problems: str = "",  # yes
    sort: str = "recent",
    limit: int = Query(50, ge=1, le=ROWS_MAX),
    offset: int = Query(0, ge=0),
):
    """Everything the Overview page shows, for one date range and one set of filters.

    The totals describe the WHOLE range; the list below them describes what the filters kept, and says
    so. A number is counted once, however many messages it sent."""
    start, end, span = _range(days, date_from, date_to)
    f = {"q": q.strip().casefold(), "answered": answered, "outcome": outcome, "language": language,
         "known": known, "handover": handover, "workflow": workflow, "delivered": delivered,
         "problems": problems, "sort": sort}
    built = await _build(db, start, end, f)
    items, kept = built["items"], built["kept"]

    m = MessageLog
    day = day_of(m.created_at)
    per_day_rows = (await db.execute(
        select(day, _count(m.direction == "in"), _count((m.direction == "out") & m.outcome.in_(WORKFLOW_OUTCOMES)),
               _count((m.direction == "out") & m.outcome.in_(AGENT_OUTCOMES)), _count(m.direction == "out"))
        .where(m.created_at >= start, m.created_at <= end).group_by(day).order_by(day))).all()
    per_day = [{"date": str(d), "in": int(n_in or 0), "workflow": int(wf or 0), "person": int(ag or 0),
                "bot": max(0, int(n_out or 0) - int(wf or 0) - int(ag or 0)), "out": int(n_out or 0)}
               for d, n_in, wf, ag, n_out in per_day_rows]
    outcomes = (await db.execute(
        select(m.outcome, func.count(m.id)).where(m.created_at >= start, m.created_at <= end,
                                                  m.direction == "out", m.outcome.is_not(None))
        .group_by(m.outcome).order_by(func.count(m.id).desc()))).all()

    def by(keyfn, source=None) -> list[dict]:
        out: dict[str, dict] = {}
        for i in source if source is not None else items:
            for key in keyfn(i):
                row = out.setdefault(key, {"key": key, "people": 0, "messages": 0, "delivered": 0})
                row["people"] += 1
                row["messages"] += i["inbound"] + i["outbound"]
                row["delivered"] += i["delivered"]
        return sorted(out.values(), key=lambda r: -r["people"])

    titles = {w.key: w.title for w in (await db.execute(select(Workflow))).scalars()}
    workflows = [{**r, "title": titles.get(r["key"], r["key"])} for r in by(lambda i: i["workflows"])]
    people = by(lambda i: [i["assignee"]] if i["assignee"] else [])
    languages = by(lambda i: [i["language"] or "?"])

    totals = {
        "people": len(items),
        "messages_in": sum(i["inbound"] for i in items),
        "messages_out": sum(i["outbound"] for i in items),
        "delivered": sum(i["delivered"] for i in items),
        "bot_only": sum(1 for i in items if i["answered_by"] == ["bot"]),
        "with_workflow": sum(1 for i in items if "workflow" in i["answered_by"]),
        "with_person": sum(1 for i in items if "person" in i["answered_by"]),
        "with_person_now": sum(1 for i in items if i["with_person_now"]),
        "unknown_numbers": sum(1 for i in items if not i["known"]),
        "signed_up": sum(1 for i in items if i["signed_up"]),
        "problems": sum(1 for i in items if i["problems"]),
        "voice": sum(1 for i in items if i["voice"]),
        "kept": len(kept),
    }
    return {
        "range": {"from": start.isoformat(), "to": end.isoformat(), "days": span},
        "totals": totals,
        "per_day": per_day,
        "outcomes": [{"outcome": o, "count": n} for o, n in outcomes],
        "workflows": workflows,
        "team": people,
        "languages": languages,
        "rows": kept[offset:offset + limit],
        "shown": min(limit, max(0, len(kept) - offset)),
        "offset": offset,
        "session_timeout_min": get_settings().session_timeout_min,
    }


@router.get("/insights.csv")
async def insights_csv(
    db: AsyncSession = Depends(get_db),
    days: int = Query(7, ge=1, le=365),
    date_from: str | None = None,
    date_to: str | None = None,
    q: str = "", answered: str = "", outcome: str = "", language: str = "", known: str = "",
    handover: str = "", workflow: str = "", delivered: str = "", problems: str = "", sort: str = "recent",
):
    """The same list the page is showing, as a spreadsheet - every row the filters kept, not one page."""
    start, end, _span = _range(days, date_from, date_to)
    f = {"q": q.strip().casefold(), "answered": answered, "outcome": outcome, "language": language,
         "known": known, "handover": handover, "workflow": workflow, "delivered": delivered,
         "problems": problems, "sort": sort}
    kept = (await _build(db, start, end, f))["kept"]

    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Phone", "Customer", "In your customer list", "Signed up through a workflow", "Language",
                "First message", "Last message", "Messages in", "Messages out", "Answered by",
                "Bot replies", "Workflow replies", "Your team's replies", "Statuses delivered",
                "Problems", "Voice notes", "Workflows", "With a person now", "Assigned to", "Last outcome"])
    for i in kept:
        w.writerow([i["phone"], i["name"] or "", "yes" if i["known"] else "no", "yes" if i["signed_up"] else "no",
                    i["language"], i["first_at"] or "", i["last_at"] or "", i["inbound"], i["outbound"],
                    " + ".join(i["answered_by"]) or "no reply", i["bot"], i["workflow"], i["agent"],
                    i["delivered"], i["problems"], i["voice"], ", ".join(i["workflow_titles"]),
                    "yes" if i["with_person_now"] else "no", i["assignee"] or "", i["last_outcome"]])
    buf.seek(0)
    stamp = utcnow().strftime("%Y-%m-%d")
    return StreamingResponse(iter([buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": f'attachment; filename="conversations-{stamp}.csv"'})
