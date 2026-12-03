"""Google Drive, for the off-site backups. Talks to the Drive REST API directly (no Google SDK).

Set-up, once (System -> Backups explains it on screen too):
  1. Google Cloud console -> create a project -> enable "Google Drive API".
  2. IAM -> Service accounts -> create one -> Keys -> Add key -> JSON. Paste that whole file in Settings.
  3. In Google Drive create a SHARED DRIVE (Google Workspace), add the service account's email to it as
     Content manager, make a folder there and paste the folder's ID (the last part of its address).

Why a Shared Drive: since 2024 a service account has no storage of its own, so it cannot save files
into a folder in somebody's personal "My Drive" - Google refuses with "Service Accounts do not have
storage quota". Files in a Shared Drive belong to the organisation, not to the account, so it works.
"""
from __future__ import annotations

import base64
import json
import time

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ..config import get_settings

API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/drive"
_token_cache: dict = {"key": None, "token": None, "until": 0.0}


class DriveError(Exception):
    pass


def configured(s=None) -> str:
    s = s or get_settings()
    if not s.gdrive_service_account:
        return "No Google service account key is set (System -> Backups)."
    if not s.gdrive_folder_id:
        return "No Google Drive folder ID is set (System -> Backups)."
    return ""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


async def _access_token(s) -> str:
    try:
        info = json.loads(s.gdrive_service_account)
        email, pem = info["client_email"], info["private_key"]
        token_uri = info.get("token_uri") or "https://oauth2.googleapis.com/token"
    except (ValueError, KeyError, TypeError) as e:
        raise DriveError("The service account key is not valid JSON with client_email and private_key.") from e
    cache_key = email + s.gdrive_folder_id
    if _token_cache["key"] == cache_key and time.time() < _token_cache["until"]:
        return _token_cache["token"]
    now = int(time.time())
    header = _b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = _b64(json.dumps({"iss": email, "scope": SCOPE, "aud": token_uri, "iat": now, "exp": now + 3600}).encode())
    try:
        key = serialization.load_pem_private_key(pem.encode(), password=None)
        sig = key.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
    except Exception as e:  # noqa: BLE001
        raise DriveError(f"The private key in the service account file cannot be used: {e}") from e
    assertion = f"{header}.{claims}.{_b64(sig)}"
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.post(token_uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                                          "assertion": assertion})
    if r.status_code != 200:
        raise DriveError(f"Google refused the service account ({r.status_code}): {r.text[:300]}")
    tok = r.json()["access_token"]
    _token_cache.update({"key": cache_key, "token": tok, "until": time.time() + 3000})
    return tok


async def _call(method: str, url: str, s=None, **kw) -> httpx.Response:
    s = s or get_settings()
    problem = configured(s)
    if problem:
        raise DriveError(problem)
    tok = await _access_token(s)
    headers = {"Authorization": f"Bearer {tok}", **kw.pop("headers", {})}
    params = {"supportsAllDrives": "true", **kw.pop("params", {})}
    async with httpx.AsyncClient(timeout=kw.pop("timeout", 120)) as c:
        r = await c.request(method, url, headers=headers, params=params, **kw)
    if r.status_code >= 400:
        text = r.text[:400]
        if "storageQuotaExceeded" in text or "do not have storage quota" in text:
            raise DriveError("Google says the service account has no storage: the folder must be in a SHARED DRIVE, "
                             "with the service account added to that Shared Drive (see System -> Backups).")
        raise DriveError(f"Google Drive {r.status_code}: {text}")
    return r


async def upload(name: str, data: bytes, mime: str = "application/octet-stream", s=None) -> dict:
    s = s or get_settings()
    meta = {"name": name, "parents": [s.gdrive_folder_id]}
    boundary = "pw" + base64.b16encode(name.encode()[:8]).decode()
    body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{json.dumps(meta)}\r\n"
            f"--{boundary}\r\nContent-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--".encode()
    r = await _call("POST", UPLOAD, s, params={"uploadType": "multipart", "fields": "id,name,size,createdTime"},
                    headers={"Content-Type": f"multipart/related; boundary={boundary}"}, content=body, timeout=300)
    return r.json()


async def list_files(prefix: str = "", s=None, limit: int = 500) -> list[dict]:
    s = s or get_settings()
    q = f"'{s.gdrive_folder_id}' in parents and trashed = false"
    if prefix:
        q += f" and name contains '{prefix.replace(chr(39), '')}'"
    out: list[dict] = []
    token = None
    while len(out) < limit:
        params = {"q": q, "fields": "nextPageToken,files(id,name,size,createdTime)", "orderBy": "createdTime desc",
                  "pageSize": "200", "includeItemsFromAllDrives": "true", "corpora": "allDrives"}
        if token:
            params["pageToken"] = token
        r = await _call("GET", f"{API}/files", s, params=params)
        data = r.json()
        out += data.get("files", [])
        token = data.get("nextPageToken")
        if not token:
            break
    return [f for f in out if not prefix or f["name"].startswith(prefix)][:limit]


async def download(file_id: str, s=None) -> bytes:
    r = await _call("GET", f"{API}/files/{file_id}", s, params={"alt": "media"}, timeout=300)
    return r.content


async def delete(file_id: str, s=None) -> None:
    await _call("DELETE", f"{API}/files/{file_id}", s)


async def check(s=None) -> dict:
    """Can we write to the folder? Uploads and deletes a tiny file - the only real proof."""
    s = s or get_settings()
    problem = configured(s)
    if problem:
        return {"ok": False, "detail": problem}
    try:
        r = await _call("GET", f"{API}/files/{s.gdrive_folder_id}", s, params={"fields": "id,name,driveId,mimeType"})
        folder = r.json()
        if folder.get("mimeType") != "application/vnd.google-apps.folder":
            return {"ok": False, "detail": "That ID is not a folder."}
        probe = await upload(".write-test", b"ok", "text/plain", s)
        await delete(probe["id"], s)
    except DriveError as e:
        return {"ok": False, "detail": str(e)}
    except httpx.HTTPError as e:
        return {"ok": False, "detail": f"Cannot reach Google: {e}"}
    note = "" if folder.get("driveId") else (" Warning: this folder is not in a Shared Drive - if Google starts "
                                             "refusing uploads, move it into one.")
    return {"ok": True, "detail": f"Writing to the folder “{folder.get('name')}” works.{note}",
            "folder": folder.get("name"), "shared_drive": bool(folder.get("driveId"))}
