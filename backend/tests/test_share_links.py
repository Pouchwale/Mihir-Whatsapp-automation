"""The customer Excel from a plain share link - no app key, no secret, no refresh token.

A read-only "Share -> Copy link" is what people actually have. It answers with a preview PAGE unless
it is turned into its download form first, and the old failure ("not a zip file") told the owner
nothing. These cover the turning, and what is said when a link cannot work.
"""
from __future__ import annotations

import io

import pytest
import respx
from httpx import Response
from openpyxl import Workbook

from app.config import get_settings
from app.jobs import customer_sync
from app.services import share_links


def book() -> bytes:
    wb = Workbook()
    wb.active.append(["Contact", "Customer Name", "Customer Code"])
    wb.active.append(["918888888888", "Alpha Pouches", "C-100"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.parametrize("given,expected", [
    # Dropbox hands out dl=0 - the page - for both the old /s/ and the new /scl/fi/ links
    ("https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&st=zz&dl=0",
     "https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&st=zz&dl=1"),
    ("https://www.dropbox.com/s/hash/customers.xlsx?dl=0", "https://www.dropbox.com/s/hash/customers.xlsx?dl=1"),
    ("https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9", "https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&dl=1"),
    # already a download link, or already direct: left exactly as it is
    ("https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&dl=1", "https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&dl=1"),
    ("https://dl.dropboxusercontent.com/s/hash/customers.xlsx", "https://dl.dropboxusercontent.com/s/hash/customers.xlsx"),
    ("https://sap.example.com/exports/customers.xlsx", "https://sap.example.com/exports/customers.xlsx"),
    # the others people paste
    ("https://drive.google.com/file/d/1AbCdEfGhIjKl/view?usp=sharing",
     "https://drive.google.com/uc?export=download&id=1AbCdEfGhIjKl"),
    ("https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKl/edit#gid=0",
     "https://docs.google.com/spreadsheets/d/1AbCdEfGhIjKl/export?format=xlsx"),
    ("https://company.sharepoint.com/:x:/s/ops/Eb1/customers.xlsx",
     "https://company.sharepoint.com/:x:/s/ops/Eb1/customers.xlsx?download=1"),
])
def test_a_share_link_becomes_a_download_link(given, expected):
    assert share_links.direct(given)[0] == expected


def test_the_rlkey_is_never_lost():
    """Drop it and Dropbox refuses the download, which would look like a broken link."""
    url, _note = share_links.direct("https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=secret9&dl=0")
    assert "rlkey=secret9" in url


@pytest.mark.parametrize("url,says", [
    ("https://www.dropbox.com/scl/fo/folder1/AAA?rlkey=k&dl=0", "Dropbox FOLDER"),
    ("https://drive.google.com/drive/folders/1AbCd", "Google Drive FOLDER"),
])
def test_a_folder_link_is_refused_before_anything_is_downloaded(url, says):
    assert says in share_links.refuse(url)


def test_a_file_link_is_not_refused():
    assert share_links.refuse("https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k") == ""


@pytest.mark.asyncio
async def test_the_excel_is_read_from_a_dropbox_share_link():
    s = get_settings().model_copy(update={
        "customers_source": "url", "customers_url": "https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&dl=0",
        "customers_url_key": "", "customers_col_contact": "Contact", "customers_col_name": "Customer Name",
        "customers_col_code": "Customer Code", "customers_custom_columns": [], "backup_dir": ""})
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get("https://www.dropbox.com/scl/fi/a1/customers.xlsx").mock(
            return_value=Response(200, content=book(),
                                  headers={"content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}))
        got = await customer_sync.test_connection(s)

    assert dict(route.calls.last.request.url.params)["dl"] == "1"  # the page link was turned into a download
    assert got["ok"] and got["accepted"] == 1
    assert got["sample"][0]["name"] == "Alpha Pouches"
    assert "dl=1" in got["source"] or "download the file" in got["source"]


@pytest.mark.asyncio
async def test_a_link_that_answers_with_a_page_says_what_to_fix():
    s = get_settings().model_copy(update={
        "customers_source": "url", "customers_url": "https://www.dropbox.com/scl/fi/a1/customers.xlsx?rlkey=k9&dl=0",
        "customers_url_key": "", "backup_dir": ""})
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://www.dropbox.com/scl/fi/a1/customers.xlsx").mock(
            return_value=Response(200, html="<!doctype html><html><body>Sign in to Dropbox</body></html>"))
        got = await customer_sync.test_connection(s)

    assert got["ok"] is False
    assert "web page instead of the file" in got["error"] and "Anyone with the link" in got["error"]


@pytest.mark.asyncio
async def test_a_folder_link_is_explained_rather_than_downloaded():
    s = get_settings().model_copy(update={
        "customers_source": "url", "customers_url": "https://www.dropbox.com/scl/fo/folder1/AAA?rlkey=k&dl=0",
        "backup_dir": ""})
    with respx.mock(assert_all_called=False) as mock:
        route = mock.get(url__startswith="https://www.dropbox.com")
        got = await customer_sync.test_connection(s)
    assert got["ok"] is False and "FOLDER" in got["error"]
    assert not route.called  # nothing was fetched at all


@pytest.mark.asyncio
async def test_a_key_in_the_url_never_drops_the_links_own_parameters():
    """A link key and the share link's own rlkey have to travel together."""
    s = get_settings().model_copy(update={
        "customers_source": "url", "customers_url": "https://sap.example.com/export.xlsx?tenant=pouchwale",
        "customers_url_key": "sekret", "customers_url_key_in": "query", "customers_url_key_name": "apikey",
        "customers_col_contact": "Contact", "customers_col_name": "Customer Name", "customers_col_code": "",
        "customers_custom_columns": [], "backup_dir": ""})
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(url__startswith="https://sap.example.com/export.xlsx").mock(
            return_value=Response(200, content=book()))
        got = await customer_sync.test_connection(s)
    assert dict(route.calls.last.request.url.params) == {"tenant": "pouchwale", "apikey": "sekret"}
    assert got["ok"] and got["accepted"] == 1


# ---------------- "Expected BOF record; found b'<!DOCTYP'" ----------------
# A Dropbox link pasted without its ?rlkey= answers with the "Log in to Dropbox" page. Read as Excel
# that page produced xlrd's "Unsupported format, or corrupt file: Expected BOF record", which says
# nothing about the link. These pin the plain-words answer on every path a link can take.

def test_a_dropbox_file_link_without_its_rlkey_is_refused_with_the_fix():
    says = share_links.refuse("https://www.dropbox.com/scl/fi/wp4y/Order-Status_Intern.xlsm")
    assert "rlkey" in says and "WHOLE link" in says
    # the old /s/ links never had an rlkey, and must keep working
    assert share_links.refuse("https://www.dropbox.com/s/hash/customers.xlsx?dl=0") == ""


def test_a_login_page_read_as_excel_says_it_is_a_web_page():
    from app.adapters.parsers import excel_table

    with pytest.raises(ValueError, match="web page, not an Excel file"):
        excel_table.parse(b"<!DOCTYPE html><html><head><title>Log in to Dropbox</title></html>")


def test_a_macro_enabled_workbook_is_read_as_excel():
    from app.adapters.parsers import detect_format

    assert detect_format(None, "https://www.dropbox.com/scl/fi/a1/Order-Status.xlsm?rlkey=k&dl=1", b"") == "xlsx"
    assert detect_format("application/octet-stream", "Order-Status.xlsm", b"PK\x03\x04") == "xlsx"


@pytest.mark.asyncio
async def test_the_order_table_can_come_from_a_dropbox_share_link():
    from app.adapters.orders_http import HttpSource

    s = get_settings().model_copy(update={
        "orders_source": "http", "orders_api_url": "https://www.dropbox.com/scl/fi/a1/orders.xlsx?rlkey=k9&dl=0",
        "orders_api_method": "GET", "orders_api_key": "", "orders_format": "auto"})
    with respx.mock(assert_all_called=True) as mock:
        route = mock.get(url__startswith="https://www.dropbox.com/scl/fi/a1/orders.xlsx").mock(
            return_value=Response(200, content=book(), headers={"content-type": "application/octet-stream"}))
        fr = await HttpSource(s).fetch()
    params = dict(route.calls.last.request.url.params)
    assert params["dl"] == "1" and params["rlkey"] == "k9"
    assert fr.raw_rows and fr.raw_rows[0]["Customer Name"] == "Alpha Pouches"


@pytest.mark.asyncio
async def test_an_order_link_that_answers_with_a_login_page_says_what_to_fix():
    from app.adapters.orders_http import HttpSource

    s = get_settings().model_copy(update={
        "orders_source": "http", "orders_api_url": "https://www.dropbox.com/scl/fi/a1/orders.xlsm?rlkey=k9&dl=0",
        "orders_api_method": "GET", "orders_api_key": "", "orders_format": "xlsx"})
    with respx.mock(assert_all_called=True) as mock:
        mock.get(url__startswith="https://www.dropbox.com").mock(
            return_value=Response(200, html="<!DOCTYPE html><html><title>Log in to Dropbox</title></html>"))
        with pytest.raises(RuntimeError, match="web page instead of the file"):
            await HttpSource(s).fetch()


@pytest.mark.asyncio
async def test_an_order_api_that_answers_in_html_is_still_read_as_a_table():
    """Only share links are second-guessed: a real report endpoint may well send an HTML table."""
    from app.adapters.orders_http import HttpSource

    s = get_settings().model_copy(update={
        "orders_source": "http", "orders_api_url": "https://ppc.example.com/report", "orders_api_method": "GET",
        "orders_api_key": "", "orders_format": "auto"})
    page = ("<!DOCTYPE html><html><body><table><tr><th>SO No</th><th>Customer Name</th><th>Real Status</th></tr>"
            "<tr><td>45231</td><td>Alpha Pouches</td><td>Printing</td></tr></table></body></html>")
    with respx.mock(assert_all_called=True) as mock:
        mock.get("https://ppc.example.com/report").mock(return_value=Response(200, html=page))
        fr = await HttpSource(s).fetch()
    assert fr.raw_rows[0]["SO No"] == "45231"
