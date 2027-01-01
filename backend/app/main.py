from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .db import dispose_db, init_db
from .jobs import customer_sync, order_refresh, queue_worker, scheduler
from .logging_setup import setup_logging
from .middleware import AuditTrail, SecurityHeaders
from .routers import (admin, auth as auth_router, connections, health, insights, system,
                      templates as templates_router, test_data, wa_templates, webhook, workflows)
from .routers import auto_updates as auto_updates_router
from .routers import shop as shop_router
from .routers import status_names as status_names_router
from .routers import wati_credits as wati_credits_router
from .services import activity, alerts, bot_mode, mailer, preflight, settings_store, templates
from .version import VERSION, build

log = structlog.get_logger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static" / "admin"
STATIC_ROOT = STATIC_DIR.resolve()


async def _dev_autoload() -> None:
    """In dev, make `uvicorn` alone enough: load the dummy fixtures if tables are empty."""
    try:
        if await customer_sync.count() == 0:
            await customer_sync.run()
        if await order_refresh.count() == 0:
            await order_refresh.run()
    except Exception as e:  # noqa: BLE001
        log.warning("dev_autoload_failed", error=str(e))


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    s = get_settings()
    # In prod, refuse to serve with an unsafe configuration - an open dashboard or an open webhook is
    # worse than being down. Checked before anything else starts.
    problems = preflight.fatal_problems(s)
    if problems:
        for p in problems:
            log.error("startup_blocked", problem=p)
        if not s.allow_insecure_prod:
            raise RuntimeError(
                "Refusing to start in production mode until these are fixed in backend/.env:\n  - "
                + "\n  - ".join(problems)
                + "\n(Set ALLOW_INSECURE_PROD=true to start anyway - not on a real server.)"
            )
        log.warning("startup_insecure_allowed", count=len(problems))
    await init_db()
    await settings_store.load_from_db()
    await templates.load_from_db()
    await bot_mode.load()
    from .services import auto_updates

    await auto_updates.load()
    from .services import status_names

    await status_names.load()
    from .services import wati_credits

    await wati_credits.load()
    asyncio.create_task(wati_credits.start(read_now=not s.wati_mocked))
    worker = asyncio.create_task(queue_worker.run_forever())
    scheduler.start()
    asyncio.create_task(auto_updates.catch_up_daily())
    info = build()
    await activity.record("system", "server_started", target=f"v{VERSION}", detail={**info, "mode": s.app_mode,
                                                                                    "bot": bot_mode.mode()})
    if not s.is_dev:  # every start is a deploy or a restart: worth knowing, and a surprise one is a warning sign
        await alerts.notify(f"Server started: version {VERSION}",
                            f"The order bot started (commit {info['commit'] or 'unknown'}). Bot is {bot_mode.mode().upper()}. "
                            "If nobody deployed or restarted it, check who has access to the hosting account.",
                            level="warning", topic="security")
    if s.is_dev:
        await _dev_autoload()
    # jobs that fell due while the server slept or restarted (orders, customers, backup, clean-up). On a
    # real server only: a local dev run (and the test suite) loads its fixtures above instead.
    if not s.is_dev or preflight.ephemeral_host():
        asyncio.create_task(scheduler.catch_up())
    log.info("app_started", mode=s.app_mode, wati_mocked=s.wati_mocked, orders_source=s.orders_source, db=s.database_url.split("@")[-1])
    try:
        yield
    finally:
        try:
            await activity.record("system", "server_stopping", target=f"v{VERSION}")
            if not s.is_dev:
                await alerts.notify(f"Server stopping: version {VERSION}",
                                    "The order bot is shutting down (deploy, restart, or someone stopped it). Customers "
                                    "are not answered until it is back.", level="warning", topic="security")
            await asyncio.wait_for(mailer.drain(), timeout=8)
            await activity.flush(5)
        except Exception:  # noqa: BLE001 - shutting down must never hang on an email
            pass
        scheduler.shutdown()
        queue_worker.stop()
        worker.cancel()
        try:
            from .services.wati import close_http
            await close_http()
        except Exception:  # noqa: BLE001
            pass
        await dispose_db()


_startup = get_settings()  # app_mode cannot be changed from the dashboard, so reading it once is safe

# In production the dashboard is served from this same origin, so CORS is not needed at all, and the
# API docs would only advertise the admin surface to strangers.
app = FastAPI(
    title="WhatsApp Order Status Bot",
    version=VERSION,
    lifespan=lifespan,
    # on a hosted server never, even in dev mode: a public map of every admin endpoint helps only an attacker
    docs_url="/docs" if _startup.is_dev and not preflight.ephemeral_host() else None,
    redoc_url=None,
    openapi_url="/openapi.json" if _startup.is_dev and not preflight.ephemeral_host() else None,
)
if _startup.is_dev:
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])
# Outermost first: security headers on every response, then the activity trail around the API.
app.add_middleware(AuditTrail)
app.add_middleware(SecurityHeaders)
app.include_router(webhook.router)
app.include_router(shop_router.router)
app.include_router(auth_router.router)
app.include_router(auth_router.users)
app.include_router(system.router)
app.include_router(health.router)
app.include_router(test_data.router)
app.include_router(admin.router)
app.include_router(insights.router)
app.include_router(templates_router.router)
app.include_router(connections.router)
app.include_router(workflows.router)
app.include_router(wa_templates.router)
app.include_router(auto_updates_router.router)
app.include_router(status_names_router.router)
app.include_router(wati_credits_router.router)


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse("/admin/")


if STATIC_DIR.exists():
    app.mount("/admin/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="admin-assets")

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    @app.get("/admin/{path:path}", include_in_schema=False)
    async def admin_spa(request: Request, path: str = ""):
        if path.startswith("api/"):
            from fastapi import HTTPException

            raise HTTPException(status_code=404)
        # The path is URL-decoded before it gets here, so "..%2f" arrives as "../". Resolve it and
        # serve it only if it is still inside the dashboard folder - otherwise anyone could download
        # backend/.env (WATI token, admin key) with no key at all.
        candidate = (STATIC_DIR / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(STATIC_ROOT):
            # Built files carry a hash in their name, so they never change: keep them a year. Anything
            # else (the icon) is checked again each time.
            hashed = path.startswith("assets/")
            return FileResponse(candidate, headers={
                "Cache-Control": "public, max-age=31536000, immutable" if hashed else "no-cache"})
        if "." in path.rsplit("/", 1)[-1]:
            # a file that is not there (/admin/.env, an old build's script): say so, rather than answer
            # 200 with the dashboard page, which scanners report as an exposed file
            from fastapi import HTTPException

            raise HTTPException(status_code=404)
        # The page itself names the current build's files, so it must never come from a stale cache:
        # after a deploy the old files are gone and a cached page would load a blank dashboard.
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
else:

    @app.get("/admin", include_in_schema=False)
    @app.get("/admin/", include_in_schema=False)
    async def admin_missing():
        return {"detail": "Dashboard not built. Run `npm run build` in /dashboard (outputs to backend/app/static/admin)."}
