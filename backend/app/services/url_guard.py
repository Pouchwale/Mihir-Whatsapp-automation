"""Addresses the owner types for the order report and the customer list must be on the public internet.

The server runs inside a hosting provider's network: a mistyped or pasted URL could otherwise reach the
provider's metadata service or another private service. Every hop is checked, redirects included, so a
public address cannot bounce the request inward. Local runs (APP_MODE=dev) may use local addresses."""
from __future__ import annotations

import asyncio

import httpx

from ..config import get_settings
from .workflow.actions import check_url


class PrivateAddress(RuntimeError):
    pass


async def _check(request: httpx.Request) -> None:
    if get_settings().is_dev:
        return
    problem = await asyncio.to_thread(check_url, str(request.url))
    if problem:
        raise PrivateAddress(problem.replace("Workflows may", "Data sources may"))


HOOKS = {"request": [_check]}
