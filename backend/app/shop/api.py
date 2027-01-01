"""The Pouchwale Mini shop hands its order updates over here (messages.py).

  POST /api/shop/messages          one message to send; the same id again changes nothing
  POST /api/shop/messages/status   what became of up to 100 messages
  GET  /api/shop/ping              is the key right, and who gets messages

Every call needs `Authorization: Bearer <SHOP_API_KEY>`. The key opens nothing else, and no login of the
dashboard opens these addresses."""
from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints, ValidationError

from .. import security
from ..config import get_settings
from . import messages

MAX_BODY = 16 * 1024
MAX_WRONG_KEYS = 20  # from one address, in GUESS_SECONDS
GUESS_SECONDS = 10
MAX_ADDRESSES = 10_000
_guesses: dict[str, deque[float]] = defaultdict(deque)


def _may_guess(client_ip: str) -> bool:
    """One more wrong key from this address. The right key is never counted."""
    now, q = time.monotonic(), _guesses[client_ip]
    while q and q[0] < now - GUESS_SECONDS:
        q.popleft()
    if len(q) < MAX_WRONG_KEYS:
        q.append(now)
        return True
    if len(_guesses) > MAX_ADDRESSES:
        _guesses.clear()
    return False


async def require_shop(request: Request) -> None:
    want = get_settings().shop_api_key.strip()
    if not want:
        raise HTTPException(503, "The shop connection is not set up on this server.")
    kind, _, got = (request.headers.get("authorization") or "").partition(" ")
    if kind.lower() != "bearer" or not hmac.compare_digest(got.strip().encode(), want.encode()):
        if not _may_guess(security.client_ip(request)):
            raise HTTPException(429, "Too many wrong keys.")
        raise HTTPException(401, "That key is not right.")


router = APIRouter(prefix="/api/shop", dependencies=[Depends(require_shop)])


class MessageIn(BaseModel):
    id: UUID
    phone: str = Field(max_length=20)
    template: str = Field(max_length=120)
    language: str = Field("en", max_length=20)
    params: dict[Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_]{1,40}$")],
                 Annotated[str, StringConstraints(max_length=1000)]] = Field(default_factory=dict, max_length=20)
    expires_at: AwareDatetime


class StatusIn(BaseModel):
    ids: list[UUID] = Field(max_length=100)


async def _read(request: Request, model: type[BaseModel]):
    """Read here and not by FastAPI, which would take in the whole body before the key is checked."""
    raw = bytearray()
    async for piece in request.stream():
        raw += piece
        if len(raw) > MAX_BODY:
            raise HTTPException(413, "That is too long.")
    try:
        return model.model_validate_json(bytes(raw))
    except ValidationError as e:
        first = e.errors()[0]
        raise HTTPException(422, f"{'.'.join(str(x) for x in first['loc']) or 'body'}: {first['msg']}") from e


@router.post("/messages")
async def hand_in(request: Request):
    body: MessageIn = await _read(request, MessageIn)
    until: datetime = body.expires_at.astimezone(timezone.utc).replace(tzinfo=None)
    try:
        known, state = await messages.accept(id=str(body.id), phone=body.phone, template=body.template,
                                                language=body.language, params=body.params, expires_at=until)
    except messages.Refused as e:
        raise HTTPException(e.status, e.detail) from e
    if known is not None:
        return {"id": str(body.id), "state": state, "error": known.error}
    return JSONResponse({"id": str(body.id), "state": state}, status_code=202)


@router.post("/messages/status")
async def status(request: Request):
    body: StatusIn = await _read(request, StatusIn)
    return {"messages": await messages.states([str(i) for i in body.ids])}


@router.get("/ping")
async def ping():
    s = get_settings()
    return {"ok": True, "audience": s.shop_audience, "wati": not s.wati_mocked}
