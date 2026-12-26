"""Message processing pipeline, spec section 6.

audio? -> WATI getMedia -> STT -> text
tapped list row / button -> its title becomes the text
text -> intent -> state machine -> reply template (+ menu options) -> WATI send -> log
"""
from __future__ import annotations

import json
import traceback
from dataclasses import dataclass
from datetime import timedelta

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import MessageLog, Session, utcnow
from . import alerts, bot_mode, handover, intent, rate_limit, replies, repeat, stt
from .menus import Options
from .state_machine import get_or_create_session, step
from .verify import find_customer
from .wati import WatiError, WatiRejected, wati
from .workflow import runtime as workflows

log = structlog.get_logger(__name__)


class ReplyNotSent(Exception):
    """WhatsApp (WATI) could not be reached or refused the reply. Raised instead of carrying on, so the
    conversation does not move on as if the customer had been answered: the queue undoes this
    message's changes and tries it again later (transient) or reports it (refused)."""

    def __init__(self, error: Exception) -> None:
        super().__init__(str(error))
        self.transient = isinstance(error, WatiError)

AUDIO_TYPES = {"audio", "voice", "ptt"}
# Message types WATI may use for a tapped interactive option (checked case-insensitively)
INTERACTIVE_TYPES = {"interactive", "button", "buttons", "list", "list_reply", "button_reply", "quick_reply", "interactive_reply"}


@dataclass
class ProcessResult:
    phone: str
    inbound_text: str | None
    transcript: str | None
    reply_text: str | None
    outcome: str
    step_after: str | None
    parsed: dict | None = None
    options: dict | None = None
    replies: list[str] | None = None  # every bot message sent for this inbound message, in order


def selection_title(payload: dict) -> str | None:
    """The title of a tapped list row / button, checking every field name WATI / Cloud API are known to use."""
    for key in ("listReply", "buttonReply", "interactiveButtonReply", "quickReplyButton", "list_reply", "button_reply", "buttonText"):
        v = payload.get(key)
        if isinstance(v, dict):
            t = v.get("title") or v.get("text") or v.get("id")
            if t:
                return str(t)
        elif isinstance(v, str) and v.strip():
            return v.strip()
    inter = payload.get("interactive")
    if isinstance(inter, dict):
        for key in ("list_reply", "button_reply", "listReply", "buttonReply"):
            v = inter.get(key)
            if isinstance(v, dict):
                t = v.get("title") or v.get("text") or v.get("id")
                if t:
                    return str(t)
    return None


def extract_message(payload: dict) -> tuple[str, str, str | None, str | None]:
    """Returns (phone, msg_type, text, media_file)."""
    phone = str(payload.get("waId") or payload.get("whatsappNumber") or "").strip()
    msg_type = str(payload.get("type") or "text").lower()
    text = payload.get("text")
    picked = selection_title(payload)
    if picked and (msg_type in INTERACTIVE_TYPES or not text):
        text = picked
        msg_type = "interactive"
    media = payload.get("data") if msg_type in AUDIO_TYPES else None
    return phone, msg_type, (str(text) if text is not None else None), (str(media) if media else None)


async def _log_out(db: AsyncSession, phone: str, text: str, outcome: str, step_after: str | None, options: Options | None = None) -> None:
    db.add(
        MessageLog(
            phone_e164=phone, direction="out", msg_type=(options.kind if options else "text"), text=text, outcome=outcome,
            step_after=step_after, options=json.dumps(options.to_dict(), ensure_ascii=False) if options else None,
        )
    )


async def _offline_note(db: AsyncSession, phone: str, text: str | None) -> str | None:
    """Bot OFFLINE: one short "our team will reply" note per conversation window, never one per
    message - the same once-only rule as the too-many-messages reply. A customer on the list is
    greeted by name; a number that is not gets the new-number version. Nothing else happens: the
    conversation does not move on, so it starts cleanly once the bot is Live again."""
    settings = get_settings()
    if settings.offline_reply != "send" or not phone:
        return None
    since = utcnow() - timedelta(minutes=settings.session_timeout_min)
    already = await db.scalar(select(func.count(MessageLog.id)).where(
        MessageLog.phone_e164 == phone, MessageLog.direction == "out", MessageLog.outcome == "bot_offline",
        MessageLog.created_at >= since))
    if already:
        return None
    customer = await find_customer(db, phone)
    session = await db.get(Session, phone)
    lang = (session.language if session is not None and session.lang_chosen and session.language in replies.LANGS
            else intent.detect_language(text or "")) or "en"
    if customer is not None:
        reply = replies.build("bot_offline", replies.ReplyContext(support=settings.support_contact,
                                                                  customer_name=customer.customer_name), lang)
    else:
        reply = replies.build("bot_offline_new", replies.ReplyContext(support=settings.support_contact), lang)
    try:
        with bot_mode.offline_notice():
            await wati.send_text(phone, reply)
    except Exception as e:  # noqa: BLE001 - the note is a courtesy; its failure must not look like a crash
        log.warning("offline_note_failed", phone_e164=phone, error=str(e))
        return None
    await _log_out(db, phone, reply, "bot_offline", None)
    return reply


def _workflow_result(handled, phone: str, text: str | None, transcript: str | None, msg_type: str,
                     in_row: MessageLog | None, bound) -> ProcessResult:
    """A message a workflow answered. Its replies are already sent and logged by the runtime."""
    step_after = workflows.step_label(handled.key)
    last = handled.messages[-1] if handled.messages else None
    if in_row:
        in_row.outcome = handled.code
        in_row.step_after = step_after
        if msg_type == "interactive":
            in_row.msg_type = "interactive"
            in_row.text = text
    bound.info("processed_by_workflow", workflow=handled.key, outcome=handled.code, messages=len(handled.messages))
    return ProcessResult(phone, text, transcript, last.text if last else None, handled.code, step_after,
                         options=last.options.to_dict() if last and last.options else None,
                         replies=[m.text for m in handled.messages])


async def process_payload(db: AsyncSession, payload: dict, message_log_id: int | None = None) -> ProcessResult:
    settings = get_settings()
    phone, msg_type, text, media = extract_message(payload)
    bound = log.bind(phone_e164=phone, wati_msg_id=payload.get("id"))
    transcript: str | None = None
    in_row = await db.get(MessageLog, message_log_id) if message_log_id else None

    try:
        # A person has this chat (an Assign step, or "Hand to a person" in the dashboard): the bot says
        # nothing at all until it is handed back. The message is still in the chat log.
        with_agent = await handover.active(db, phone) if phone else None
        if with_agent is not None:
            with_agent.last_message_at = utcnow()
            if in_row:
                in_row.outcome = "with_agent"
            bound.info("with_agent", assignee=with_agent.assignee)
            return ProcessResult(phone, text, None, None, "with_agent", None)
        # Bot OFFLINE (Settings -> bot switch): only test numbers are answered. The message is logged,
        # nothing is sent and the conversation does not move on, so it starts cleanly once Live again.
        if not bot_mode.may_answer(phone):
            if in_row:
                in_row.outcome = "bot_offline"
            bound.info("bot_offline_not_answered")
            note = await _offline_note(db, phone, text)
            return ProcessResult(phone, text, None, note, "bot_offline", None, replies=[note] if note else None)
        allowed, just_exceeded = await rate_limit.check(db, phone, upto=in_row)
        if not allowed:
            bound.warning("rate_limited")
            reply = replies.build("rate_limited", replies.ReplyContext(support=settings.support_contact), "en") if just_exceeded else None
            if reply:
                await wati.send_text(phone, reply)
                await _log_out(db, phone, reply, "rate_limited", None)
            if in_row:
                in_row.outcome = "rate_limited"
            return ProcessResult(phone, text, None, reply, "rate_limited", None)

        # The customer tapped "See my updates" on a night digest: the orders of that digest, one per
        # line. Only that exact button, and only for a number that got a digest lately (see
        # order_digest.answer_tap); every other message goes on below exactly as before.
        if msg_type in INTERACTIVE_TYPES:
            from . import order_digest

            listing = await order_digest.answer_tap(db, phone, text)
            if listing:
                await wati.send_text(phone, listing)
                await _log_out(db, phone, listing, "digest_list", None)
                if in_row:
                    in_row.outcome = "digest_list"
                bound.info("digest_list_sent")
                return ProcessResult(phone, text, None, listing, "digest_list", None, replies=[listing])

        from_audio = msg_type in AUDIO_TYPES
        voice_blocked = False  # a voice note arrived but speech-to-text is off / not configured
        if from_audio:
            try:
                audio = await wati.get_media(media or "")
                transcript = await stt.transcribe(audio, filename=(media or "voice.ogg").split("/")[-1])
                text = transcript
                if in_row:
                    in_row.transcript = transcript
            except stt.SttUnavailable as e:
                # Never guess at a number we could not hear: that would look up someone else's order.
                voice_blocked, from_audio, text = True, False, None
                bound.info("voice_note_not_transcribed", reason=str(e))
                if settings.voice_notes:  # asked for, but cannot work -> a real misconfiguration
                    await alerts.notify_throttled("voice_notes_broken", "Voice notes are on but cannot be transcribed", str(e), level="warning")

        # The session is loaded first so the parser knows the step: while the bot asks for an item,
        # an unprefixed number means an item, not an order. A tapped option is an exact string the
        # regex already understands, so it never needs the AI call.
        session = await get_or_create_session(db, phone)
        # Every message restarts the idle clock, even one that changes nothing else in the session
        # (Contact us from the menu): "updated_at" only moves on its own when a column changes, and
        # a customer still talking must never be sent back to the greeting as if they had gone away.
        session.updated_at = utcnow()
        # Two switches (top bar): the Workflow bot and the order-status bot. Test numbers always get both.
        bot_on = bot_mode.bot_answers(phone)
        # Live workflows get the first look (the order is in workflow/runtime.py). With none switched
        # on this is one cached lookup, and everything below runs exactly as it always has.
        if bot_mode.workflows_answer(phone) and (not voice_blocked or not bot_on):
            handled = await workflows.handle(db, session, phone, None if voice_blocked else text, payload,
                                             bot_on=bot_on)
            if handled is not None:
                return _workflow_result(handled, phone, text, transcript, msg_type, in_row, bound)
        if not bot_on:
            # The order-status bot is switched off and no workflow took the message: the one "our team
            # will reply" note, as when everything is Offline - never the bot's menu.
            if in_row:
                in_row.outcome = "bot_offline"
            bound.info("order_bot_off_not_answered")
            note = await _offline_note(db, phone, text)
            return ProcessResult(phone, text, transcript, note, "bot_offline", None, replies=[note] if note else None)
        parsed = await intent.parse(text or "", allow_ai=(msg_type != "interactive"), step=session.step)
        # one customer message can produce several bot messages (greeting, then the language question)
        outcomes = await step(db, session, parsed, from_audio, voice_blocked=voice_blocked)

        sent: list[str] = []
        for outcome in outcomes:
            if outcome.code == "menu":  # live workflows can add their own row to the main menu
                outcome.options = await workflows.main_menu(outcome.options, outcome.language, phone, db)
            if outcome.code == "repeat_stopped" and repeat.hand_to_person():
                # asked the same thing once too often: your team takes it from here, and the bot is quiet
                await handover.start(db, phone, "", "the same request over and over")
            reply = replies.build(outcome.template, outcome.ctx, outcome.language)
            await wati.send_options(phone, reply, outcome.options)
            await _log_out(db, phone, reply, outcome.code, session.step, outcome.options)
            sent.append(reply)
        last = outcomes[-1]
        if in_row:
            in_row.outcome = last.code
            in_row.step_after = session.step
            if msg_type == "interactive":
                in_row.msg_type = "interactive"
                in_row.text = text
        bound.info("processed", outcome=last.code, step=session.step, intent=parsed.intent, source=parsed.source,
                   messages=len(sent), menu=last.options.kind if last.options else None)
        return ProcessResult(
            phone, text, transcript, sent[-1], last.code, session.step,
            parsed={"intent": parsed.intent, "so_no": parsed.so_no, "po_no": parsed.po_no, "fg_code": parsed.fg_code,
                    "bare_codes": parsed.bare_codes, "language": parsed.language, "source": parsed.source},
            options=last.options.to_dict() if last.options else None,
            replies=sent,
        )
    except (WatiError, WatiRejected) as e:
        # The reply did not go out. Carrying on would leave the bot believing the customer was
        # answered while they got nothing - and a "service down" note would fail the same way.
        bound.warning("reply_not_sent", error=str(e))
        raise ReplyNotSent(e) from e
    except Exception as e:  # noqa: BLE001 - never leave the customer hanging
        bound.error("processing_failed", error=str(e), tb=traceback.format_exc())
        await alerts.notify_throttled("processing_failed", "Message processing failed",
                                      f"phone={phone} msg={payload.get('id')}\n{e}\n{traceback.format_exc()[-1500:]}",
                                      min_interval_s=120, topic="system")
        reply = replies.build("service_down", replies.ReplyContext(support=settings.support_contact), "en")
        try:
            if phone:
                await wati.send_text(phone, reply)
                await _log_out(db, phone, reply, "service_down", None)
        except Exception as e2:  # noqa: BLE001
            bound.error("service_down_send_failed", error=str(e2))
        if in_row:
            in_row.outcome = "service_down"
        return ProcessResult(phone, text, transcript, reply, "service_down", None)
