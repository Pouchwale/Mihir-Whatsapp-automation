"""The orders API key is sent as the bare key, and a refused key explains itself without showing the key."""
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.adapters.orders_http import HttpSource, clean_key


@pytest.mark.parametrize("pasted", [
    "abc123XYZ", "  abc123XYZ\n", '"abc123XYZ"', "Bearer abc123XYZ", "X-API-Key: abc123XYZ",
    "x-api-key:abc123XYZ", "Authorization: Bearer abc123XYZ",
])
def test_pasted_extras_are_removed(pasted):
    assert clean_key(pasted, "X-API-Key") == "abc123XYZ"


def _settings(url, key="  Bearer abc123XYZny8E \n", key_in="header"):
    return SimpleNamespace(orders_api_url=url, orders_api_method="GET", orders_api_body="", orders_api_key=key,
                           orders_api_key_in=key_in, orders_api_key_name="X-API-Key ")


@respx.mock
async def test_header_gets_the_clean_key():
    route = respx.get("https://ppc.example/api/data").mock(return_value=httpx.Response(200, text="a,b\n1,2"))
    await HttpSource(_settings("https://ppc.example/api/data"))._download()
    assert route.calls.last.request.headers["X-API-Key"] == "abc123XYZny8E"


@respx.mock
async def test_refused_key_and_placeholder_are_explained():
    respx.get("https://ppc.example/api/data").mock(return_value=httpx.Response(401, json={"error": "bad key"}))
    with pytest.raises(RuntimeError) as e:
        await HttpSource(_settings("https://ppc.example/api/data?reportId=REPORT_ID"))._download()
    msg = str(e.value)
    assert "13-character key ending ny8E" in msg and "header X-API-Key" in msg
    assert "abc123XYZ" not in msg
    assert "placeholder" in msg
