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


@respx.mock
async def test_every_page_is_read_by_following_next_offset():
    def page(request):
        off = int(request.url.params.get("offset", 0))
        rows = [{"SO No.": str(i)} for i in range(off, min(off + 2, 5))]
        return httpx.Response(200, json={"reportId": "r", "rowCount": 5, "rows": rows,
                                         "nextOffset": off + 2 if off + 2 < 5 else None})
    route = respx.get(url__startswith="https://ppc.example/api/data").mock(side_effect=page)
    body, _ = await HttpSource(_settings("https://ppc.example/api/data?reportId=r"))._download_all()
    import json
    doc = json.loads(body)
    assert [r["SO No."] for r in doc["rows"]] == ["0", "1", "2", "3", "4"]
    assert doc["pages"] == 3 and route.call_count == 3
    assert route.calls[1].request.url.params["reportId"] == "r"


@respx.mock
async def test_a_plain_answer_is_left_alone():
    respx.get("https://ppc.example/api/data").mock(return_value=httpx.Response(200, json=[{"a": 1}]))
    body, _ = await HttpSource(_settings("https://ppc.example/api/data"))._download_all()
    assert body == b'[{"a":1}]' or body.replace(b" ", b"") == b'[{"a":1}]'
