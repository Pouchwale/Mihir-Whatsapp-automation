"""A share link that a person can open, turned into a link a program can download.

Dropbox, Google Drive, OneDrive and SharePoint all hand out links meant for a browser: they answer
with a preview PAGE, not the file. Pasted straight into the bot, the import fails with something like
"not a zip file", which says nothing about what to fix.

Every one of them also has a direct-download form, and it is only a query parameter or a different
path away. So the owner pastes the link they were given - "share -> copy link", read-only, no app
keys, no tokens - and this turns it into the one that returns bytes.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

DRIVE_FILE = re.compile(r"/file/d/([A-Za-z0-9_-]{10,})")
DOC_ID = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]{10,})")


def direct(url: str) -> tuple[str, str]:
    """(url to download, what was changed). The note is empty when the link was already direct."""
    raw = (url or "").strip()
    if not raw.lower().startswith(("http://", "https://")):
        return raw, ""
    parts = urlsplit(raw)
    host = (parts.hostname or "").lower()
    query = dict(parse_qsl(parts.query, keep_blank_values=True))

    # ---- Dropbox ----
    if host.endswith("dropbox.com"):
        if query.get("dl") == "1":
            return raw, ""
        query["dl"] = "1"
        query.pop("raw", None)
        return _rebuilt(parts, query), "Dropbox link set to download the file (dl=1) instead of showing its page"
    if host.endswith("dropboxusercontent.com"):
        return raw, ""

    # ---- Google Drive / Sheets ----
    if host.endswith("drive.google.com"):
        found = DRIVE_FILE.search(parts.path) or (None if "id" not in query else None)
        file_id = found.group(1) if found else query.get("id", "")
        if file_id:
            return (f"https://drive.google.com/uc?export=download&id={file_id}",
                    "Google Drive link set to download the file directly")
        return raw, ""
    if host.endswith("docs.google.com") and DOC_ID.search(parts.path):
        sheet_id = DOC_ID.search(parts.path).group(1)
        return (f"https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx",
                "Google Sheet set to export as Excel")

    # ---- OneDrive / SharePoint ----
    if host.endswith(("onedrive.live.com", "1drv.ms")) or "sharepoint.com" in host:
        if query.get("download") == "1":
            return raw, ""
        query["download"] = "1"
        return _rebuilt(parts, query), "OneDrive/SharePoint link set to download the file (download=1)"

    return raw, ""


def refuse(url: str) -> str:
    """A link that cannot work whatever we do to it, said before anything is downloaded."""
    parts = urlsplit((url or "").strip())
    host = (parts.hostname or "").lower()
    if host.endswith("dropbox.com") and "/scl/fo/" in parts.path:
        return ("that is a link to a Dropbox FOLDER, not to a file. Open the folder in Dropbox, share the Excel file "
                "itself (Share -> Copy link), and paste that link here instead.")
    if host.endswith("dropbox.com") and "/scl/fi/" in parts.path and "rlkey" not in dict(parse_qsl(parts.query)):
        # Dropbox's newer links only work with their ?rlkey=... part; without it Dropbox answers with
        # its "Log in to Dropbox" page, which then fails as a "corrupt Excel file".
        return ("that Dropbox link is missing its ?rlkey=... part, so Dropbox asks for a login instead of sending the "
                "file. In Dropbox choose Share -> Copy link and paste the WHOLE link, including everything after "
                "the '?' (it looks like ...xlsx?rlkey=abc123&dl=0).")
    if host.endswith("drive.google.com") and "/drive/folders/" in parts.path:
        return ("that is a link to a Google Drive FOLDER, not to a file. Open the folder, share the Excel file itself, "
                "and paste that link here instead.")
    return ""


def is_share_link(url: str) -> bool:
    """A link to a cloud drive's share page, as opposed to an API that may legitimately answer in HTML."""
    host = (urlsplit((url or "").strip()).hostname or "").lower()
    return (host.endswith(("dropbox.com", "dropboxusercontent.com", "drive.google.com", "docs.google.com",
                           "onedrive.live.com", "1drv.ms")) or "sharepoint.com" in host)


def looks_like_a_web_page(body: bytes, content_type: str | None) -> bool:
    """Did we get a page instead of a file? Either the server said so, or the bytes start like HTML."""
    if "html" in (content_type or "").lower():
        return True
    head = body[:400].lstrip().lower()
    return head.startswith((b"<!doctype html", b"<html", b"<?xml version=\"1.0\" encoding=\"utf-8\"?><html"))


def page_instead_of_file(url: str) -> str:
    """What to tell the owner when a share link answered with a page."""
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("dropbox.com"):
        return ("Dropbox answered with a web page instead of the file. That happens when the link needs a password, "
                "has expired, or is set to 'only people invited'. Open the file in Dropbox, choose Share -> Copy link, "
                "make sure it says 'Anyone with the link can view', and paste it here again.")
    if "google.com" in host:
        return ("Google answered with a web page instead of the file. Open the file in Drive, choose Share -> General "
                "access -> 'Anyone with the link', then paste the link here again.")
    if "sharepoint.com" in host or "onedrive" in host or "1drv.ms" in host:
        return ("OneDrive/SharePoint answered with a web page instead of the file. Share the file with 'Anyone with "
                "the link' and paste that link here again.")
    return ("That link answered with a web page instead of a file. It probably needs a login, or it points at a "
            "preview page rather than the file itself.")


def _rebuilt(parts, query: dict) -> str:
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))
