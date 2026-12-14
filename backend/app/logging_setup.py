from __future__ import annotations

import logging
import logging.handlers
import re
import sys

import structlog

from .config import get_settings


_SECRET_IN_URL = re.compile(r"((?:token|key|api_key|secret)=)[^&\s\"']+", re.IGNORECASE)


class MaskSecrets(logging.Filter):
    """WATI calls the webhook with ?token=… in the URL, and uvicorn's access log prints whole URLs.
    Anyone who can read the logs could otherwise post fake customer messages."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            args = record.args if isinstance(record.args, tuple) else (record.args,)
            record.args = tuple(_SECRET_IN_URL.sub(r"\1***", a) if isinstance(a, str) else a for a in args)
        if isinstance(record.msg, str):
            record.msg = _SECRET_IN_URL.sub(r"\1***", record.msg)
        return True


def setup_logging() -> None:
    s = get_settings()
    handlers: list[logging.Handler] = []
    # Replies contain Hindi, Gujarati and emoji. A Windows console or a redirected log file often
    # defaults to cp1252, where writing that text raises - and because the log line is written while
    # a message is being processed, the customer would get "service unavailable" instead of a reply.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    level = getattr(logging, s.log_level.upper(), logging.INFO)
    handlers.append(logging.StreamHandler(sys.stdout))
    # A long-running Windows service has nothing rotating its log for it, so do it here.
    if s.log_file:
        path = get_settings().resolve_path(s.log_file)
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                path, maxBytes=max(1, s.log_max_mb) * 1024 * 1024, backupCount=s.log_backups, encoding="utf-8"
            )
        )
    logging.basicConfig(format="%(message)s", level=level, handlers=handlers, force=True)
    for name in ("uvicorn.access", "uvicorn.error", "uvicorn", "httpx"):
        logging.getLogger(name).addFilter(MaskSecrets())
    for noisy in ("httpx", "httpcore", "apscheduler", "aiosqlite"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    renderer = structlog.dev.ConsoleRenderer() if s.is_dev else structlog.processors.JSONRenderer()
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        # Route through stdlib logging so the rotating file handler above receives every line.
        logger_factory=structlog.stdlib.LoggerFactory() if s.log_file else structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
