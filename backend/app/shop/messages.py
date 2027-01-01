"""WhatsApp messages the Pouchwale Mini shop hands over (api.py), sent here through WATI.

The shop saves an order update, hands it over with its own id, and asks for the result later.

A customer never gets the same message twice:
  * the shop's id is the primary key, so handing the same message in again changes nothing;
  * a message is marked "sending" and saved BEFORE WATI is called, and only one worker can mark it;
  * it is tried again only when it surely did not go out (no connection, or WATI said "too many").
    After any unclear answer, or a restart in the middle, it is "failed" with `unsure` set.

Delivery reports: WATI's answer to a send carries no message id that its later reports repeat. The
first report that names the number and the template within MATCH_WINDOW of a send belongs to it (normally
"template sent"), and gives the ids that the later reports use.

These go out while the bot is Offline too: that switch is about the bot's own replies, and the shop has
its own. SHOP_AUDIENCE=test keeps them to the test numbers.
"""
from __future__ import annotations

import json
from datetime import timedelta

import structlog
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError

from ..config import get_settings
from ..db import session_scope
from ..models import MessageLog, utcnow
from ..services import bot_mode, wa_send
from ..services.wati import WatiError, WatiRejected, wati
from ..utils.phone import normalize_phone
from .models import ShopMessage

log = structlog.get_logger(__name__)

SOURCE = "pouchwale-mini"  # the broadcast name in WATI, and the source on the WATI credits page
AT_ONCE = 10
RETRY_MINUTES = (1, 5, 15, 60)
STUCK = timedelta(minutes=2)
MATCH_WINDOW = timedelta(minutes=10)
UNSURE = "WATI gave no clear answer. The message may have been sent."
ORDER = {"queued": 0, "sending": 1, "sent": 2, "delivered": 3, "read": 4}
REPORTS = {"templateMessageSent_v2": "sent", "sentMessageDELIVERED_v2": "delivered", "sentMessageREAD_v2": "read",
           "templateMessageFailed": "failed"}
# Every event that only reports on a message WE sent, in both of WATI's spellings.
REPORT_EVENTS = frozenset(REPORTS) | {"templateMessageSent", "sentMessageDELIVERED", "sentMessageREAD", "sentMessageREPLIED",
                                      "sentMessageREPLIED_v2", "sessionMessageSent", "sessionMessageSent_v2"}


class Refused(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status, self.detail = status, detail


# ---------------- handing in ----------------
async def _template(name: str, language: str) -> dict:
    for force in (False, True):  # once more from WATI itself: it may have been approved a moment ago
        got = await wa_send.catalogue(force)
        if not got["ok"]:
            raise Refused(503, "WATI's template list cannot be read right now.")
        rows = [t for t in got["templates"] if t["status"] == "APPROVED" and t["name"] == name]
        if rows:
            return next((t for t in rows if t["language"] == language), rows[0])
    raise Refused(422, f"No approved template called {name} in WATI.")


async def accept(*, id: str, phone: str, template: str, language: str, params: dict[str, str], expires_at) -> tuple[ShopMessage | None, str]:
    """Keep one message for sending: (the one already kept, or None for a new one; its state)."""
    async with session_scope() as db:
        known = await db.get(ShopMessage, id)
    if known is not None:
        return known, known.state
    prefix = get_settings().shop_template_prefix
    if not template.startswith(prefix):
        raise Refused(403, f"The shop may only send templates whose name starts with {prefix}")
    norm = normalize_phone(phone)
    if not norm.ok:
        raise Refused(422, "That is not a phone number.")
    tpl = await _template(template, language)
    params = {k: " ".join(v.split()) for k, v in params.items()}
    gaps = wa_send.missing(tpl, params)
    if gaps:
        raise Refused(422, "No value for " + ", ".join("{{" + g + "}}" for g in gaps) + f" of {template}.")
    extra = [k for k in params if k not in tpl["variables"]]
    if extra:
        raise Refused(422, f"{template} has no " + ", ".join("{{" + k + "}}" for k in extra) + ".")
    try:
        async with session_scope() as db:
            db.add(ShopMessage(id=id, phone_e164=norm.phone, template=tpl["name"], language=tpl["language"],
                               params=json.dumps(params, ensure_ascii=False), expires_at=expires_at))
    except IntegrityError:  # the same message a moment earlier
        async with session_scope() as db:
            known = await db.get(ShopMessage, id)
            return known, known.state
    return None, "queued"


async def states(ids: list[str]) -> list[dict]:
    async with session_scope() as db:
        rows = (await db.execute(select(ShopMessage).where(ShopMessage.id.in_(ids)))).scalars().all()
    return [{"id": m.id, "state": m.state, "error": m.error, "updated_at": m.updated_at.isoformat() + "Z"} for m in rows]


# ---------------- sending ----------------
async def run() -> int:
    """Send what is waiting (jobs/scheduler.py, every few seconds). Returns how many were sent."""
    now = utcnow()
    m = ShopMessage
    async with session_scope() as db:
        await db.execute(update(m).where(m.state == "sending", m.claimed_at < now - STUCK)
                         .values(state="failed", unsure=True, error=UNSURE, updated_at=now))
        await db.execute(update(m).where(m.state == "queued", m.expires_at <= now)
                         .values(state="failed", error="Too late to send.", updated_at=now))
        due = (await db.execute(select(m.id).where(m.state == "queued", m.next_at <= now)
                                .order_by(m.next_at).limit(AT_ONCE))).scalars().all()
    sent = 0
    for mid in due:
        sent += await _send(mid)
    return sent


async def _send(mid: str) -> bool:
    m, now = ShopMessage, utcnow()
    async with session_scope() as db:
        claimed = await db.execute(update(m).where(m.id == mid, m.state == "queued", m.next_at <= now)
                                   .values(state="sending", claimed_at=now, tries=m.tries + 1, updated_at=now))
        if claimed.rowcount != 1:
            return False  # another worker has it
        msg = await db.get(m, mid, populate_existing=True)
    if get_settings().shop_audience != "everyone" and not bot_mode.is_test_number(msg.phone_e164):
        await _finish(mid, "skipped", "The bot sends shop messages to test numbers only for now.")
        return False
    params = json.loads(msg.params)
    try:
        tpl = await _template(msg.template, msg.language or "")
    except Refused as e:
        await (_again(msg, e.detail) if e.status == 503 else _finish(mid, "failed", e.detail))
        return False
    try:
        with bot_mode.shop_message():
            answer = await wati.send_template_message(msg.phone_e164, tpl["name"], wa_send.wati_params(tpl, params), SOURCE)
    except WatiRejected as e:
        await _finish(mid, "failed", str(e).split(" -- ")[0][:300])
        return False
    except WatiError as e:
        if e.not_sent:
            await _again(msg, "WATI could not be reached.")
        else:
            await _finish(mid, "failed", UNSURE, unsure=True)
        return False
    except Exception:  # noqa: BLE001 - whatever it was, WATI may have had the message already
        log.exception("shop_message_send_crashed", id=mid)
        await _finish(mid, "failed", UNSURE, unsure=True)
        return False
    if isinstance(answer, dict) and answer.get("validWhatsAppNumber") is False:
        await _finish(mid, "failed", "This number is not on WhatsApp.")
        return False
    await _finish(mid, "sent")
    async with session_scope() as db:
        db.add(MessageLog(phone_e164=msg.phone_e164, direction="out", msg_type="template",
                          text=f"[{tpl['name']}] {wa_send.preview(tpl, params)}"[:4000], outcome="template", step_after="shop"))
    return True


async def _finish(mid: str, state: str, error: str | None = None, unsure: bool = False) -> None:
    """Only from "sending": a delivery report that overtook WATI's answer is kept."""
    async with session_scope() as db:
        await db.execute(update(ShopMessage).where(ShopMessage.id == mid, ShopMessage.state == "sending")
                         .values(state=state, error=error, unsure=unsure, updated_at=utcnow()))


async def _again(msg: ShopMessage, why: str) -> None:
    if msg.tries > len(RETRY_MINUTES):
        return await _finish(msg.id, "failed", f"{why} Tried {msg.tries} times.")
    now = utcnow()
    async with session_scope() as db:
        await db.execute(update(ShopMessage).where(ShopMessage.id == msg.id, ShopMessage.state == "sending")
                         .values(state="queued", next_at=now + timedelta(minutes=RETRY_MINUTES[msg.tries - 1]), error=why, updated_at=now))


# ---------------- WATI's delivery reports ----------------
async def take_report(db, payload: dict) -> bool:
    """Called for everything WATI posts to the webhook. True: a report about a message WE sent (the shop's or the
    bot's own), so there is nothing in it for the bot."""
    if str(payload.get("eventType") or "").strip() not in REPORT_EVENTS:
        return False
    try:
        await apply_report(db, payload)
        await db.commit()
    except Exception as e:  # noqa: BLE001 - a lost report must not cost us the webhook
        await db.rollback()
        log.error("shop_report_failed", error=type(e).__name__)  # the full text can hold a phone number
    return True


async def apply_report(db, payload: dict) -> bool:
    """Was this report about a shop message? If so its state moves forward, never back."""
    to = REPORTS.get(str(payload.get("eventType") or ""))
    wamid, local = (str(payload.get(k) or "").strip()[:100] for k in ("whatsappMessageId", "localMessageId"))
    if to is None or not (wamid or local):
        return False
    m = ShopMessage
    ids = [c == v for c, v in ((m.wati_msg_id, wamid), (m.wati_local_id, local)) if v]
    # The row is locked until this report is written: "delivered" and "read" often come at the same moment.
    msg = (await db.execute(select(m).where(or_(*ids)).limit(1).with_for_update())).scalar_one_or_none()
    if msg is None:
        phone = normalize_phone(payload.get("waId")).phone
        msg = (await db.execute(
            select(m).where(m.phone_e164 == phone, m.template == str(payload.get("templateName") or ""),
                            m.wati_msg_id.is_(None), m.wati_local_id.is_(None), m.claimed_at >= utcnow() - MATCH_WINDOW,
                            or_(m.state.in_(("sending", "sent")), m.unsure.is_(True)))
            .order_by(m.unsure, m.claimed_at).limit(1).with_for_update())).scalar_one_or_none()
        if msg is None:
            return False
        msg.wati_msg_id, msg.wati_local_id = wamid or None, local or None
        await db.flush()
    error = None
    if to == "failed":
        code = str(payload.get("failedCode") or "").strip()[:20]
        error = str(payload.get("failedDetail") or "WhatsApp could not deliver it.")[:280] + (f" ({code})" if code else "")
    # The database itself checks the step is a forward one. A message that failed for a known reason stays failed.
    limit = ORDER["delivered" if to == "failed" else to]
    await db.execute(update(m).where(m.id == msg.id, or_(m.unsure.is_(True), m.state.in_([s for s, at in ORDER.items() if at < limit])))
                     .values(state=to, unsure=False, error=error, updated_at=utcnow()).execution_options(synchronize_session=False))
    return True
