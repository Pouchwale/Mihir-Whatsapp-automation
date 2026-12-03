import pytest
import respx
from httpx import Response

from app.adapters import HttpSource, map_rows
from app.adapters.orders_base import resolve_headers
from app.adapters.parsers import detect_format, parse
from app.config import DEFAULT_COLUMN_MAP, get_settings
from tests.conftest import FIXTURES as FX  # generated dummy orders, never the owner's live files


def _load(fmt: str):
    body = (FX / f"orders_dummy.{fmt}").read_bytes()
    return body


@pytest.mark.parametrize("fmt", ["json", "csv", "xlsx", "html"])
def test_all_formats_identical(fmt):
    ref = map_rows(parse(_load("json"), "json"), DEFAULT_COLUMN_MAP).rows
    body = _load(fmt)
    detected = detect_format(None, f"orders.{fmt}", body)
    assert detected == fmt
    got = map_rows(parse(body, detected), DEFAULT_COLUMN_MAP)
    assert not got.missing
    assert [r.__dict__ for r in got.rows] == [r.__dict__ for r in ref]
    assert len(got.rows) == 10
    # trailing space preserved through every parser
    assert any(r.customer_name == "Patel Agro Industries " for r in got.rows)


def test_detect_by_content_type_and_sniff():
    assert detect_format("application/json; charset=utf-8", None, b"") == "json"
    assert detect_format("text/csv", None, b"") == "csv"
    assert detect_format("text/html", None, b"") == "html"
    assert detect_format("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", None, b"") == "xlsx"
    assert detect_format(None, None, b"  [{\"a\":1}]") == "json"
    assert detect_format(None, None, b"<html><table>") == "html"
    assert detect_format(None, None, b"PK\x03\x04") == "xlsx"
    assert detect_format(None, None, b"a,b\n1,2") == "csv"


def test_json_shapes():
    assert len(parse(b'[{"SO No":"1","Customer Name":"A","Real Status (PPC)":"x"}]', "json")) == 1
    assert len(parse(b'{"result":[{"SO No":"1"}]}', "json")) == 1
    assert len(parse(b'{"d":{"results":[{"SO No":"1"}]}}', "json")) == 1
    rows = parse(b'[["SO No","Customer Name"],["1","A"]]', "json")
    assert rows == [{"SO No": "1", "Customer Name": "A"}]
    rows = parse(b'{"SO No":["1","2"],"Customer Name":["A","B"]}', "json")
    assert rows[1] == {"SO No": "2", "Customer Name": "B"}


def test_header_fallback_and_missing():
    headers = ["so no", "customer name", "REAL STATUS (PPC)"]
    resolved, warnings, missing = resolve_headers(headers, DEFAULT_COLUMN_MAP)
    assert not missing and resolved["so_no"] == "so no" and warnings
    resolved, warnings, missing = resolve_headers(["Order", "Name"], DEFAULT_COLUMN_MAP)
    assert set(missing) == {"so_no", "customer_name", "real_status"}
    mr = map_rows([{"Order": "1"}], DEFAULT_COLUMN_MAP)
    assert mr.missing and mr.rows == []


def test_numeric_cells_become_clean_strings():
    mr = map_rows([{"SO No": 45231.0, "Customer Name": "A ", "Real Status (PPC)": " x "}], DEFAULT_COLUMN_MAP)
    assert mr.rows[0].so_no == "45231"
    assert mr.rows[0].customer_name == "A "  # never trimmed
    assert mr.rows[0].real_status == "x"


@pytest.mark.asyncio
@pytest.mark.parametrize("where", ["header", "query", "bearer"])
async def test_http_source_api_key_placement(where, monkeypatch):
    monkeypatch.setenv("ORDERS_SOURCE", "http")
    monkeypatch.setenv("ORDERS_API_URL", "https://api.example.com/orders")
    monkeypatch.setenv("ORDERS_API_KEY", "sekret")
    monkeypatch.setenv("ORDERS_API_KEY_IN", where)
    monkeypatch.setenv("ORDERS_API_KEY_NAME", "X-API-Key" if where == "header" else "apikey")
    get_settings.cache_clear()
    try:
        s = get_settings()
        with respx.mock(assert_all_called=True) as mock:
            route = mock.get("https://api.example.com/orders").mock(return_value=Response(200, content=_load("csv"), headers={"content-type": "text/csv"}))
            fr = await HttpSource(s).fetch()
        req = route.calls.last.request
        if where == "header":
            assert req.headers["X-API-Key"] == "sekret"
        elif where == "bearer":
            assert req.headers["Authorization"] == "Bearer sekret"
        else:
            assert "apikey=sekret" in str(req.url)
        assert len(fr.raw_rows) == 10 and "(csv" in fr.description
    finally:
        get_settings.cache_clear()


# ---------------- found by running a real endpoint through every format and request type ----------------
@pytest.mark.asyncio
async def test_a_key_in_the_url_keeps_the_urls_own_parameters():
    """httpx replaces a URL's query string when params= is passed: ?company=...&page=1 was dropped."""
    s = get_settings().model_copy(update={
        "orders_source": "http", "orders_api_url": "https://api.example.com/orders?company=pouchwale&page=1",
        "orders_api_method": "GET", "orders_api_key": "sekret", "orders_api_key_in": "query",
        "orders_api_key_name": "apikey", "orders_format": "auto"})
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(url__startswith="https://api.example.com/orders").mock(
            return_value=Response(200, content=_load("json"), headers={"content-type": "application/json"}))
        fr = await HttpSource(s).fetch()
    params = dict(route.calls.last.request.url.params)
    assert params == {"company": "pouchwale", "page": "1", "apikey": "sekret"}
    assert len(fr.raw_rows) == 10


def test_json_behind_a_byte_order_mark_is_still_json():
    body = b"\xef\xbb\xbf" + _load("json")
    assert detect_format("application/octet-stream", "https://api.example.com/export", body) == "json"
    assert len(parse(body, "json")) == 10


def test_json_with_a_second_list_beside_the_records_is_read_the_right_way_round():
    import json

    rows = parse(_load("json"), "json")
    got = parse(json.dumps({"payload": rows, "warnings": ["late"]}).encode(), "json")
    assert got == rows
    assert parse(b'{"SO No": ["1", "2"], "Customer Name": ["A", "B"]}', "json")[1] == {"SO No": "2", "Customer Name": "B"}


def test_an_empty_response_is_no_rows_not_a_missing_column():
    mr = map_rows([], DEFAULT_COLUMN_MAP)
    assert mr.missing == [] and mr.rows == [] and mr.warnings == ["the source returned no rows"]


def test_a_body_that_is_not_its_format_says_so_in_words():
    from app.adapters.parsers import parse_explained

    with pytest.raises(ValueError) as e:
        parse_explained(_load("csv"), "json", detected=False, content_type="text/csv; charset=utf-8")
    msg = str(e.value)
    assert "is set to JSON" in msg and "text/csv" in msg and "Detect automatically" in msg


# ---------------- an HTML report page, the shapes real PPC/ERP pages come in ----------------
HEAD = ["SO No", "PO No", "FG Item Code", "FG Description", "Customer Name", "Connection Status", "Real Status (PPC)"]
ROW_A = ["45231", "PO-7781", "FG-1001", "Pouch 500g", "Shree Packaging Pvt Ltd", "CONN-A", "In Production"]
ROW_B = ["45240", "PO-8801", "FG-2001", "Spice pouch", "Mehta Foods", "CONN-B", "Ready for Dispatch"]
MATCHED = list(DEFAULT_COLUMN_MAP.values())


def _tr(cells, tag="td") -> str:
    return "<tr>" + "".join(f"<{tag}>{c}</{tag}>" for c in cells) + "</tr>"


def _page(inner: str) -> bytes:
    return f"<!doctype html><html><body>{inner}</body></html>".encode()


def _sos(body: bytes) -> list[str]:
    rows = parse(body, "html", None, MATCHED)
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert not mr.missing, mr.missing
    return [r.so_no for r in mr.rows]


def test_a_report_title_above_the_headings_is_not_mistaken_for_them():
    """The commonest shape of all: "Order Status Report - 16/09/2026" in a row of its own."""
    body = _page(f'<table><tr><td colspan="7"><b>Order Status Report</b></td></tr>'
                 f'<tr><td colspan="7">16/09/2026</td></tr>{_tr(HEAD, "th")}{_tr(ROW_A)}{_tr(ROW_B)}</table>')
    assert _sos(body) == ["45231", "45240"]


def test_the_data_table_is_found_inside_a_layout_table():
    inner = f'<table>{_tr(HEAD, "th")}{_tr(ROW_A)}{_tr(ROW_B)}</table>'
    assert _sos(_page(f'<table class="layout"><tr><td>{inner}</td></tr></table>')) == ["45231", "45240"]


def test_a_navigation_table_with_more_rows_does_not_win():
    """Row count decides nothing: the table carrying the matched column names is the data."""
    nav = "<table>" + "".join(_tr([f"Menu {i}"]) for i in range(30)) + "</table>"
    data = f'<table>{_tr(HEAD, "th")}{_tr(ROW_A)}{_tr(ROW_B)}</table>'
    assert _sos(_page(nav + data)) == ["45231", "45240"]


def test_nbsp_padding_never_reaches_the_customer_name():
    """&nbsp; is padding. Left in, the name would not match the SAP list byte-for-byte and the
    customer would be told their own order is not theirs."""
    padded = [c.replace(" ", "&nbsp;") if c == ROW_A[4] else c for c in ROW_A]
    rows = parse(_page(f'<table>{_tr([h + "&nbsp;" for h in HEAD], "th")}{_tr(padded)}{_tr(ROW_B)}</table>'),
                 "html", None, MATCHED)
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert mr.rows[0].customer_name == "Shree Packaging Pvt Ltd"


def test_a_line_break_in_a_cell_becomes_a_space_not_a_joined_word():
    broken = [ROW_A[0], ROW_A[1], ROW_A[2], "Pouch 500g<br>matte, zipper", ROW_A[4], ROW_A[5], ROW_A[6]]
    rows = parse(_page(f'<table>{_tr(HEAD, "th")}{_tr(broken)}</table>'), "html", None, MATCHED)
    assert map_rows(rows, DEFAULT_COLUMN_MAP).rows[0].fg_description == "Pouch 500g matte, zipper"


def test_two_columns_with_the_same_heading_keep_the_first():
    body = _page(f'<table>{_tr(HEAD + ["Customer Name"], "th")}{_tr(ROW_A + ["ignored"])}</table>')
    rows = parse(body, "html", None, MATCHED)
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert mr.rows[0].customer_name == "Shree Packaging Pvt Ltd"
    assert "Customer Name (2)" in rows[0]


def test_a_spanned_cell_does_not_shift_the_columns_after_it():
    spanned = (f'<tr><td>{ROW_B[0]}</td><td colspan="2">{ROW_B[1]}</td><td>{ROW_B[3]}</td>'
               f"<td>{ROW_B[4]}</td><td>{ROW_B[5]}</td><td>{ROW_B[6]}</td></tr>")
    rows = parse(_page(f'<table>{_tr(HEAD, "th")}{spanned}</table>'), "html", None, MATCHED)
    mr = map_rows(rows, DEFAULT_COLUMN_MAP)
    assert (mr.rows[0].so_no, mr.rows[0].customer_name, mr.rows[0].real_status) == ("45240", "Mehta Foods", "Ready for Dispatch")


def test_an_html_page_with_no_table_says_so():
    with pytest.raises(ValueError, match="no <table>"):
        parse(_page("<h1>500 - Internal Server Error</h1>"), "html")


def test_an_html_report_still_reads_without_a_column_map_to_go_on():
    """The Test button runs before anything is matched, and has to show the columns anyway."""
    rows = parse(_page(f'<table>{_tr(HEAD, "th")}{_tr(ROW_A)}</table>'), "html")
    assert list(rows[0]) == HEAD and rows[0]["SO No"] == "45231"
