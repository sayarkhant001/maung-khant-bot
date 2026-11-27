"""
Payment screenshot OCR & transaction field extractor.

Supports:
1. Google Gemini Vision API (GEMINI_API_KEY / GOOGLE_API_KEY env var,
   or service account OAuth if Gemini API is enabled on the GCP project)
2. Google Cloud Vision API TEXT_DETECTION (service account OAuth or
   GOOGLE_VISION_API_KEY) + Myanmar/English receipt text parser

Never raises unhandled exceptions so admin order notifications are never blocked.
"""
from __future__ import annotations

import base64
import json
import os
import re
from typing import Any, Dict, List, Optional

import requests
from google.auth.transport.requests import Request
from google.oauth2.service_account import Credentials

from lib.bot_helpers import escape_md, sanitize_code

_BURMESE_DIGITS = str.maketrans("၀၁၂၃၄၅၆၇၈၉", "0123456789")

_BURMESE_MONTHS = {
    "ဇန်နဝါရီ": "Jan",
    "ဖေဖော်ဝါရီ": "Feb",
    "မတ်": "Mar",
    "ဧပြီ": "Apr",
    "မေ": "May",
    "ဇွန်": "Jun",
    "ဇူလိုင်": "Jul",
    "ဩဂုတ်": "Aug",
    "သြဂုတ်": "Aug",
    "စက်တင်ဘာ": "Sep",
    "အောက်တိုဘာ": "Oct",
    "နိုဝင်ဘာ": "Nov",
    "ဒီဇင်ဘာ": "Dec",
}

_GEMINI_PROMPT = (
    "You are reading a customer's mobile payment receipt screenshot (likely Myanmar mobile banking "
    "such as KBZPay, WavePay, AYA Pay, CB Pay, UAB Pay, or bank transfer, in English or Burmese).\n"
    "Convert any Burmese numerals (၀-၉) to ASCII digits (0-9) and Burmese dates to clear English "
    "date/time format.\n"
    "Return ONLY valid JSON with these exact string keys:\n"
    "{\n"
    '  "payment_method": "Detected payment app/bank name (e.g. KBZPay, WavePay, AYA Pay, CB Pay, or Unknown)",\n'
    '  "transaction_time": "Exact date and time when this transaction was made (e.g. 24 Nov 2026, 9:52 PM or 17/11/2026 12:56:06, or empty string if missing)",\n'
    '  "transaction_no": "Transaction No / ID / Ref No (digits only/alphanumeric, or empty string if missing)",\n'
    '  "amount": "Transfer amount with currency (e.g. 26,000.00 MMK, or empty string if missing)",\n'
    '  "raw_text": "All visible key text lines from the screenshot separated by newlines (including recipient, status, note; max 450 chars)"\n'
    "}"
)


def normalize_burmese_text(text: str) -> str:
    """Convert Burmese digits and month/AM-PM tokens to ASCII-friendly equivalents."""
    if not text:
        return ""
    out = text.translate(_BURMESE_DIGITS)
    for mm, en in _BURMESE_MONTHS.items():
        out = out.replace(mm, en)
    out = out.replace("နံနက်", "AM").replace("မနက်", "AM")
    out = out.replace("ညနေ", "PM").replace("နေ့လယ်", "PM").replace("ည", "PM")
    return out


def _detect_mime_type(image_bytes: bytes, file_path: str = "") -> str:
    lp = (file_path or "").lower()
    if image_bytes.startswith(b"\x89PNG") or lp.endswith(".png"):
        return "image/png"
    if image_bytes.startswith(b"RIFF") and b"WEBP" in image_bytes[:16]:
        return "image/webp"
    return "image/jpeg"


def _get_gcp_token(scope: str) -> Optional[str]:
    """Get an OAuth bearer token from GOOGLE_SERVICE_ACCOUNT_JSON_BASE64 if configured."""
    b64 = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON_BASE64", "")
    if not b64:
        return None
    try:
        # Ensure clock skew patch from lib.sheets is loaded if available
        import lib.sheets  # noqa: F401
    except Exception:
        pass
    try:
        info = json.loads(base64.b64decode(b64).decode("utf-8"))
        creds = Credentials.from_service_account_info(info, scopes=[scope])
        creds.refresh(Request())
        return creds.token
    except Exception as e:
        print(f"[ocr] Service account token error ({scope}): {e}")
        return None


def _parse_json_object(raw: str) -> Optional[Dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return None
    # Strip optional markdown code fences
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        obj = json.loads(text)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{.*\}", text, flags=re.DOTALL)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


def _call_gemini(image_bytes: bytes, mime_type: str) -> Dict[str, Any]:
    """Extract structured receipt fields via Gemini Vision REST API."""
    api_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
    headers = {"Content-Type": "application/json"}
    params = {}
    if api_key:
        params["key"] = api_key
    else:
        token = _get_gcp_token("https://www.googleapis.com/auth/generative-language")
        if not token:
            return {"ok": False, "error": "Gemini API key not configured"}
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "contents": [{
            "parts": [
                {"text": _GEMINI_PROMPT},
                {
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": base64.b64encode(image_bytes).decode("ascii"),
                    }
                },
            ]
        }],
        "generationConfig": {
            "temperature": 0.1,
            "responseMimeType": "application/json",
        },
    }

    last_err = ""
    for model in ("gemini-2.5-flash", "gemini-2.0-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        try:
            resp = requests.post(url, headers=headers, params=params, json=payload, timeout=7)
            if resp.status_code == 404:
                last_err = f"{model}: 404"
                continue
            if resp.status_code != 200:
                last_err = f"Gemini HTTP {resp.status_code}: {resp.text[:200]}"
                break
            data = resp.json()
            candidates = data.get("candidates") or []
            if not candidates:
                last_err = "Gemini returned no candidates"
                break
            parts = candidates[0].get("content", {}).get("parts", [])
            txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
            parsed = _parse_json_object(txt)
            if not parsed:
                last_err = "Gemini response was not valid JSON"
                break
            return {
                "ok": True,
                "provider": "gemini",
                "payment_method": str(parsed.get("payment_method", "") or "").strip(),
                "transaction_time": str(parsed.get("transaction_time", "") or "").strip(),
                "transaction_no": str(parsed.get("transaction_no", "") or "").strip(),
                "amount": str(parsed.get("amount", "") or "").strip(),
                "raw_text": str(parsed.get("raw_text", "") or "").strip(),
                "error": "",
            }
        except Exception as e:
            last_err = f"Gemini exception: {e}"
            break

    return {"ok": False, "provider": "none", "error": last_err or "Gemini unavailable"}


def parse_receipt_text(raw_text: str) -> Dict[str, str]:
    """
    Parse OCR text from Myanmar/English payment screenshots (KBZPay, WavePay, AYA Pay, etc.)
    into payment_method, amount, transaction_no, transaction_time, and normalized raw_text.
    """
    norm = normalize_burmese_text(raw_text or "")
    lines = [ln.strip() for ln in norm.splitlines() if ln.strip()]
    joined = "\n".join(lines)
    low = joined.lower()

    # 1. Payment method
    method = ""
    if any(k in low for k in ("kbzpay", "kbz pay", "kbz bank", "kpay")):
        method = "KBZPay"
    elif any(k in low for k in ("wavepay", "wave pay", "receipt by wave", "wave money", "wave")):
        method = "WavePay"
    elif any(k in low for k in ("aya pay", "ayapay", "aya bank")):
        method = "AYA Pay"
    elif any(k in low for k in ("cb pay", "cbpay", "cb bank")):
        method = "CB Pay"
    elif any(k in low for k in ("uab pay", "uabpay", "uab bank")):
        method = "UAB Pay"

    # 2. Transaction No
    tx_no = ""
    tx_patterns = [
        r"(?:transaction\s*(?:no|number|id)|tran\s*no|ref(?:erence)?\s*(?:no|id)?|လုပ်ဆောင်ချက်အိုင်ဒီ)\s*[:\-]?\s*([A-Za-z0-9]{6,32})",
        r"\b(\d{10,24})\b",
    ]
    for pat in tx_patterns:
        m = re.search(pat, joined, flags=re.IGNORECASE)
        if m:
            tx_no = m.group(1).strip()
            break

    # 3. Transaction Time
    tx_time = ""
    time_patterns = [
        r"(?:transaction\s*time|date\s*(?:&|and)?\s*time|နေ့ရက်နှင့်အချိန်)\s*[:\-]?\s*([^\n]{6,45})",
        r"\b(\d{1,2}/\d{1,2}/\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)\b",
        r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}\s*[•\-·,]?\s*\d{1,2}:\d{2}(?::\d{2})?\s*(?:[AP]M)?)\b",
        r"\b(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}(?::\d{2})?)\b",
    ]
    for pat in time_patterns:
        m = re.search(pat, joined, flags=re.IGNORECASE)
        if m:
            tx_time = re.sub(r"\s+", " ", m.group(1)).strip()
            break

    # 4. Amount
    amount = ""
    amt_patterns = [
        r"(?:amount|total\s*amount|ပမာဏ)\s*[:\-]?\s*-?\s*([\d,]+(?:\.\d{1,2})?)\s*(ks|mmk|kyat|ကျပ်)?",
        r"-?\s*([\d,]{3,}(?:\.\d{1,2})?)\s*(ks|mmk|kyat|ကျပ်)\b",
    ]
    for pat in amt_patterns:
        for m in re.finditer(pat, joined, flags=re.IGNORECASE):
            val = m.group(1).replace(",", "")
            try:
                if float(val) <= 0:
                    continue
            except ValueError:
                continue
            cur = (m.group(2) or "MMK").upper()
            if cur in ("KS", "KYAT", "ကျပ်"):
                cur = "MMK"
            amount = f"{m.group(1)} {cur}"
            break
        if amount:
            break

    return {
        "payment_method": method,
        "transaction_time": tx_time,
        "transaction_no": tx_no,
        "amount": amount,
        "raw_text": "\n".join(lines)[:450],
    }


def _call_cloud_vision(image_bytes: bytes) -> Dict[str, Any]:
    """Extract text via Google Cloud Vision TEXT_DETECTION and parse receipt fields."""
    api_key = os.getenv("GOOGLE_VISION_API_KEY", "").strip()
    headers = {"Content-Type": "application/json"}
    params = {}
    if api_key:
        params["key"] = api_key
    else:
        token = _get_gcp_token("https://www.googleapis.com/auth/cloud-vision")
        if not token:
            return {"ok": False, "error": "Cloud Vision credentials not configured"}
        headers["Authorization"] = f"Bearer {token}"

    payload = {
        "requests": [{
            "image": {"content": base64.b64encode(image_bytes).decode("ascii")},
            "features": [{"type": "TEXT_DETECTION", "maxResults": 1}],
        }]
    }
    try:
        resp = requests.post(
            "https://vision.googleapis.com/v1/images:annotate",
            headers=headers,
            params=params,
            json=payload,
            timeout=6,
        )
        if resp.status_code != 200:
            return {"ok": False, "provider": "none", "error": f"Vision HTTP {resp.status_code}: {resp.text[:200]}"}
        data = resp.json()
        responses = data.get("responses") or []
        if not responses:
            return {"ok": False, "provider": "none", "error": "Empty Vision response"}
        if responses[0].get("error"):
            return {"ok": False, "provider": "none", "error": str(responses[0]["error"])}
        full_text = (responses[0].get("fullTextAnnotation", {}).get("text") or "").strip()
        if not full_text:
            anns = responses[0].get("textAnnotations") or []
            full_text = (anns[0].get("description") or "").strip() if anns else ""
        if not full_text:
            return {"ok": False, "provider": "none", "error": "No text detected in screenshot"}
        parsed = parse_receipt_text(full_text)
        return {"ok": True, "provider": "vision", **parsed, "error": ""}
    except Exception as e:
        return {"ok": False, "provider": "none", "error": f"Vision exception: {e}"}


def analyze_screenshot_bytes(image_bytes: bytes, file_path: str = "") -> Dict[str, Any]:
    """Run receipt extraction on raw image bytes (Gemini primary, Cloud Vision fallback)."""
    if not image_bytes:
        return {"ok": False, "provider": "none", "error": "Empty image"}

    mime_type = _detect_mime_type(image_bytes, file_path)

    # 1. Gemini Vision (best for both Burmese & English Myanmar wallet receipts)
    res = _call_gemini(image_bytes, mime_type)
    if res.get("ok"):
        return res
    gemini_err = res.get("error", "")

    # 2. Google Cloud Vision fallback
    res_vis = _call_cloud_vision(image_bytes)
    if res_vis.get("ok"):
        return res_vis
    vision_err = res_vis.get("error", "")

    err_summary = " | ".join(e for e in (gemini_err, vision_err) if e)
    print(f"[ocr] Extraction unavailable: {err_summary}")
    return {
        "ok": False,
        "provider": "none",
        "payment_method": "",
        "transaction_time": "",
        "transaction_no": "",
        "amount": "",
        "raw_text": "",
        "error": err_summary,
    }


def analyze_payment_screenshot(bot, file_id: str) -> Dict[str, Any]:
    """Download Telegram media file by file_id and extract payment receipt fields."""
    try:
        file_info = bot.get_file(file_id)
        image_bytes = bot.download_file(file_info.file_path)
        return analyze_screenshot_bytes(image_bytes, file_info.file_path or "")
    except Exception as e:
        print(f"[ocr] Telegram file download error for {file_id}: {e}")
        return {
            "ok": False,
            "provider": "none",
            "payment_method": "",
            "transaction_time": "",
            "transaction_no": "",
            "amount": "",
            "raw_text": "",
            "error": str(e),
        }


def format_ocr_details(ocr_data: Optional[Dict[str, Any]], max_caption_remaining: int = 450) -> str:
    """
    Format extracted screenshot fields for Telegram Markdown admin messages,
    strictly respecting Telegram's caption budget.
    """
    if not ocr_data:
        return ""

    tx_time = str(ocr_data.get("transaction_time") or ocr_data.get("ss_tx_time") or "").strip()
    tx_no = str(ocr_data.get("transaction_no") or ocr_data.get("ss_tx_no") or "").strip()
    amount = str(ocr_data.get("amount") or ocr_data.get("ss_amount") or "").strip()
    method = str(ocr_data.get("payment_method") or ocr_data.get("ss_method") or "").strip()
    raw_text = str(ocr_data.get("raw_text") or ocr_data.get("ss_text") or "").strip()

    if not any((tx_time, tx_no, amount, method, raw_text)):
        return "\n🔍 *Screenshot Read*\n_Auto-read unavailable (check screenshot image)_"

    lines: List[str] = ["", "🔍 *Screenshot Read*"]
    lines.append(f"SS Method {escape_md(method or 'N/A')}")
    lines.append(f"SS Amount {escape_md(amount or 'N/A')}")
    lines.append(f"Tran No   `{sanitize_code(tx_no or 'N/A')}`")
    lines.append(f"Tx Time   {escape_md(tx_time or 'N/A')}")

    block = "\n".join(lines)
    if raw_text:
        overhead = len(block) + len("\nSS Texts:\n```\n\n```")
        avail = max(0, max_caption_remaining - overhead)
        if avail >= 30:
            clean_txt = sanitize_code(raw_text)
            if len(clean_txt) > avail:
                clean_txt = clean_txt[: max(0, avail - 3)] + "..."
            block += f"\nSS Texts:\n```\n{clean_txt}\n```"
    return block
