"""The orders API key is sent as the bare key, and a refused key explains itself without showing the key."""
from types import SimpleNamespace

import httpx
import pytest
import respx

from app.adapters.orders_http import HttpSource, clean_key, urls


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


@respx.mock
async def test_several_reports_are_read_and_joined_into_one_table():
    """Pouches have Panels; labels and sleeves come from another report without that column."""
    def report(request):
        rid = request.url.params["reportId"]
        if rid == "bom-pouch-open":
            rows = [{"SO No.": "1", "Panels": "Front"}, {"SO No.": "2", "Panels": "Back"}]
        else:
            rows = [{"SO No.": "3", "FG Item Code": "FGLA16651"}]
        return httpx.Response(200, json={"rows": rows, "nextOffset": None})
    respx.get(url__startswith="https://ppc.example/api/data").mock(side_effect=report)
    s = _settings("https://ppc.example/api/data?reportId=bom-pouch-open\n"
                  "  https://ppc.example/api/data?reportId=bom-label-sleeve-open \n")
    s.orders_format, s.orders_sheet = "auto", ""
    s.orders_column_map, s.orders_custom_columns = {}, []
    got = await HttpSource(s).fetch()
    assert [r["SO No."] for r in got.raw_rows] == ["1", "2", "3"]
    assert "2 URLs" in got.description

    from app.services import row_filter
    kept = row_filter.apply(got.raw_rows, "Panels", "Front", keep_blank=True)
    assert [r["SO No."] for r in kept.rows] == ["1", "3"]  # the Front pouch and the label


def test_one_url_per_line():
    assert urls(" a\nb  c ") == ["a", "b", "c"] and urls("") == []


def test_four_long_urls_still_fit_in_a_sync_run():
    base = "https://inventory-data-sync.replit.app/api/advanced-api/data?reportId="
    s = _settings("\n".join(base + r for r in ("bom-pouch-open", "bom-pouch-archived",
                                               "bom-label-sleeve-open", "bom-label-sleeve-archived")))
    d = HttpSource(s).describe()
    assert len(d) <= 255 and "4 URLs" in d and "bom-label-sleeve-archived" in d
