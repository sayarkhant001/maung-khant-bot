"""
Google Drive payment screenshot evidence uploader.

Supports three upload modes (checked in priority order):
1. Google Apps Script Web App (`DRIVE_WEBAPP_URL` env var or `system_config["drive_webapp_url"]`):
   Runs under the spreadsheet owner's personal Google Drive quota (recommended for
   personal @gmail.com accounts, since GCP service accounts have 0 GB Drive quota).
2. Google Drive API v3 via OAuth 2.0 user refresh token (`GOOGLE_OAUTH_CLIENT_ID`,
   `GOOGLE_OAUTH_CLIENT_SECRET`, `GOOGLE_OAUTH_REFRESH_TOKEN`, optional `GOOGLE_DRIVE_FOLDER_ID`).
3. Google Drive API v3 via Service Account (`GOOGLE_SERVICE_ACCOUNT_JSON_BASE64`) into a
   Google Workspace Shared Drive folder (`GOOGLE_DRIVE_FOLDER_ID` env var or
   `system_config["drive_folder_id"]`).

Never raises unhandled exceptions so order submission & admin alerts are never blocked.
"""
from __future__ import annotations

import base64
import json
import os
import re
from datetime import datetime
from typing import Any, Dict, Optional

import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials as UserCredentials
from google.oauth2.service_account import Credentials as SACredentials

DEFAULT_FOLDER_NAME = "Khant Bot Payment Screenshots"

_cached_folder_id: Optional[str] = None


def _cfg(env_key: str, sheet_key: str = "") -> str:
    val = (os.getenv(env_key) or "").strip()
    if val or not sheet_key:
        return val
    try:
        from lib import sheets
        return (sheets.get_config(sheet_key, "") or "").strip()
    except Exception:
        return ""


def _detect_ext_and_mime(image_bytes: bytes, file_path: str = "") -> tuple[str, str]:
    lp = (file_path or "").lower()
    if image_bytes.startswith(b"\x89PNG") or lp.endswith(".png"):
        return "png", "image/png"
    if image_bytes.startswith(b"RIFF") and b"WEBP" in image_bytes[:16]:
        return "webp", "image/webp"
    return "jpg", "image/jpeg"


def _build_filename(
    order_id: str,
    payment_method: str,
    username: str,
    ext: str,
) -> str:
    safe_order = re.sub(r"[^A-Za-z0-9_-]", "", str(order_id or "order")) or "order"
    safe_method = re.sub(r"[^A-Za-z0-9_-]", "", str(payment_method or "payment").replace(" ", "")) or "payment"
    safe_user = re.sub(r"[^A-Za-z0-9_.-]", "", str(username or "user").lstrip("@")) or "user"
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    return f"{safe_order}_{safe_method}_{safe_user}_{ts}.{ext}"


def _upload_via_webapp(
    webapp_url: str,
    secret: str,
    folder_id: str,
    filename: str,
    mime_type: str,
    image_bytes: bytes,
    order_id: str,
) -> Dict[str, Any]:
    payload = {
        "secret": secret,
        "folderId": folder_id,
        "folderName": DEFAULT_FOLDER_NAME,
        "filename": filename,
        "mimetype": mime_type,
        "orderId": str(order_id),
        "file": base64.b64encode(image_bytes).decode("ascii"),
    }
    resp = requests.post(webapp_url, json=payload, timeout=12, allow_redirects=True)
    if resp.status_code != 200:
        return {"ok": False, "provider": "webapp", "error": f"HTTP {resp.status_code}: {resp.text[:200]}"}
    try:
        data = resp.json()
    except Exception:
        return {"ok": False, "provider": "webapp", "error": f"Non-JSON response: {resp.text[:200]}"}
    if data.get("status") != "success":
        return {"ok": False, "provider": "webapp", "error": str(data.get("message") or data)}
    return {
        "ok": True,
        "provider": "webapp",
        "file_id": str(data.get("fileId", "")),
        "file_url": str(data.get("fileUrl", "")),
        "folder_id": str(data.get("folderId", "")),
        "error": "",
    }


def _get_or_create_folder_drive_v3(token: str, folder_name: str) -> Optional[str]:
    global _cached_folder_id
    if _cached_folder_id:
        return _cached_folder_id
    hdr = {"Authorization": f"Bearer {token}"}
    q = (
        f"name = '{folder_name}' and "
        "mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    )
    r = requests.get(
        "https://www.googleapis.com/drive/v3/files",
        headers=hdr,
        params={"q": q, "fields": "files(id,name)", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"},
        timeout=8,
    )
    if r.status_code == 200:
        files = r.json().get("files") or []
        if files:
            _cached_folder_id = files[0]["id"]
            return _cached_folder_id
    r_create = requests.post(
        "https://www.googleapis.com/drive/v3/files",
        headers={**hdr, "Content-Type": "application/json"},
        params={"supportsAllDrives": "true"},
        json={"name": folder_name, "mimeType": "application/vnd.google-apps.folder"},
        timeout=8,
    )
    if r_create.status_code == 200:
        _cached_folder_id = r_create.json().get("id")
        return _cached_folder_id
    return None


def _upload_via_drive_v3(
    token: str,
    folder_id: str,
    filename: str,
    mime_type: str,
    image_bytes: bytes,
    provider_name: str,
) -> Dict[str, Any]:
    hdr = {"Authorization": f"Bearer {token}"}
    if not folder_id and provider_name == "oauth":
        folder_id = _get_or_create_folder_drive_v3(token, DEFAULT_FOLDER_NAME) or ""

    meta: Dict[str, Any] = {"name": filename}
    if folder_id:
        meta["parents"] = [folder_id]

    files = {
        "metadata": ("metadata", json.dumps(meta), "application/json; charset=UTF-8"),
        "file": (filename, image_bytes, mime_type),
    }
    resp = requests.post(
        "https://www.googleapis.com/upload/drive/v3/files",
        headers=hdr,
        params={
            "uploadType": "multipart",
            "supportsAllDrives": "true",
            "fields": "id,webViewLink",
        },
        files=files,
        timeout=10,
    )
    if resp.status_code != 200:
        return {"ok": False, "provider": provider_name, "error": f"Drive HTTP {resp.status_code}: {resp.text[:250]}"}
    data = resp.json()
    fid = data.get("id", "")
    url = data.get("webViewLink") or (f"https://drive.google.com/file/d/{fid}/view" if fid else "")
    return {
        "ok": True,
        "provider": provider_name,
        "file_id": fid,
        "file_url": url,
        "folder_id": folder_id,
        "error": "",
    }


def _get_oauth_token() -> Optional[str]:
    cid = _cfg("GOOGLE_OAUTH_CLIENT_ID")
    csec = _cfg("GOOGLE_OAUTH_CLIENT_SECRET")
    rtok = _cfg("GOOGLE_OAUTH_REFRESH_TOKEN", "google_oauth_refresh_token")
    if not (cid and csec and rtok):
        return None
    try:
        import lib.sheets  # noqa: F401
    except Exception:
        pass
    creds = UserCredentials(
        token=None,
        refresh_token=rtok,
        token_uri="https://oauth2.googleapis.com/token",
        client_id=cid,
        client_secret=csec,
        scopes=["https://www.googleapis.com/auth/drive.file"],
    )
    creds.refresh(Request())
    return creds.token


def _get_sa_token() -> Optional[str]:
    b64 = (os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON_BASE64") or "").strip()
    if not b64:
        return None
    try:
        import lib.sheets  # noqa: F401
    except Exception:
        pass
    info = json.loads(base64.b64decode(b64).decode("utf-8"))
    creds = SACredentials.from_service_account_info(info, scopes=["https://www.googleapis.com/auth/drive"])
    creds.refresh(Request())
    return creds.token


def upload_payment_screenshot(
    image_bytes: bytes,
    order_id: str,
    payment_method: str = "",
    username: str = "",
    file_path: str = "",
) -> Dict[str, Any]:
    """Upload payment screenshot bytes to configured Google Drive folder."""
    if not image_bytes:
        return {"ok": False, "provider": "none", "file_url": "", "error": "Empty image bytes"}

    ext, mime_type = _detect_ext_and_mime(image_bytes, file_path)
    filename = _build_filename(order_id, payment_method, username, ext)
    folder_id = _cfg("GOOGLE_DRIVE_FOLDER_ID", "drive_folder_id")

    # 1. Google Apps Script Web App (uses spreadsheet owner's personal Drive quota)
    webapp_url = _cfg("DRIVE_WEBAPP_URL", "drive_webapp_url")
    if webapp_url:
        try:
            secret = _cfg("DRIVE_WEBAPP_SECRET", "drive_webapp_secret")
            res = _upload_via_webapp(webapp_url, secret, folder_id, filename, mime_type, image_bytes, order_id)
            if res.get("ok"):
                return res
            print(f"[drive] Webapp upload failed: {res.get('error')}")
        except Exception as e:
            print(f"[drive] Webapp exception: {e}")

    # 2. OAuth2 user refresh token
    try:
        oauth_tok = _get_oauth_token()
        if oauth_tok:
            res = _upload_via_drive_v3(oauth_tok, folder_id, filename, mime_type, image_bytes, "oauth")
            if res.get("ok"):
                return res
            print(f"[drive] OAuth upload failed: {res.get('error')}")
    except Exception as e:
        print(f"[drive] OAuth exception: {e}")

    # 3. Service Account (works if GOOGLE_DRIVE_FOLDER_ID is inside a Workspace Shared Drive)
    if folder_id:
        try:
            sa_tok = _get_sa_token()
            if sa_tok:
                res = _upload_via_drive_v3(sa_tok, folder_id, filename, mime_type, image_bytes, "service_account")
                if res.get("ok"):
                    return res
                print(f"[drive] Service account upload failed: {res.get('error')}")
                return {**res, "file_url": ""}
        except Exception as e:
            print(f"[drive] Service account exception: {e}")
            return {"ok": False, "provider": "service_account", "file_url": "", "error": str(e)}

    return {
        "ok": False,
        "provider": "none",
        "file_url": "",
        "error": "Drive upload destination not configured (set DRIVE_WEBAPP_URL or Shared Drive GOOGLE_DRIVE_FOLDER_ID)",
    }


def health_check() -> str:
    """Quick readiness check for /api/debug."""
    if _cfg("DRIVE_WEBAPP_URL", "drive_webapp_url"):
        return "CONFIGURED (webapp)"
    if _cfg("GOOGLE_OAUTH_REFRESH_TOKEN", "google_oauth_refresh_token"):
        return "CONFIGURED (oauth)"
    if _cfg("GOOGLE_DRIVE_FOLDER_ID", "drive_folder_id"):
        return "CONFIGURED (folder_id)"
    return "NOT_CONFIGURED (needs DRIVE_WEBAPP_URL or Shared Drive folder)"
