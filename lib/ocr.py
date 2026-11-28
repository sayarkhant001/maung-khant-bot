"""
Pure-Python payment screenshot OCR & transaction field extractor.

Uses `tesserocr` (bundled Tesseract 5 + Leptonica wheel, zero external Google APIs)
with bundled/cached `eng` + `mya` fast traineddata to read both English and
Burmese Myanmar payment receipts (KBZPay, WavePay, AYA Pay, CB Pay, UAB Pay).

Never raises unhandled exceptions so admin order notifications are never blocked.
"""

from __future__ import annotations

import io
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import requests
from PIL import Image, ImageEnhance
import tesserocr

from lib.bot_helpers import esc, truncate_html

_BURMESE_DIGITS = str.maketrans("၀၁၂၃၄၅၆၇၈၉", "0123456789")

_BURMESE_MONTHS = {
    "ဇန်နဝါရီ": "Jan",
    "ဖေဖော်ဝါရီ": "Feb",
    "မတ်": "Mar",
    "ဧပြီ": "Apr",
    "မေ": "May",
    "ဇွန်": "Jun",
    "ဇူလိုင်": "Jul",
    "ဇူလိုင": "Jul",
    "ဩဂုတ်": "Aug",
    "သြဂုတ်": "Aug",
    "စက်တင်ဘာ": "Sep",
    "အောက်တိုဘာ": "Oct",
    "အောက်တိဘာ": "Oct",
    "နိုဝင်ဘာ": "Nov",
    "နိဝင်ဘာ": "Nov",
    "ဒီဇင်ဘာ": "Dec",
}

_BUNDLED_TESSDATA = os.path.join(os.path.dirname(__file__), "tessdata")
_CACHE_TESSDATA = "/tmp/_kdp_tessdata"
_TESSDATA_URLS = {
    "eng": "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/eng.traineddata",
    "mya": "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/main/mya.traineddata",
}


def _ensure_tessdata(langs: tuple[str, ...] = ("eng", "mya")) -> str:
    """Return path to tessdata dir, downloading fast traineddata to /tmp if not bundled."""
    if all(
        os.path.exists(os.path.join(_BUNDLED_TESSDATA, f"{l}.traineddata"))
        for l in langs
    ):
        return _BUNDLED_TESSDATA

    os.makedirs(_CACHE_TESSDATA, exist_ok=True)
    for l in langs:
        dst = os.path.join(_CACHE_TESSDATA, f"{l}.traineddata")
        bundled = os.path.join(_BUNDLED_TESSDATA, f"{l}.traineddata")
        if os.path.exists(bundled):
            continue
        if not os.path.exists(dst) or os.path.getsize(dst) < 10_000:
            r = requests.get(_TESSDATA_URLS[l], timeout=15)
            r.raise_for_status()
            with open(dst, "wb") as f:
                f.write(r.content)
    return _CACHE_TESSDATA


def health_check() -> str:
    """Quick readiness check for /api/debug."""
    td = _ensure_tessdata(("eng", "mya"))
    with tesserocr.PyTessBaseAPI(path=td, lang="eng") as api:
        return f"OK (tesserocr {tesserocr.tesseract_version().splitlines()[0]})"


def normalize_burmese_text(text: str) -> str:
    """Convert Burmese digits and month/AM-PM tokens to ASCII-friendly equivalents."""
    if not text:
        return ""
    out = text.translate(_BURMESE_DIGITS)
    for mm, en in _BURMESE_MONTHS.items():
        out = out.replace(mm, en)
    out = out.replace("နံနက်", "AM").replace("နံနက", "AM").replace("မနက်", "AM")
    out = out.replace("ညနေ", "PM").replace("နေ့လယ်", "PM")
    out = re.sub(r"(?<!\S)ည(?!\S)", "PM", out)
    # Fix OCR colon in thousands separator like "24:000.00" -> "24,000.00"
    out = re.sub(r"\b(\d{1,3}):(\d{3}(?:\.\d{2})?)\b", r"\1,\2", out)
    return out


def _detect_payment_method(
    norm_text: str, known_methods: Optional[List[Dict[str, Any]]] = None
) -> str:
    low = norm_text.lower()
    if any(k in low for k in ("kbzpay", "kbz pay", "kbz bank", "kpay")):
        return "KBZPay"
    if any(k in low for k in ("wavepay", "wave pay", "receipt by wave", "wave money")):
        return "WavePay"
    if any(k in low for k in ("aya pay", "ayapay", "aya bank")):
        return "AYA Pay"
    if any(k in low for k in ("cb pay", "cbpay", "cb bank")):
        return "CB Pay"
    if any(k in low for k in ("uab pay", "uabpay", "uab bank")):
        return "UAB Pay"

    # Match against shop's own payment_methods sheet (account number / holder name)
    digits_only = re.sub(r"\D", "", norm_text)
    if known_methods:
        for m in known_methods:
            m_name = str(m.get("name", "")).strip()
            acc = re.sub(r"\D", "", str(m.get("account_info", "")))
            holder = str(m.get("account_name", "")).strip().lower()
            if (
                acc
                and len(acc) >= 4
                and (acc[-4:] in digits_only or acc in digits_only)
            ):
                return m_name
            if holder and len(holder) >= 4 and holder in low:
                return m_name

    # Burmese WavePay E-Receipt structural labels (even when faint WAVE footer isn't read)
    if "လုပ်ဆောင်ချက်အိုင်ဒီ" in norm_text and (
        "ဝန်ဆောင်ခ" in norm_text or "အောင်မြင်ပါသည်" in norm_text
    ):
        return "WavePay"

    return ""


def _extract_tx_no(norm_text: str, ascii_text: str = "") -> str:
    """Extract transaction number, preferring clean ASCII OCR digits when valid."""

    def _find_in(src: str) -> str:
        tx_patterns = [
            # Labelled transaction ID on the same line, must contain at least one digit
            r"(?:transaction\s*(?:no|number|id)|tran\s*no|ref(?:erence)?\s*(?:no|id)?|လုပ်ဆောင်ချက်အိုင်ဒီ)[ \t]*[:\-]?[ \t]*([A-Za-z0-9]*\d[A-Za-z0-9]{5,31})",
            # Standalone 8-24 digit transaction ID
            r"\b(\d{8,24})\b",
        ]
        for pat in tx_patterns:
            for m in re.finditer(pat, src, flags=re.IGNORECASE):
                cand = m.group(1).strip()
                # Skip Myanmar phone numbers starting with 09 or shop account phone numbers
                if (
                    cand.startswith(("09", "9941197735", "9981059064"))
                    and len(cand) <= 11
                ):
                    continue
                return cand
        return ""

    if ascii_text:
        hit = _find_in(ascii_text)
        if hit:
            return hit
    return _find_in(norm_text)


def _extract_tx_time(norm_text: str) -> str:
    lines = [ln.strip() for ln in norm_text.splitlines() if ln.strip()]
    joined = "\n".join(lines)

    time_patterns = [
        # Numeric DD/MM/YYYY HH:MM:SS or DD-MM-YYYY or YYYY-MM-DD HH:MM:SS
        r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{4}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)\b",
        r"\b(\d{4}[/-]\d{2}[/-]\d{2}\s+\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)\b",
        # Burmese/English month format e.g. "24 Nov 2026 . 9:52 PM" or "16 Oct 2026 စ 8:47"
        r"\b([0-3]?\d\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{4}[^\d\n]{1,6}\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AP]M)?)\b",
        # Labelled fallback
        r"(?:transaction\s*time|date\s*(?:&|and)?\s*time|နေ့ရက်နှင့်အချိန်)\s*[:\-]?\s*([^\n]{6,45})",
    ]
    for idx_pat, pat in enumerate(time_patterns):
        m = re.search(pat, joined, flags=re.IGNORECASE)
        if not m:
            continue
        raw = m.group(1)
        # Clean stray OCR punctuation/single stray Burmese glyph between year and time
        cleaned = re.sub(r"(\d{4})\s*[^\w\s,:]+\s*(\d{1,2}:)", r"\1 • \2", raw)
        cleaned = re.sub(r"(\d{4})\s+[စဓ+.]\s*(\d{1,2}:)", r"\1 • \2", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" .•:-")

        # If AM/PM wrapped to one of the next two lines, append it
        if not re.search(r"\b[AP]M\b", cleaned, flags=re.IGNORECASE):
            after = joined[m.end() :].splitlines()[:3]
            for nxt in after:
                am_m = re.search(r"\b(AM|PM)\b", nxt, flags=re.IGNORECASE)
                if am_m:
                    cleaned = f"{cleaned} {am_m.group(1).upper()}"
                    break
        return cleaned
    return ""


def _extract_amount(norm_text: str) -> str:
    amt_patterns = [
        r"(?:ပမာဏ|amount|total\s*amount)\s*[:\-]?\s*-?\s*([\d,]+(?:\.\d{1,2})?)\s*(ks|mmk|kyat|ကျပ်|ကျပ|ကျုပ်)?",
        r"-?\s*([\d,]{3,}(?:\.\d{1,2})?)\s*(ks|mmk|kyat|ကျပ်|ကျပ|ကျုပ်)\b",
    ]
    for pat in amt_patterns:
        for m in re.finditer(pat, norm_text, flags=re.IGNORECASE):
            num_str = m.group(1).strip()
            try:
                if float(num_str.replace(",", "")) <= 0:
                    continue
            except ValueError:
                continue
            cur = (m.group(2) or "MMK").upper()
            if cur in ("KS", "KYAT", "ကျပ်", "ကျပ", "ကျုပ်"):
                cur = "MMK"
            return f"{num_str} {cur}"
    return ""


def parse_receipt_text(
    raw_text: str,
    ascii_text: str = "",
    known_methods: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, str]:
    """
    Parse OCR text from Myanmar/English payment screenshots (KBZPay, WavePay, AYA Pay, etc.)
    into payment_method, amount, transaction_no, transaction_time, and cleaned raw_text.
    """
    combined = f"{raw_text or ''}\n{ascii_text or ''}".strip()
    norm_primary = normalize_burmese_text(raw_text or "")
    norm_combined = normalize_burmese_text(combined)

    method = _detect_payment_method(norm_combined, known_methods=known_methods)
    tx_no = _extract_tx_no(
        norm_combined, ascii_text=normalize_burmese_text(ascii_text or "")
    )
    tx_time = _extract_tx_time(norm_primary) or _extract_tx_time(norm_combined)
    amount = _extract_amount(norm_primary) or _extract_amount(norm_combined)

    # Clean noise lines from raw_text for display
    clean_lines: List[str] = []
    for ln in norm_primary.splitlines():
        s = ln.strip()
        if not s or len(s) <= 1:
            continue
        if re.fullmatch(r"[\W_°•.·~`'|]+", s):
            continue
        clean_lines.append(s)

    return {
        "payment_method": method,
        "transaction_time": tx_time,
        "transaction_no": tx_no,
        "amount": amount,
        "raw_text": "\n".join(clean_lines)[:450],
    }


def _cap_image_size(img: Image.Image, max_dim: int = 2200) -> Image.Image:
    """Downscale overly large images so OCR never stalls or exhausts serverless memory."""
    w, h = img.size
    if max(w, h) > max_dim:
        copy = img.copy()
        copy.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        return copy
    return img


def _prep_mya_image(img: Image.Image) -> Image.Image:
    """Upscale up to 2x (capped at 2600px) and boost contrast so Burmese stacked glyphs read cleanly."""
    g = img.convert("L")
    w, h = g.size
    longest = max(w, h)
    if longest < 2600:
        scale = min(2.0, 2600.0 / longest)
        g = g.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    return ImageEnhance.Contrast(g).enhance(1.5)


def analyze_screenshot_bytes(
    image_bytes: bytes,
    file_path: str = "",
    known_methods: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run local Python tesserocr OCR on raw image bytes."""
    if not image_bytes:
        return {"ok": False, "provider": "none", "error": "Empty image"}

    try:
        img = _cap_image_size(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
        td = _ensure_tessdata(("eng", "mya"))

        # Pass 1: fast English OCR (gets exact ASCII Tran No, KBZPay/AYA/CB, English dates/notes)
        with tesserocr.PyTessBaseAPI(path=td, lang="eng") as api:
            api.SetImage(img)
            eng_text = api.GetUTF8Text() or ""

        eng_parsed = parse_receipt_text(
            eng_text, ascii_text=eng_text, known_methods=known_methods
        )

        # If Pass 1 already cleanly extracted Time, Tran No, and Amount (e.g. KBZPay), we're done!
        if (
            eng_parsed["transaction_time"]
            and eng_parsed["transaction_no"]
            and eng_parsed["amount"]
        ):
            return {
                "ok": True,
                "provider": "tesserocr",
                **eng_parsed,
                "error": "",
            }

        # Pass 2: Myanmar OCR on 2x contrast-enhanced grayscale image (for Burmese receipts like WavePay)
        mya_img = _prep_mya_image(img)
        with tesserocr.PyTessBaseAPI(path=td, lang="mya") as api:
            api.SetImage(mya_img)
            mya_text = api.GetUTF8Text() or ""

        merged_parsed = parse_receipt_text(
            mya_text if mya_text.strip() else eng_text,
            ascii_text=eng_text,
            known_methods=known_methods,
        )
        # Ensure clean ASCII payment_method/raw_text if mya_text missed them
        if not merged_parsed["payment_method"] and eng_parsed["payment_method"]:
            merged_parsed["payment_method"] = eng_parsed["payment_method"]

        return {
            "ok": True,
            "provider": "tesserocr",
            **merged_parsed,
            "error": "",
        }
    except Exception as e:
        print(f"[ocr] tesserocr error: {e}")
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


def analyze_payment_screenshot(bot, file_id: str) -> Dict[str, Any]:
    """Download Telegram media file by file_id and extract payment receipt fields."""
    try:
        file_info = bot.get_file(file_id)
        image_bytes = bot.download_file(file_info.file_path)
        res = analyze_screenshot_bytes(
            image_bytes,
            file_path=file_info.file_path or "",
        )
        # Only query Google Sheets payment_methods if payment_method wasn't detected from text
        if res.get("ok") and not res.get("payment_method") and res.get("raw_text"):
            try:
                from lib import sheets

                known_methods = sheets.get_active_payment_methods()
                detected = _detect_payment_method(
                    res["raw_text"], known_methods=known_methods
                )
                if detected:
                    res["payment_method"] = detected
            except Exception:
                pass
        return res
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


def format_ocr_details(
    ocr_data: Optional[Dict[str, Any]], max_caption_remaining: int = 450
) -> str:
    """
    Format extracted screenshot fields for Telegram HTML admin messages,
    strictly respecting Telegram's caption budget.
    """
    if not ocr_data:
        return ""

    tx_time = str(
        ocr_data.get("transaction_time") or ocr_data.get("ss_tx_time") or ""
    ).strip()
    tx_no = str(
        ocr_data.get("transaction_no") or ocr_data.get("ss_tx_no") or ""
    ).strip()
    amount = str(ocr_data.get("amount") or ocr_data.get("ss_amount") or "").strip()
    method = str(
        ocr_data.get("payment_method") or ocr_data.get("ss_method") or ""
    ).strip()
    raw_text = str(ocr_data.get("raw_text") or ocr_data.get("ss_text") or "").strip()

    if not any((tx_time, tx_no, amount, method, raw_text)):
        return "\n🔍 <b>Screenshot Read</b>\n<i>Could not extract text from screenshot</i>"

    lines: List[str] = ["", "🔍 <b>Screenshot Read</b>"]
    lines.append(f"SS Method: {esc(method or 'N/A')}")
    lines.append(f"SS Amount: <code>{esc(amount or 'N/A')}</code>")
    lines.append(f"Tran No: <code>{esc(tx_no or 'N/A')}</code>")
    lines.append(f"Tx Time: <code>{esc(tx_time or 'N/A')}</code>")

    block = "\n".join(lines)
    if raw_text:
        overhead = len(block) + len("\nSS Texts:\n<pre></pre>")
        avail = max(0, max_caption_remaining - overhead)
        if avail >= 30:
            clean_txt = esc(raw_text)
            if len(clean_txt) > avail:
                clean_txt = clean_txt[: max(0, avail - 3)] + "..."
            block += f"\nSS Texts:\n<pre>{clean_txt}</pre>"
    return truncate_html(block, max_caption_remaining)


# ─── Payment Verification (Amount + Timestamp Integrity) ──────────────────────

MMT = timezone(timedelta(hours=6, minutes=30))

_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


def parse_ocr_amount(val: Any) -> Optional[float]:
    """Parse an order or OCR receipt amount string (e.g. '26,000.00 MMK') into a float."""
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = normalize_burmese_text(str(val)).strip()
    if not s or s.upper() == "N/A":
        return None
    m = re.search(r"([\d,]+(?:\.\d{1,2})?)", s)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def _fmt_mmk(val: float) -> str:
    """Format an amount as '26,000 MMK' (or 2 decimals if non-integer)."""
    if abs(val - round(val)) < 0.01:
        return f"{val:,.0f} MMK"
    return f"{val:,.2f} MMK"


def _build_dt(
    year: int, month: int, day: int, hour: int, minute: int, second: int = 0, ampm: Optional[str] = None
) -> Optional[datetime]:
    if ampm:
        tag = ampm.upper()
        if tag == "PM" and 1 <= hour < 12:
            hour += 12
        elif tag == "AM" and hour == 12:
            hour = 0
    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None


def parse_ocr_datetime(tx_time_str: Any) -> Optional[datetime]:
    """
    Parse OCR transaction time (assumed Myanmar Time, UTC+06:30) into a naive MMT datetime.
    Supports KBZPay DD/MM/YYYY HH:MM:SS, YYYY-MM-DD HH:MM:SS, and WavePay '24 Nov 2026 • 9:52 PM'.
    """
    if isinstance(tx_time_str, datetime):
        if tx_time_str.tzinfo is not None:
            return tx_time_str.astimezone(MMT).replace(tzinfo=None)
        return tx_time_str
    s = normalize_burmese_text(str(tx_time_str or "")).strip()
    if not s or s.upper() == "N/A":
        return None

    m = re.search(
        r"\b(\d{1,2})[/-](\d{1,2})[/-](\d{4})\D+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([AP]M))?\b",
        s,
        flags=re.IGNORECASE,
    )
    if m:
        d, mo, y, hh, mm, ss, ap = m.groups()
        return _build_dt(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0), ap)

    m = re.search(
        r"\b(\d{4})[/-](\d{1,2})[/-](\d{1,2})\D+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([AP]M))?\b",
        s,
        flags=re.IGNORECASE,
    )
    if m:
        y, mo, d, hh, mm, ss, ap = m.groups()
        return _build_dt(int(y), int(mo), int(d), int(hh), int(mm), int(ss or 0), ap)

    m = re.search(
        r"\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?,?\s+(\d{4})\D+(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\s*([AP]M))?\b",
        s,
        flags=re.IGNORECASE,
    )
    if m:
        d, mon_txt, y, hh, mm, ss, ap = m.groups()
        mo = _MONTH_MAP.get(mon_txt[:3].lower())
        if mo:
            return _build_dt(int(y), mo, int(d), int(hh), int(mm), int(ss or 0), ap)

    return None


def parse_sent_datetime(sent_at: Any) -> Optional[datetime]:
    """Convert a Telegram Unix epoch, datetime, or Sheet timestamp into a naive MMT datetime."""
    if sent_at in (None, ""):
        return None
    if isinstance(sent_at, datetime):
        dt = sent_at.replace(tzinfo=timezone.utc) if sent_at.tzinfo is None else sent_at
        return dt.astimezone(MMT).replace(tzinfo=None)
    if isinstance(sent_at, (int, float)):
        try:
            return datetime.fromtimestamp(float(sent_at), tz=timezone.utc).astimezone(MMT).replace(tzinfo=None)
        except (ValueError, OSError, OverflowError):
            return None

    s = str(sent_at).strip()
    if not s:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        try:
            return datetime.fromtimestamp(float(s), tz=timezone.utc).astimezone(MMT).replace(tzinfo=None)
        except (ValueError, OSError, OverflowError):
            return None

    low = s.lower()
    is_mmt = "mmt" in low or "+06:30" in low
    is_utc = "utc" in low or low.endswith("z") or "+00:00" in low
    cleaned = re.sub(r"\s*(?:\(?\+06:30\)?|\+00:00|mmt|utc|z)\s*$", "", s, flags=re.IGNORECASE).strip()

    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            parsed = datetime.strptime(cleaned, fmt)
            if is_mmt:
                return parsed
            # Bare ISO/Sheet timestamps and explicit UTC convert UTC -> MMT
            _ = is_utc
            return parsed + timedelta(hours=6, minutes=30)
        except ValueError:
            continue
    return None


def format_mmt_time(sent_at: Any = None) -> str:
    """Format a sending timestamp as 'YYYY-MM-DD HH:MM:SS MMT'."""
    dt = parse_sent_datetime(sent_at)
    if dt is None:
        dt = datetime.now(timezone.utc).astimezone(MMT).replace(tzinfo=None)
    return dt.strftime("%Y-%m-%d %H:%M:%S MMT")


def verify_payment_screenshot(
    order: Dict[str, Any],
    ocr_data: Optional[Dict[str, Any]] = None,
    sent_at: Any = None,
) -> Dict[str, Any]:
    """
    Validate extracted screenshot amount and timestamp against the order & sending time:
    - If SS amount != order amount -> fake
    - If SS transaction time > SS sending time (MMT) -> fake
    - If either field cannot be read/verified -> admin must check manually
    """
    is_order_dict = (ocr_data is None) or (ocr_data is order) or ("order_id" in ocr_data)
    if is_order_dict:
        src = order or {}
        ss_amt_raw = src.get("ss_amount")
        ss_time_raw = src.get("ss_tx_time")
    else:
        ss_amt_raw = ocr_data.get("amount") or ocr_data.get("ss_amount")
        ss_time_raw = ocr_data.get("transaction_time") or ocr_data.get("ss_tx_time")

    order_amt = parse_ocr_amount(order.get("amount"))
    if order_amt is not None and order_amt <= 0:
        order_amt = None

    ss_amt = parse_ocr_amount(ss_amt_raw)
    if ss_amt is not None and ss_amt <= 0:
        ss_amt = None

    if order_amt is None:
        amount_status = "unknown"
    elif ss_amt is None:
        amount_status = "unreadable"
    elif abs(ss_amt - order_amt) >= 0.01:
        amount_status = "mismatch"
    else:
        amount_status = "match"

    ss_dt = parse_ocr_datetime(ss_time_raw)
    sent_raw = sent_at if sent_at not in (None, "") else (order.get("ss_sent_at") or "")
    sent_dt = parse_sent_datetime(sent_raw)

    if ss_dt is None:
        time_status = "unreadable"
    elif sent_dt is None:
        time_status = "unknown"
    elif ss_dt > sent_dt:
        time_status = "future"
    else:
        time_status = "ok"

    fake_reasons: List[str] = []
    manual_reasons: List[str] = []

    if amount_status == "mismatch":
        fake_reasons.append(
            f"Amount mismatch (Order: {_fmt_mmk(order_amt)} vs SS: {_fmt_mmk(ss_amt)})"
        )
    elif amount_status == "unreadable":
        manual_reasons.append(
            f"SS amount could not be read (Order: {_fmt_mmk(order_amt)})"
            if order_amt is not None
            else "SS amount could not be read"
        )

    if time_status == "future":
        fake_reasons.append(
            f"SS time is LATER than sending time ({ss_dt.strftime('%d %b %Y %H:%M:%S')} > {sent_dt.strftime('%d %b %Y %H:%M:%S')} MMT)"
        )
    elif time_status == "unreadable":
        manual_reasons.append("SS transaction time could not be read")
    elif time_status == "unknown":
        manual_reasons.append("SS sending time unavailable")

    is_fake = bool(fake_reasons)
    needs_manual_check = is_fake or bool(manual_reasons)
    verdict = "FAKE" if is_fake else ("MANUAL_CHECK" if needs_manual_check else "PASS")

    return {
        "verdict": verdict,
        "is_fake": is_fake,
        "needs_manual_check": needs_manual_check,
        "amount_status": amount_status,
        "time_status": time_status,
        "order_amount": order_amt,
        "ss_amount": ss_amt,
        "ss_dt": ss_dt,
        "sent_dt": sent_dt,
        "ss_time_str": ss_dt.strftime("%Y-%m-%d %H:%M:%S MMT") if ss_dt else "",
        "sent_time_str": sent_dt.strftime("%Y-%m-%d %H:%M:%S MMT") if sent_dt else "",
        "reasons": fake_reasons + manual_reasons,
    }


def format_verification_alert(verification: Optional[Dict[str, Any]]) -> str:
    """Format the auto-check verdict concisely in Myanmar HTML for Telegram admin alerts."""
    if not verification:
        return ""

    verdict = verification.get("verdict", "MANUAL_CHECK")
    order_amt = verification.get("order_amount")
    ss_amt = verification.get("ss_amount")
    ss_dt = verification.get("ss_dt")
    sent_dt = verification.get("sent_dt")

    order_str = _fmt_mmk(order_amt) if order_amt is not None else "N/A"
    ss_str = _fmt_mmk(ss_amt) if ss_amt is not None else "N/A"
    ss_disp = ss_dt.strftime("%d %b %H:%M:%S") if ss_dt else "N/A"
    sent_disp = sent_dt.strftime("%d %b %H:%M:%S") if sent_dt else "N/A"

    lines: List[str] = []

    amt_st = verification.get("amount_status")
    if amt_st == "match":
        lines.append(f"✅ <b>ငွေပမာဏ မှန်:</b> <code>{esc(order_str)}</code>")
    elif amt_st == "mismatch":
        lines.append(f"❌ <b>ငွေပမာဏ မတူပါ:</b> မှာ <code>{esc(order_str)}</code> ≠ SS <code>{esc(ss_str)}</code>")
    else:
        lines.append(f"⚠️ <b>ငွေပမာဏ ဖတ်မရ:</b> မှာ <code>{esc(order_str)}</code> (SS စစ်ပါ)")

    time_st = verification.get("time_status")
    if time_st == "ok":
        lines.append(f"✅ <b>အချိန် မှန်ကန်:</b> <code>{esc(ss_disp)}</code> ≤ ပို့ <code>{esc(sent_disp)}</code>")
    elif time_st == "future":
        lines.append(f"❌ <b>အချိန် နောက်ကျ (အတု):</b> SS <code>{esc(ss_disp)}</code> &gt; ပို့ <code>{esc(sent_disp)}</code>")
    elif time_st == "unreadable":
        lines.append(f"⚠️ <b>SS အချိန် ဖတ်မရ:</b> ပို့ချိန် <code>{esc(sent_disp)}</code> (SS စစ်ပါ)")
    else:
        lines.append(f"⚠️ <b>ပို့ချိန် မရှိပါ:</b> SS <code>{esc(ss_disp)}</code> (SS စစ်ပါ)")

    if verdict == "MANUAL_CHECK":
        lines.append("👉 <i>Admin မှ ကိုယ်တိုင်စစ်ဆေးပြီးမှ အတည်ပြုပါ</i>")

    return "<blockquote>" + "\n".join(lines) + "</blockquote>"


def extract_tx_no(order: Optional[Dict[str, Any]], ocr_data: Optional[Dict[str, Any]] = None) -> str:
    """Return extracted transaction number without mixing stored order vs fresh OCR dicts."""
    is_order_dict = (ocr_data is None) or (ocr_data is order) or (isinstance(ocr_data, dict) and "order_id" in ocr_data)
    src = (order or {}) if is_order_dict else (ocr_data or {})
    return str(
        src.get("ss_tx_no") if is_order_dict else (src.get("transaction_no") or src.get("ss_tx_no") or "")
    ).strip()


def format_admin_payment_card(
    order: Dict[str, Any],
    verification: Dict[str, Any],
    ocr_data: Optional[Dict[str, Any]] = None,
    payment_method: str = "",
    username: str = "",
    user_id: Any = "",
    drive_url: str = "",
    sheets_warning: str = "",
    status_line: str = "",
) -> str:
    """
    Build a concise, easy-to-scan Myanmar HTML admin payment notification showing only key info.
    Drive evidence links stay in Google Sheets rather than cluttering Telegram alerts.
    Automatically omits noisy raw OCR footer text unless a key field failed to parse.
    """
    _ = drive_url  # kept for backwards compatibility; stored in Sheets, omitted from chat alert
    verdict = verification.get("verdict", "MANUAL_CHECK")
    if verdict == "FAKE":
        header = (
            "🚨 <b>သတိပေးချက် — ပြေစာအတု ဖြစ်နိုင်သည်</b>\n"
            "<i>Admin မှ ကိုယ်တိုင် သေချာစစ်ဆေးပြီးမှ အတည်ပြုပါ</i>"
        )
    elif verdict == "MANUAL_CHECK":
        header = (
            "⚠️ <b>သတိပေးချက် — ကိုယ်တိုင်စစ်ဆေးပါ</b>\n"
            "<i>ပြေစာအချက်အလက် အချို့ ဖတ်မရပါ</i>"
        )
    else:
        header = (
            "🔔 <b>အော်ဒါအသစ် — ငွေလွှဲပြီး</b>\n"
            "✅ <b>စစ်ဆေးပြီး (ပမာဏ/အချိန် မှန်ကန်)</b>"
        )

    oid = esc(order.get("order_id", ""))
    product = esc(order.get("product_type", ""))
    plan_name = esc(order.get("plan_name", ""))
    uname = esc(username or order.get("username") or "N/A")
    uid = esc(user_id or order.get("user_id", ""))
    email = str(order.get("customer_email", "")).strip()

    is_order_dict = (ocr_data is None) or (ocr_data is order) or ("order_id" in ocr_data)
    src = (order or {}) if is_order_dict else (ocr_data or {})
    ss_method = str(src.get("ss_method") if is_order_dict else (src.get("payment_method") or src.get("ss_method") or "")).strip()
    display_method = payment_method or ss_method or order.get("payment_method") or "မရွေးရသေး"
    tx_no = extract_tx_no(order, ocr_data=ocr_data)

    lines: List[str] = [
        header,
        "",
        f"🆔 <code>{oid}</code> · <b>{product}</b> ({plan_name})",
        f"👤 @{uname} (<code>{uid}</code>)",
    ]
    if email:
        lines.append(f"📧 Email: <code>{esc(email)}</code>")
    lines.append(f"💳 နည်းလမ်း: {esc(display_method)}")
    if status_line:
        lines.append(f"📌 အခြေအနေ: {esc(status_line)}")

    alert_box = format_verification_alert(verification)
    if alert_box:
        lines.append(alert_box)

    if tx_no:
        lines.append(f"🧾 Tran No: <code>{esc(tx_no)}</code>")
    if sheets_warning:
        lines.append(esc(sheets_warning) if "<" not in sheets_warning else sheets_warning)

    card = "\n".join(lines)

    # Show raw OCR snippet ONLY when auto-check needed manual help (e.g. unread amount/time or missing Tran No)
    raw_text = str(src.get("raw_text") or src.get("ss_text") or "").strip()
    if raw_text and (verification.get("verdict") == "MANUAL_CHECK" or not tx_no):
        overhead = len(card) + len("\n📄 SS Text:\n<pre></pre>")
        avail = max(0, 1015 - overhead)
        if avail >= 30:
            clean_txt = esc(raw_text)
            if len(clean_txt) > avail:
                clean_txt = clean_txt[: max(0, avail - 3)] + "..."
            card += f"\n📄 SS Text:\n<pre>{clean_txt}</pre>"

    return truncate_html(card, 1020)
