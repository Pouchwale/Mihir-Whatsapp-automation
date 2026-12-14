"""Two pieces of plumbing that sit in front of every request.

SecurityHeaders  - tells browsers not to frame the dashboard, not to guess content types, not to leak
                   the address to other sites, to use HTTPS only (in production), and which scripts,
                   styles and fonts the dashboard may load at all.

AuditTrail       - writes every change made through the dashboard API (POST / PUT / PATCH / DELETE,
                   and every export) to the activity log: who, from where, which endpoint, what was
                   sent (secrets masked) and whether it worked. Specific actions also log their own,
                   richer entries; this one makes sure nothing is ever missed.
"""
from __future__ import annotations

import json
import time

from .config import get_settings
from .services import activity

_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob: https:; "
        "media-src 'self' https: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; "
        "form-action 'self'; object-src 'none'")


class SecurityHeaders:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        from .services.preflight import ephemeral_host  # lazy: preflight imports much of the app

        prod = not get_settings().is_dev or bool(ephemeral_host())  # a hosted server is always https
        path = scope.get("path", "")

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() != b"server"]
                headers += [
                    (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"permissions-policy", b"camera=(), microphone=(), geolocation=(), payment=()"),
                    (b"cross-origin-opener-policy", b"same-origin"),
                ]
                if path.startswith("/admin"):
                    headers.append((b"content-security-policy", _CSP.encode()))
                    headers.append((b"cache-control", b"no-store") if "/api/" in path else (b"x-robots-tag", b"noindex"))
                if prod:
                    headers.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


_WRITE = {"POST", "PUT", "PATCH", "DELETE"}
_SKIP = ("/admin/api/auth/",)  # sign-in logs its own entries, with the right person attached
_BODY_MAX = 16 * 1024


def _category(path: str) -> str:
    p = path.removeprefix("/admin/api/").removeprefix("/agent/api/")
    first = p.split("/", 1)[0]
    return {"connections": "settings", "settings": "settings", "templates": "settings", "wa-templates": "chat",
            "workflows": "bot", "bot": "bot", "team": "people", "users": "people", "handovers": "chat",
            "sessions": "chat", "inbox": "chat", "import-customers": "data", "refresh-orders": "data",
            "backups": "data", "test-data": "data", "alerts": "settings", "simulate": "bot"}.get(first, "api")


class AuditTrail:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path: str = scope.get("path", "")
        method: str = scope.get("method", "GET")
        watched = path.startswith(("/admin/api/", "/agent/api/")) and not path.startswith(_SKIP)
        export = method == "GET" and (path.endswith((".csv", ".json")) or "/export" in path or "/download" in path)
        if not watched or (method not in _WRITE and not export):
            return await self.app(scope, receive, send)

        chunks: list[bytes] = []
        size = 0

        async def receive_wrapper():
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                body = message.get("body", b"")
                if size < _BODY_MAX:
                    chunks.append(body[: _BODY_MAX - size])
                size += len(body)
            return message

        status = {"code": 500}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        started = time.monotonic()
        try:
            await self.app(scope, receive_wrapper, send_wrapper)
        finally:
            raw = b"".join(chunks)
            ctype = dict(scope.get("headers") or []).get(b"content-type", b"").decode("latin-1")
            if "multipart" in ctype:
                body: object = {"upload": f"{size} bytes"}
            elif raw:
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = {"text": raw[:500].decode("utf-8", "replace")}
            else:
                body = None
            who = (scope.get("state") or {}).get("actor") or activity.Actor(ip=_ip(scope))
            route = scope.get("route")
            pattern = getattr(route, "path", path)
            await activity.record(
                _category(path), f"{method} {pattern}"[:80], target=path[:255], ok=status["code"] < 400, actor=who,
                detail={"status": status["code"], "query": scope.get("query_string", b"").decode("latin-1")[:300] or None,
                        "body": body, "ms": int((time.monotonic() - started) * 1000)})


def _ip(scope) -> str:
    client = scope.get("client")
    return client[0] if client else ""
