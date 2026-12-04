"""Meta-approved WhatsApp templates.

These are the only messages that reach a customer who has NOT written in the last 24 hours - order
updates, dispatch notices, reminders. Templates are created and approved in WATI; the dashboard only
lists the approved ones and sends them (to one customer, or to many as a broadcast).

The create / delete / preview endpoints below are kept for scripts, but the dashboard no longer offers
them: the business uses only templates WATI has approved.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_db
from ..models import Customer, OrderCache, TemplateBroadcast, User
from ..services import activity, verify, wa_send
from ..services.wati import WatiError, WatiRejected, wati
from .admin import require_admin

router = APIRouter(prefix="/admin/api/wa-templates", dependencies=[Depends(require_admin)])

CATEGORIES = ("UTILITY", "MARKETING", "AUTHENTICATION")
# The codes WhatsApp accepts. Not exhaustive - these are the ones this business actually uses, plus
# the regional variants Meta insists on for English.
LANGUAGES = ("en", "en_US", "en_GB", "hi", "gu", "mr", "ta", "te", "bn", "kn", "ml", "pa")
# Meta's own rule for a template name; rejecting it here saves a round trip and a confusing refusal.
NAME_HELP = "Use lowercase letters, numbers and underscores only, e.g. order_ready."


class HeaderIn(BaseModel):
    type: str = "TEXT"           # TEXT | IMAGE | VIDEO | DOCUMENT
    text: str = ""
    link: str = ""               # a public URL, for the media types


class ButtonIn(BaseModel):
    type: str = "quick_reply"    # quick_reply | url | call
    text: str = ""
    url: str = ""
    phone: str = ""


class CreateIn(BaseModel):
    name: str
    language: str = "en"
    body: str
    category: str = "UTILITY"
    header: HeaderIn | None = None
    footer: str = ""
    buttons: list[ButtonIn] = []
    # Meta reads the template WITH these filled in. Missing examples are a common cause of a
    # rejection that looks inexplicable.
    samples: dict[str, str] = {}


@router.get("")
async def list_templates(refresh: bool = False):
    """Every template in WATI with its state; the dashboard shows the APPROVED ones."""
    data = await wa_send.catalogue(force=refresh)
    return {**data, "waba_id_set": bool(get_settings().wati_waba_id)}


@router.get("/approved")
async def list_approved(refresh: bool = False):
    data = await wa_send.catalogue(force=refresh)
    return {**data, "templates": [t for t in data["templates"] if t["status"] == "APPROVED"]}


class SendIn(BaseModel):
    name: str
    language: str = ""
    params: dict[str, str] = {}


class SendOneIn(SendIn):
    phone: str
    order_id: int | None = None  # the order line whose details fill {so_no}, {real_status} ...


class BroadcastIn(SendIn):
    phones: list[str] = []
    orders: list[int] = []  # order lines instead of numbers, when the values use order details


async def _template(name: str, language: str) -> dict:
    tpl = await wa_send.find(name, language)
    if tpl is None:
        raise HTTPException(404, f"No APPROVED template called {name!r} in WATI. Refresh the list - it may have "
                                 "been renamed, paused or deleted.")
    return tpl


@router.post("/send")
async def send_one(body: SendOneIn, db: AsyncSession = Depends(get_db), user: User | None = Depends(require_admin)):
    """One template to one number, sent by a person: it goes out even while the bot is OFFLINE."""
    tpl = await _template(body.name, body.language)
    r = await wa_send.send(db, body.phone, tpl, body.params, broadcast=f"dashboard-{tpl['name']}", by_person=True,
                           order_id=body.order_id)
    await activity.record("chat", "template_sent", target=r["phone"], ok=r["state"] == "sent",
                          detail={"template": tpl["name"], "params": body.params, "order_id": body.order_id,
                                  "error": r["error"]})
    if r["state"] != "sent":
        raise HTTPException(400, r["error"] or "Not sent.")
    about = f" about SO {r['so_no']}" if r.get("so_no") else ""
    return {"ok": True, "detail": f"Sent {tpl['name']} to {r['phone']}{about}."}


@router.get("/fields")
async def fields():
    """What a template value can be filled with: customer details and order details."""
    return wa_send.fields()


@router.get("/orders")
async def orders(phone: str = "", q: str = "", db: AsyncSession = Depends(get_db)):
    """Order lines to send a template about. With `phone`: that customer's own lines (and who they
    are). Without: every line, searchable, with how many numbers each one would reach."""
    if phone:
        from ..utils.phone import normalize_phone
        pr = normalize_phone(phone)
        c = await db.get(Customer, pr.phone) if pr.ok else None
        if c is None:
            return {"customer": None, "orders": []}
        rows = sorted(await verify.customer_orders(db, c), key=lambda r: (r.so_no, r.fg_item_code or ""))
        return {"customer": {"phone": c.phone_e164, "name": c.customer_name, "code": c.customer_code or ""},
                "orders": [wa_send.order_line(r) for r in rows]}
    stmt = select(OrderCache).order_by(OrderCache.customer_name, OrderCache.so_no, OrderCache.fg_item_code)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(OrderCache.customer_name.ilike(like), OrderCache.so_no.ilike(like),
                              OrderCache.customer_code.ilike(like), OrderCache.real_status.ilike(like),
                              OrderCache.fg_item_code.ilike(like), OrderCache.fg_description.ilike(like)))
    rows = (await db.execute(stmt.limit(500))).scalars().all()
    out = []
    for r in rows:
        line = wa_send.order_line(r)
        line["numbers"] = len(await wa_send.owners(db, r))
        out.append(line)
    total = await db.scalar(select(func.count()).select_from(OrderCache))
    return {"orders": out, "total": total or 0}


@router.get("/recipients")
async def recipients(db: AsyncSession = Depends(get_db)):
    """The customer list, to pick broadcast recipients from."""
    rows = (await db.execute(select(Customer).order_by(Customer.customer_name))).scalars().all()
    return [{"phone": c.phone_e164, "name": c.customer_name, "code": c.customer_code or ""} for c in rows]


@router.post("/broadcasts")
async def start_broadcast(body: BroadcastIn, user: User | None = Depends(require_admin)):
    tpl = await _template(body.name, body.language)
    phones = [p for p in body.phones if str(p).strip()]
    if wa_send.uses_order(body.params):
        if not body.orders:
            raise HTTPException(400, "These values use order details, so tick the order lines to send about.")
        phones = []
    elif body.orders:
        raise HTTPException(400, "None of the values use order details - tick customers instead of order lines.")
    if not phones and not body.orders:
        raise HTTPException(400, "Choose at least one customer or type a number.")
    if len(phones) > wa_send.BROADCAST_MAX or len(body.orders) > wa_send.BROADCAST_MAX:
        raise HTTPException(400, f"At most {wa_send.BROADCAST_MAX} numbers in one broadcast.")
    gaps = [v for v in tpl["variables"] if not str(body.params.get(v) or "").strip()]
    if gaps:
        raise HTTPException(400, "Fill in " + ", ".join("{{" + g + "}}" for g in gaps) + " first.")
    bid = await wa_send.start_broadcast(tpl, body.params, phones, user.name if user else "admin", orders=body.orders)
    await activity.record("bot", "template_broadcast_started", target=tpl["name"],
                          detail={"id": bid, "recipients": len(phones) or len(body.orders), "params": body.params,
                                  "order_lines": len(body.orders)})
    return {"ok": True, "id": bid}


@router.get("/broadcasts")
async def broadcasts(db: AsyncSession = Depends(get_db)):
    return await wa_send.recent_broadcasts(db)


@router.get("/broadcasts/{bid}")
async def broadcast(bid: int, db: AsyncSession = Depends(get_db)):
    b = await db.get(TemplateBroadcast, bid)
    if b is None:
        raise HTTPException(404, "No such broadcast.")
    return wa_send.to_dict(b, with_results=True)


@router.post("/broadcasts/{bid}/stop")
async def stop(bid: int):
    if not wa_send.stop_broadcast(bid):
        raise HTTPException(409, "That broadcast is not running.")
    await activity.record("bot", "template_broadcast_stopped", target=str(bid))
    return {"ok": True}


@router.post("")
async def create_template(body: CreateIn):
    problems = _problems(body)
    if problems:
        return {"ok": False, "detail": problems[0], "problems": problems}
    payload = wati.template_payload(
        body.name.strip(), body.language, body.body, category=body.category,
        header=body.header.model_dump() if body.header else None, footer=body.footer,
        buttons=[b.model_dump() for b in body.buttons], samples=body.samples)
    try:
        result = await wati.create_template(payload)
    except (WatiError, WatiRejected) as e:
        return {"ok": False, "detail": str(e)}
    return {"ok": True, "result": result,
            "detail": "Sent to Meta for review. Approval usually takes minutes but can take a day, "
                      "and the decision is Meta's - this page will show the outcome."}


@router.delete("/{name}")
async def delete_template(name: str, language: str = ""):
    try:
        return {"ok": True, "result": await wati.delete_template(name, get_settings().wati_waba_id, language)}
    except WatiRejected as e:
        raise HTTPException(400, str(e)) from None
    except WatiError as e:
        raise HTTPException(502, f"WATI could not be reached: {e}") from None


@router.post("/preview")
async def preview(body: CreateIn):
    """What the template will look like, and which values it will need each time it is sent."""
    variables = wati.template_variables(body.body)
    filled = body.body
    for v in variables:
        filled = filled.replace("{{" + v + "}}", (body.samples or {}).get(v) or f"[{v}]")
    return {"variables": variables, "problems": _problems(body), "preview": filled,
            "payload": wati.template_payload(
                body.name.strip() or "draft", body.language, body.body, category=body.category,
                header=body.header.model_dump() if body.header else None, footer=body.footer,
                buttons=[b.model_dump() for b in body.buttons], samples=body.samples)}


@router.get("/languages")
async def languages():
    return {"languages": list(LANGUAGES), "categories": list(CATEGORIES)}


def _problems(body: CreateIn) -> list[str]:
    out: list[str] = []
    name = body.name.strip()
    if not name:
        out.append("Give the template a name. " + NAME_HELP)
    elif not all(c.islower() or c.isdigit() or c == "_" for c in name):
        out.append(f"{name!r} is not a usable template name. " + NAME_HELP)
    if not body.body.strip():
        out.append("A template needs some text.")
    if body.category not in CATEGORIES:
        out.append(f"Category must be one of {', '.join(CATEGORIES)}.")
    if len(body.buttons) > 3:
        out.append("WhatsApp allows at most 3 buttons on a template.")
    if "{" in body.body and "{{" not in body.body:
        out.append("Meta templates use {{name}} with double braces, not {name}.")
    if body.language not in LANGUAGES:
        out.append(f"{body.language!r} is not a language code WhatsApp knows, e.g. en, hi, gu, en_US.")

    for b in body.buttons:
        if not b.text.strip():
            out.append("Every button needs a label.")
        elif len(b.text) > 25:
            out.append(f"The button {b.text!r} is too long. Meta allows 25 characters.")
        if b.type == "url" and not b.url.strip():
            out.append(f"The button {b.text!r} is a link button but has no address.")
        if b.type in ("call", "phone") and not b.phone.strip():
            out.append(f"The button {b.text!r} is a call button but has no phone number.")

    if body.header and body.header.type.upper() != "TEXT" and not body.header.link.strip():
        out.append(f"A {body.header.type.lower()} header needs a public link to the file.")

    missing = [v for v in wati.template_variables(body.body) if not (body.samples or {}).get(v, "").strip()]
    if missing:
        # A warning in effect, not a refusal: Meta may still approve it, but it often does not.
        out.append("Give an example value for " + ", ".join(f"{{{{{m}}}}}" for m in missing)
                   + ". Meta reviews the template with the examples filled in, and reviews an "
                     "empty one as the literal text {{" + missing[0] + "}}.")
    return out
