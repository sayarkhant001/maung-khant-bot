"""
Google Sheets Database Adapter
Replaces SQLAlchemy + SQLite with Google Sheets as the data store.

Sheet names and their column schemas are defined in SHEET_SCHEMAS.
All operations use gspread with a cached service account client.
"""

import base64
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Dict, List, Optional

import requests
import gspread
from gspread.utils import rowcol_to_a1
from google.oauth2.service_account import Credentials
import google.auth._helpers as _ga_helpers

from lib.config import GOOGLE_SERVICE_ACCOUNT_JSON_BASE64, GOOGLE_SPREADSHEET_ID

# ─── Clock Skew Fix ───────────────────────────────────────────────────────────
# Windows machines without proper NTP sometimes have clock drift that breaks
# Google JWT auth ("invalid_grant: Token must be short-lived").
# This patch fetches real UTC from Telegram's server header and corrects it.

_clock_offset_seconds: float = 0.0


def _sync_clock():
    """Fetch real UTC from Telegram response header and compute offset."""
    global _clock_offset_seconds
    try:
        r = requests.head(
            "https://api.telegram.org",
            timeout=2,
        )
        server_date = r.headers.get("Date", "")
        if server_date:
            from email.utils import parsedate_to_datetime
            server_utc = parsedate_to_datetime(server_date).replace(tzinfo=None)
            local_utc = datetime.utcnow()
            _clock_offset_seconds = (server_utc - local_utc).total_seconds()
    except Exception:
        _clock_offset_seconds = 0.0


def _corrected_utcnow() -> datetime:
    """Return real UTC time corrected for system clock skew."""
    return datetime.utcnow() + timedelta(seconds=_clock_offset_seconds)


# Patch google-auth to use corrected time for JWT signing
_ga_helpers.utcnow = _corrected_utcnow  # type: ignore

# Sync at import time on Windows (where local clock drift can break JWT);
# Vercel Linux containers are NTP-synced so skip extra startup round-trip there.
if os.name == "nt":
    _sync_clock()


# ─── Sheet Column Definitions ─────────────────────────────────────────────────

SHEET_SCHEMAS = {
    "users": [
        "user_id", "username", "first_name", "chat_id",
        "joined_at", "last_active", "is_blocked", "total_orders"
    ],
    "orders": [
        "order_id", "user_id", "chat_id", "username", "product_type",
        "plan_name", "amount", "status", "payment_method",
        "screenshot_file_id", "created_at", "expires_at",
        "admin_note", "verified_at", "subscription_id", "customer_email",
        "ss_tx_time", "ss_tx_no", "ss_amount", "ss_method", "ss_text",
        "ss_drive_link", "ss_sent_at"
    ],
    "subscriptions": [
        "id", "user_id", "chat_id", "username", "product_type", "plan_name",
        "expiry_date", "status", "key_or_link", "email",
        "data_limit_gb", "data_used_gb", "reminder_3day_sent",
        "reminder_1day_sent", "reminder_0day_sent", "created_at",
        "reminder_2day_sent"
    ],
    "coupons": [
        "code", "product_type", "plan_name", "days", "discount_pct",
        "max_uses", "used_count", "is_active", "created_at", "expires_at"
    ],
    "coupon_uses": [
        "id", "code", "user_id", "used_at", "subscription_id"
    ],
    "vpn_plans": [
        "id", "name", "vpn_type", "days", "data_limit_gb",
        "price", "renew_price", "buying_price", "status", "sort_order"
    ],
    "zoom_plans": [
        "id", "name", "days", "price", "renew_price", "buying_price",
        "status", "sort_order", "requires_email"
    ],
    "canva_plans": [
        "id", "name", "days", "price", "renew_price", "buying_price",
        "status", "sort_order", "requires_email"
    ],
    "payment_methods": [
        "id", "name", "type", "account_info", "account_name", "note", "icon", "is_active"
    ],
    "rate_limits": [
        "user_id", "last_request_at"
    ],
    "broadcast_log": [
        "id", "message", "sent_at", "sent_by", "success_count", "fail_count"
    ],
    "system_config": [
        "key", "value", "updated_at"
    ],
    "user_states": [
        "chat_id", "state", "data", "updated_at"
    ],
    # Tracks subscriptions that need admin manual renewal every 42 days
    "manual_renewals": [
        "sub_id", "user_id", "username", "product_type", "plan_name",
        "expiry_date", "last_reminded_at", "next_remind_at", "is_active"
    ],
}

# ─── Client Setup ─────────────────────────────────────────────────────────────

_client: Optional[gspread.Client] = None
_spreadsheet: Optional[gspread.Spreadsheet] = None
_sheet_cache: Dict[str, gspread.Worksheet] = {}


def _get_client() -> gspread.Client:
    global _client
    if _client is None:
        json_bytes = base64.b64decode(GOOGLE_SERVICE_ACCOUNT_JSON_BASE64)
        service_account_info = json.loads(json_bytes.decode("utf-8"))
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive",
        ]
        creds = Credentials.from_service_account_info(service_account_info, scopes=scopes)
        _client = gspread.authorize(creds)
    return _client


def _get_spreadsheet() -> gspread.Spreadsheet:
    global _spreadsheet
    if _spreadsheet is None:
        _spreadsheet = _get_client().open_by_key(GOOGLE_SPREADSHEET_ID)
    return _spreadsheet


def get_sheet(name: str) -> gspread.Worksheet:
    """Get or cache a worksheet by name (bulk-loads all worksheet handles in 1 call)."""
    if name not in _sheet_cache:
        ss = _get_spreadsheet()
        try:
            for w in ss.worksheets():
                _sheet_cache[w.title] = w
        except Exception:
            pass
    if name not in _sheet_cache:
        ss = _get_spreadsheet()
        try:
            ws = ss.worksheet(name)
        except gspread.WorksheetNotFound:
            # Create it with headers
            ws = ss.add_worksheet(title=name, rows=1000, cols=len(SHEET_SCHEMAS.get(name, [])) + 1)
            headers = SHEET_SCHEMAS.get(name, [])
            if headers:
                ws.append_row(headers)
        _sheet_cache[name] = ws
    return _sheet_cache[name]


# ─── Low-Level Helpers ────────────────────────────────────────────────────────

_order_id_lock = threading.Lock()


def _parse_seq_order_num(val: Any) -> Optional[int]:
    """Return sequential integer for ORD-0001..ORD-999999 (or bare digits), ignoring 8-char legacy hex IDs."""
    s = str(val).strip().upper() if val is not None else ""
    if s.startswith("ORD-"):
        suffix = s[4:]
        if suffix.isascii() and suffix.isdigit() and len(suffix) <= 6:
            return int(suffix)
        return None
    if s.isascii() and s.isdigit() and len(s) <= 6:
        return int(s)
    return None


def _normalize_order_id(val: Any) -> str:
    """Normalize sequential order IDs to ORD-0001 while preserving legacy ORD-XXXXXXXX IDs."""
    s = str(val).strip() if val is not None else ""
    seq = _parse_seq_order_num(s)
    if seq is not None:
        return f"ORD-{seq:04d}"
    return s


def _sheet_to_dicts(ws: gspread.Worksheet) -> List[Dict[str, Any]]:
    """Return all rows as list of dicts."""
    records = ws.get_all_records(default_blank="")
    return records


def _orders_to_dicts() -> List[Dict[str, Any]]:
    """Return all order rows while preserving zero-padded order IDs and transaction numbers."""
    ws = get_sheet("orders")
    records = ws.get_all_records(default_blank="", numericise_ignore=[1, 17, 18, 19, 20, 21, 22, 23])
    for idx, r in enumerate(records):
        r["order_id"] = _normalize_order_id(r.get("order_id", ""))
        r["_row_idx"] = idx + 2
    return records


def _find_row(ws: gspread.Worksheet, col_name: str, value: Any, headers: List[str]) -> Optional[int]:
    """Return 1-based row index (including header row) or None."""
    col_idx = headers.index(col_name) + 1  # 1-based
    col_values = ws.col_values(col_idx)
    if col_name == "order_id":
        target = _normalize_order_id(value)
        for i, v in enumerate(col_values):
            if i == 0:  # skip header
                continue
            if _normalize_order_id(v) == target:
                return i + 1
        return None
    str_val = str(value)
    for i, v in enumerate(col_values):
        if i == 0:  # skip header
            continue
        if str(v) == str_val:
            return i + 1  # 1-based row number
    return None


def _update_row_fields(ws: gspread.Worksheet, row_idx: int, headers: List[str], fields: Dict[str, Any]):
    """Batch-update specific columns in a single row using RAW input."""
    updates = []
    for key, value in fields.items():
        if key in headers:
            col = headers.index(key) + 1
            updates.append({
                "range": rowcol_to_a1(row_idx, col),
                "values": [[value]],
            })
    if updates:
        ws.batch_update(updates, raw=True)


def _now() -> str:
    return _corrected_utcnow().strftime("%Y-%m-%d %H:%M:%S")


MMT_OFFSET = timedelta(hours=6, minutes=30)


def now_mmt() -> datetime:
    """Return current Myanmar Time (UTC+06:30) as a naive datetime."""
    return _corrected_utcnow() + MMT_OFFSET


def _now_mmt_str() -> str:
    return now_mmt().strftime("%Y-%m-%d %H:%M:%S")


def parse_sheet_datetime(val: Any) -> Optional[datetime]:
    """
    Parse Google Sheets date/datetime strings across ISO and US M/D/YYYY formats
    (e.g. '2026-12-04 04:00:03', '2026-11-28', '8/28/2026', '11/8/2026').
    """
    if isinstance(val, datetime):
        return val.replace(tzinfo=None) if val.tzinfo else val
    if isinstance(val, date):
        return datetime(val.year, val.month, val.day)
    s = str(val or "").strip()
    if not s:
        return None
    for fmt in (
        "%Y-%m-%d %H:%M:%S.%f",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%m/%d/%Y %H:%M:%S",
        "%m/%d/%Y %H:%M",
        "%m/%d/%Y",
        "%d/%m/%Y %H:%M:%S",
        "%d/%m/%Y",
    ):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def parse_sheet_date(val: Any) -> Optional[date]:
    """Return calendar date from any Sheet date string, or None."""
    dt = parse_sheet_datetime(val)
    return dt.date() if dt else None


def days_remaining_mmt(expiry_val: Any, today_mmt: Optional[date] = None) -> Optional[int]:
    """
    Count exact calendar days from today (MMT) until expiry_val.
    Avoids timedelta .days truncation bugs around midnight or cron run time.
    """
    exp_d = parse_sheet_date(expiry_val)
    if exp_d is None:
        return None
    ref = today_mmt or now_mmt().date()
    return (exp_d - ref).days


def _gen_id(prefix: str = "") -> str:
    return prefix + str(uuid.uuid4())[:8].upper()


# ─── Users ────────────────────────────────────────────────────────────────────

def get_user(user_id: int) -> Optional[Dict]:
    ws = get_sheet("users")
    records = _sheet_to_dicts(ws)
    for r in records:
        if str(r.get("user_id")) == str(user_id):
            return r
    return None


def upsert_user(user_id: int, username: str, first_name: str, chat_id: int) -> Dict:
    ws = get_sheet("users")
    headers = SHEET_SCHEMAS["users"]
    existing = get_user(user_id)
    if existing:
        # Update last_active and username
        row_idx = _find_row(ws, "user_id", user_id, headers)
        if row_idx:
            la_col = headers.index("last_active") + 1
            un_col = headers.index("username") + 1
            fn_col = headers.index("first_name") + 1
            ws.update_cell(row_idx, la_col, _now())
            ws.update_cell(row_idx, un_col, username or "")
            ws.update_cell(row_idx, fn_col, first_name or "")
        return existing
    else:
        row = {h: "" for h in headers}
        row.update({
            "user_id": user_id,
            "username": username or "",
            "first_name": first_name or "",
            "chat_id": chat_id,
            "joined_at": _now(),
            "last_active": _now(),
            "is_blocked": "FALSE",
            "total_orders": 0,
        })
        ws.append_row([row[h] for h in headers])
        return row


def get_all_users() -> List[Dict]:
    return _sheet_to_dicts(get_sheet("users"))


def set_user_blocked(user_id: int, blocked: bool):
    ws = get_sheet("users")
    headers = SHEET_SCHEMAS["users"]
    row_idx = _find_row(ws, "user_id", user_id, headers)
    if row_idx:
        col = headers.index("is_blocked") + 1
        ws.update_cell(row_idx, col, "TRUE" if blocked else "FALSE")


# ─── Plans ────────────────────────────────────────────────────────────────────

def get_active_vpn_plans() -> List[Dict]:
    plans = _sheet_to_dicts(get_sheet("vpn_plans"))
    return [p for p in plans if str(p.get("status", "")).lower() == "active"]


def get_active_zoom_plans() -> List[Dict]:
    plans = _sheet_to_dicts(get_sheet("zoom_plans"))
    return [p for p in plans if str(p.get("status", "")).lower() == "active"]


def get_active_canva_plans() -> List[Dict]:
    plans = _sheet_to_dicts(get_sheet("canva_plans"))
    return [p for p in plans if str(p.get("status", "")).lower() == "active"]


def get_plan(sheet_name: str, plan_id: str) -> Optional[Dict]:
    records = _sheet_to_dicts(get_sheet(sheet_name))
    for r in records:
        if str(r.get("id")) == str(plan_id):
            return r
    return None


def get_active_payment_methods() -> List[Dict]:
    methods = _sheet_to_dicts(get_sheet("payment_methods"))
    return [m for m in methods if str(m.get("is_active", "")).upper() == "TRUE"]


def get_plan_days(product_type: str, plan_name: str, default: int = 30) -> int:
    """Look up duration in days for a product plan by name, falling back to default."""
    pt = (product_type or "").upper()
    sheet_name = {"ZOOM": "zoom_plans", "CANVA": "canva_plans", "VPN": "vpn_plans"}.get(pt)
    if not sheet_name or not plan_name:
        return default
    try:
        target = str(plan_name).strip().lower()
        for r in _sheet_to_dicts(get_sheet(sheet_name)):
            if str(r.get("name", "")).strip().lower() == target:
                days_val = int(float(r.get("days", default) or default))
                return days_val if days_val > 0 else default
    except Exception:
        pass
    return default


# ─── Orders ───────────────────────────────────────────────────────────────────

def _next_order_id(ws: gspread.Worksheet, headers: List[str]) -> str:
    """Generate the next sequential order ID (ORD-0001, ORD-0002, ...)."""
    col_idx = headers.index("order_id") + 1
    col_values = ws.col_values(col_idx)
    max_sheet_num = max(
        (num for v in col_values[1:] if (num := _parse_seq_order_num(v)) is not None),
        default=0,
    )
    cfg_raw = str(get_config("last_order_number", "0")).strip()
    cfg_num = int(cfg_raw) if (cfg_raw.isascii() and cfg_raw.isdigit()) else 0
    next_num = max(max_sheet_num, cfg_num) + 1
    return f"ORD-{next_num:04d}"


def create_order(user_id: int, chat_id: int, username: str,
                 product_type: str, plan_name: str, amount: int,
                 payment_method: str = "", customer_email: str = "") -> Dict:
    ws = get_sheet("orders")
    headers = SHEET_SCHEMAS["orders"]
    with _order_id_lock:
        order_id = _next_order_id(ws, headers)
        now = _now()

        # Expiry based on product (72h = 3 days for Zoom & Canva plans)
        from lib.config import VPN_ORDER_EXPIRY_HOURS, MANUAL_ORDER_EXPIRY_HOURS
        if product_type.upper() == "VPN":
            hours = VPN_ORDER_EXPIRY_HOURS
        else:
            hours = MANUAL_ORDER_EXPIRY_HOURS
        expires_at = (_corrected_utcnow() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")

        row = {h: "" for h in headers}
        row.update({
            "order_id": order_id,
            "user_id": user_id,
            "chat_id": chat_id,
            "username": username or "",
            "product_type": product_type,
            "plan_name": plan_name,
            "amount": amount,
            "status": "pending",
            "payment_method": payment_method,
            "customer_email": customer_email or "",
            "created_at": now,
            "expires_at": expires_at,
        })
        ws.append_row([row[h] for h in headers], value_input_option="RAW")
        seq = _parse_seq_order_num(order_id)
        if seq is not None:
            set_config("last_order_number", str(seq))
        return row


def get_order(order_id: str) -> Optional[Dict]:
    target = _normalize_order_id(order_id)
    for r in _orders_to_dicts():
        if _normalize_order_id(r.get("order_id")) == target:
            return r
    return None


def get_pending_orders() -> List[Dict]:
    records = _orders_to_dicts()
    return [
        r for r in records
        if str(r.get("status", "")).lower() in ("awaiting_review", "pending")
        and r.get("screenshot_file_id")
    ]


def get_latest_pending_order(user_id: int) -> Optional[Dict]:
    """Return the user's most recent unsubmitted, unexpired pending order."""
    records = _orders_to_dicts()
    now = _corrected_utcnow()
    for r in reversed(records):
        if str(r.get("user_id")) != str(user_id):
            continue
        if str(r.get("status", "")).lower() != "pending":
            continue
        if r.get("screenshot_file_id"):
            continue
        exp_str = str(r.get("expires_at", "")).strip()
        if exp_str:
            exp_dt = parse_sheet_datetime(exp_str)
            if exp_dt and now > exp_dt:
                continue
        return r
    return None


def get_user_orders(user_id: int) -> List[Dict]:
    records = _orders_to_dicts()
    return [r for r in records if str(r.get("user_id")) == str(user_id)]


def update_order(order_id: str, row_idx: Optional[int] = None, **kwargs):
    ws = get_sheet("orders")
    headers = SHEET_SCHEMAS["orders"]
    if not row_idx:
        row_idx = _find_row(ws, "order_id", order_id, headers)
    if not row_idx:
        return
    _update_row_fields(ws, row_idx, headers, kwargs)


def attach_screenshot(
    order_id: str,
    file_id: str,
    payment_method: str,
    ocr_data: Optional[Dict[str, Any]] = None,
    row_idx: Optional[int] = None,
    drive_url: str = "",
    ss_sent_at: str = "",
):
    fields: Dict[str, Any] = {
        "screenshot_file_id": file_id,
        "payment_method": payment_method,
        "status": "awaiting_review",
    }
    if ocr_data:
        fields.update({
            "ss_tx_time": str(ocr_data.get("transaction_time", "") or ""),
            "ss_tx_no": str(ocr_data.get("transaction_no", "") or ""),
            "ss_amount": str(ocr_data.get("amount", "") or ""),
            "ss_method": str(ocr_data.get("payment_method", "") or ""),
            "ss_text": str(ocr_data.get("raw_text", "") or "")[:1000],
        })
    if drive_url:
        fields["ss_drive_link"] = str(drive_url)
    if ss_sent_at:
        fields["ss_sent_at"] = str(ss_sent_at)
    update_order(order_id, row_idx=row_idx, **fields)


def approve_order(order_id: str, admin_note: str = "") -> Optional[Dict]:
    update_order(order_id, status="approved",
                 admin_note=admin_note, verified_at=_now())
    return get_order(order_id)


def decline_order(order_id: str, admin_note: str = ""):
    update_order(order_id, status="declined",
                 admin_note=admin_note, verified_at=_now())


def expire_old_orders():
    """Mark unsubmitted orders older than their expiry window (3 days for Zoom/Canva) as expired."""
    records = _orders_to_dicts()
    now = _corrected_utcnow()
    for r in records:
        if str(r.get("status", "")).lower() != "pending":
            continue
        if r.get("screenshot_file_id"):
            continue
        exp_dt = parse_sheet_datetime(r.get("expires_at", ""))
        if exp_dt is not None and now > exp_dt:
            update_order(r["order_id"], row_idx=r.get("_row_idx"), status="expired")


# ─── Subscriptions ────────────────────────────────────────────────────────────

def _parse_seq_sub_num(val: Any) -> Optional[int]:
    """Return sequential integer for SUB-0001..SUB-999999, ignoring legacy hex/integer IDs."""
    s = str(val).strip().upper() if val is not None else ""
    if s.startswith("SUB-"):
        suffix = s[4:]
        if suffix.isascii() and suffix.isdigit() and len(suffix) <= 6:
            return int(suffix)
    return None


def _next_sub_id(ws: gspread.Worksheet, headers: List[str]) -> str:
    """Generate the next sequential subscription ID (SUB-0001, SUB-0002, ...)."""
    col_idx = headers.index("id") + 1
    col_values = ws.col_values(col_idx)
    max_num = max(
        (num for v in col_values[1:] if (num := _parse_seq_sub_num(v)) is not None),
        default=0,
    )
    return f"SUB-{max_num + 1:04d}"


def _same_sub_target(r: Dict[str, Any], user_id: int, product_type: str, email: str = "") -> bool:
    if str(r.get("user_id")) != str(user_id):
        return False
    if str(r.get("product_type", "")).upper() != product_type.upper():
        return False
    r_email = str(r.get("email", "")).strip().lower()
    n_email = str(email or "").strip().lower()
    return (not r_email) or (not n_email) or (r_email == n_email)


def create_subscription(user_id: int, chat_id: int, product_type: str,
                        plan_name: str, days: int, key_or_link: str = "",
                        email: str = "", data_limit_gb: int = 0,
                        order_id: str = "", username: str = "",
                        extend_existing: bool = False) -> Dict:
    ws = get_sheet("subscriptions")
    headers = SHEET_SCHEMAS["subscriptions"]
    records = _sheet_to_dicts(ws)
    max_num = max(
        (num for r in records if (num := _parse_seq_sub_num(r.get("id"))) is not None),
        default=0,
    )
    sub_id = f"SUB-{max_num + 1:04d}"

    now = now_mmt()
    today_d = now.date()
    added_remaining = 0

    if extend_existing:
        active_matches = []
        for idx, r in enumerate(records):
            if str(r.get("status", "")).lower() != "active":
                continue
            if not _same_sub_target(r, user_id, product_type, email):
                continue
            exp_d = parse_sheet_date(r.get("expiry_date"))
            if exp_d is not None:
                rem = (exp_d - today_d).days
                active_matches.append((idx + 2, r.get("id", ""), max(0, rem)))
        if active_matches:
            added_remaining = max(rem for _, _, rem in active_matches)
            for m_row_idx, m_sub_id, _ in active_matches:
                _update_row_fields(ws, m_row_idx, headers, {"status": "renewed"})
                if m_sub_id:
                    try:
                        deactivate_manual_renewal(str(m_sub_id))
                    except Exception:
                        pass

    total_days = int(days) + added_remaining
    expiry = (now + timedelta(days=total_days)).strftime("%Y-%m-%d %H:%M:%S")

    row = {h: "" for h in headers}
    row.update({
        "id": sub_id,
        "user_id": user_id,
        "chat_id": chat_id,
        "username": username,
        "product_type": product_type,
        "plan_name": plan_name,
        "expiry_date": expiry,
        "status": "active",
        "key_or_link": key_or_link,
        "email": email,
        "data_limit_gb": data_limit_gb,
        "data_used_gb": 0,
        "reminder_3day_sent": "FALSE",
        "reminder_2day_sent": "FALSE",
        "reminder_1day_sent": "FALSE",
        "reminder_0day_sent": "FALSE",
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    })
    ws.append_row([row[h] for h in headers])

    # Link subscription to order
    if order_id:
        update_order(order_id, subscription_id=sub_id, status="completed")

    row["_added_remaining_days"] = added_remaining
    return row


def get_user_subscriptions(user_id: int) -> List[Dict]:
    records = _sheet_to_dicts(get_sheet("subscriptions"))
    today = now_mmt().date()
    res = []
    for r in records:
        if str(r.get("user_id")) != str(user_id):
            continue
        if str(r.get("status", "")).lower() != "active":
            continue
        rem = days_remaining_mmt(r.get("expiry_date"), today_mmt=today)
        if rem is not None and rem < 0:
            continue
        res.append(r)
    return res


def is_renewal_eligible(user_id: int, product_type: str) -> bool:
    """
    Return True if the user qualifies for a renewal discount price.
    Eligible when they have an active subscription OR one that expired
    within the last 3 days (MMT calendar date) for the given product type.
    """
    records = _sheet_to_dicts(get_sheet("subscriptions"))
    cutoff = now_mmt().date() - timedelta(days=3)
    for r in records:
        if str(r.get("user_id")) != str(user_id):
            continue
        if str(r.get("product_type", "")).upper() != product_type.upper():
            continue
        exp_date = parse_sheet_date(r.get("expiry_date"))
        if exp_date is not None and exp_date >= cutoff:
            return True
    return False


def get_all_active_subscriptions() -> List[Dict]:
    records = _sheet_to_dicts(get_sheet("subscriptions"))
    res = []
    for idx, r in enumerate(records):
        if str(r.get("status", "")).lower() == "active":
            r["_row_idx"] = idx + 2
            res.append(r)
    return res


def update_subscription(sub_id: str, row_idx: Optional[int] = None, **kwargs):
    ws = get_sheet("subscriptions")
    headers = SHEET_SCHEMAS["subscriptions"]
    if not row_idx:
        row_idx = _find_row(ws, "id", sub_id, headers)
    if not row_idx:
        return
    _update_row_fields(ws, row_idx, headers, kwargs)


def expire_subscription(sub_id: str, row_idx: Optional[int] = None):
    update_subscription(sub_id, row_idx=row_idx, status="expired")


# ─── Coupons ──────────────────────────────────────────────────────────────────

def get_coupon(code: str) -> Optional[Dict]:
    records = _sheet_to_dicts(get_sheet("coupons"))
    for r in records:
        if str(r.get("code", "")).upper() == code.upper():
            return r
    return None


def get_all_coupons() -> List[Dict]:
    return _sheet_to_dicts(get_sheet("coupons"))


def create_coupon(code: str, product_type: str, plan_name: str, days: int,
                  max_uses: int = 1, expires_at: str = "") -> Dict:
    ws = get_sheet("coupons")
    headers = SHEET_SCHEMAS["coupons"]
    row = {h: "" for h in headers}
    row.update({
        "code": code.upper(),
        "product_type": product_type,
        "plan_name": plan_name,
        "days": days,
        "discount_pct": 100,
        "max_uses": max_uses,
        "used_count": 0,
        "is_active": "TRUE",
        "created_at": _now(),
        "expires_at": expires_at,
    })
    ws.append_row([row[h] for h in headers])
    return row


def use_coupon(code: str, user_id: int, sub_id: str) -> bool:
    ws = get_sheet("coupons")
    headers = SHEET_SCHEMAS["coupons"]
    coupon = get_coupon(code)
    if not coupon:
        return False

    max_uses = int(coupon.get("max_uses", 1) or 1)
    used = int(coupon.get("used_count", 0) or 0)
    if used >= max_uses:
        return False

    row_idx = _find_row(ws, "code", code.upper(), headers)
    if row_idx:
        col = headers.index("used_count") + 1
        ws.update_cell(row_idx, col, used + 1)
        if used + 1 >= max_uses:
            ac_col = headers.index("is_active") + 1
            ws.update_cell(row_idx, ac_col, "FALSE")

    # Log use
    use_ws = get_sheet("coupon_uses")
    use_headers = SHEET_SCHEMAS["coupon_uses"]
    use_row = {h: "" for h in use_headers}
    use_row.update({
        "id": _gen_id(),
        "code": code.upper(),
        "user_id": user_id,
        "used_at": _now(),
        "subscription_id": sub_id,
    })
    use_ws.append_row([use_row[h] for h in use_headers])
    return True


def has_used_coupon(code: str, user_id: int) -> bool:
    records = _sheet_to_dicts(get_sheet("coupon_uses"))
    for r in records:
        if str(r.get("code", "")).upper() == code.upper() and \
           str(r.get("user_id")) == str(user_id):
            return True
    return False


def toggle_coupon_active(code: str) -> Optional[bool]:
    """Toggle a coupon's is_active flag and return the new boolean state."""
    ws = get_sheet("coupons")
    headers = SHEET_SCHEMAS["coupons"]
    coupon = get_coupon(code)
    if not coupon:
        return None
    currently_active = str(coupon.get("is_active", "")).upper() == "TRUE"
    new_val = "FALSE" if currently_active else "TRUE"
    row_idx = _find_row(ws, "code", coupon["code"], headers)
    if row_idx:
        col = headers.index("is_active") + 1
        ws.update_cell(row_idx, col, new_val)
    return not currently_active


# ─── Rate Limiting ────────────────────────────────────────────────────────────

def check_rate_limit(user_id: int, limit_seconds: int = 3) -> bool:
    """Returns True if allowed, False if rate-limited."""
    ws = get_sheet("rate_limits")
    headers = SHEET_SCHEMAS["rate_limits"]
    records = _sheet_to_dicts(ws)
    now = datetime.utcnow()

    for r in records:
        if str(r.get("user_id")) == str(user_id):
            last_str = r.get("last_request_at", "")
            try:
                last = datetime.strptime(str(last_str), "%Y-%m-%d %H:%M:%S")
                if (now - last).total_seconds() < limit_seconds:
                    return False
                # Update timestamp
                row_idx = _find_row(ws, "user_id", user_id, headers)
                if row_idx:
                    col = headers.index("last_request_at") + 1
                    ws.update_cell(row_idx, col, now.strftime("%Y-%m-%d %H:%M:%S"))
            except Exception:
                pass
            return True

    # New user - insert
    row = [str(user_id), now.strftime("%Y-%m-%d %H:%M:%S")]
    ws.append_row(row)
    return True


# ─── Stats / Reports ──────────────────────────────────────────────────────────

def get_stats() -> Dict:
    users = get_all_users()
    orders = _orders_to_dicts()
    subs = get_all_active_subscriptions()

    total_users = len(users)
    total_orders = len(orders)
    approved = [
        o for o in orders
        if str(o.get("status", "")).lower() in ("approved", "completed", "verified")
    ]
    pending = [
        o for o in orders
        if str(o.get("status", "")).lower() in ("pending", "awaiting_review")
    ]
    active_subs = len(subs)

    revenue = sum(int(float(o.get("amount", 0) or 0)) for o in approved)

    # Today's orders (MMT calendar day)
    today_mmt_str = now_mmt().strftime("%Y-%m-%d")
    today_orders = []
    for o in approved:
        vdt = parse_sheet_datetime(o.get("verified_at", ""))
        if vdt and (vdt + MMT_OFFSET).strftime("%Y-%m-%d") == today_mmt_str:
            today_orders.append(o)
    today_revenue = sum(int(float(o.get("amount", 0) or 0)) for o in today_orders)

    return {
        "total_users": total_users,
        "total_orders": total_orders,
        "approved_orders": len(approved),
        "pending_orders": len(pending),
        "active_subscriptions": active_subs,
        "total_revenue": revenue,
        "today_orders": len(today_orders),
        "today_revenue": today_revenue,
    }


# ─── System Config ────────────────────────────────────────────────────────────

def get_config(key: str, default: str = "") -> str:
    records = _sheet_to_dicts(get_sheet("system_config"))
    for r in records:
        if r.get("key") == key:
            return str(r.get("value", default))
    return default


def set_config(key: str, value: str):
    ws = get_sheet("system_config")
    headers = SHEET_SCHEMAS["system_config"]
    row_idx = _find_row(ws, "key", key, headers)
    if row_idx:
        _update_row_fields(ws, row_idx, headers, {"value": value, "updated_at": _now()})
        return
    ws.append_row([key, value, _now()], value_input_option="RAW")


# ─── Persisted Chat State (Serverless-Safe) ───────────────────────────────────

def get_user_state(chat_id: int) -> Optional[Dict[str, Any]]:
    """Return persisted state row for chat_id, or None if no row exists."""
    ws = get_sheet("user_states")
    records = ws.get_all_records(default_blank="", numericise_ignore=["all"])
    target = str(chat_id)
    for idx, r in enumerate(records):
        if str(r.get("chat_id", "")).strip() == target:
            raw_data = r.get("data", "")
            try:
                parsed = json.loads(raw_data) if raw_data else {}
            except Exception:
                parsed = {}
            if not isinstance(parsed, dict):
                parsed = {}
            return {
                "state": str(r.get("state", "")).strip(),
                "data": parsed,
                "updated_at": str(r.get("updated_at", "")),
                "_row_idx": idx + 2,
            }
    return None


def set_user_state(chat_id: int, state: str, data: Optional[Dict[str, Any]] = None, row_idx: Optional[int] = None):
    """Create or update the persisted state for chat_id in Google Sheets."""
    ws = get_sheet("user_states")
    headers = SHEET_SCHEMAS["user_states"]
    payload = json.dumps(data or {})
    now = _now()
    if not row_idx:
        row_idx = _find_row(ws, "chat_id", str(chat_id), headers)
    if row_idx:
        _update_row_fields(ws, row_idx, headers, {
            "state": state,
            "data": payload,
            "updated_at": now,
        })
    else:
        ws.append_row([str(chat_id), state, payload, now], value_input_option="RAW")


def clear_user_state(chat_id: int, row_idx: Optional[int] = None):
    """Reset persisted state for chat_id to idle (no-op if no row exists)."""
    ws = get_sheet("user_states")
    headers = SHEET_SCHEMAS["user_states"]
    if not row_idx:
        row_idx = _find_row(ws, "chat_id", str(chat_id), headers)
    if row_idx:
        _update_row_fields(ws, row_idx, headers, {
            "state": "idle",
            "data": "{}",
            "updated_at": _now(),
        })


# ─── Manual Order Creation (Admin) ────────────────────────────────────────────

def create_manual_subscription(user_id: int, chat_id: int, username: str,
                                product_type: str, plan_name: str,
                                days: int, key_or_link: str = "",
                                needs_manual_renewal: bool = False) -> Dict:
    """Admin creates a subscription directly, bypassing payment flow."""
    sub = create_subscription(
        user_id=user_id,
        chat_id=chat_id,
        product_type=product_type,
        plan_name=plan_name,
        days=days,
        key_or_link=key_or_link,
        username=username,
    )

    # Create a completed order record for audit trail
    order = create_order(
        user_id=user_id,
        chat_id=chat_id,
        username=username,
        product_type=product_type,
        plan_name=plan_name,
        amount=0,  # Manual — no charge recorded
    )
    update_order(order["order_id"], status="manual", subscription_id=sub["id"])
    sub["order_id"] = order["order_id"]

    # If this is a long plan needing 41/42-day manual renewal, register it
    if needs_manual_renewal:
        register_manual_renewal(sub["id"], user_id, username,
                                product_type, plan_name, sub["expiry_date"], plan_days=days)

    return sub

# ─── Manual Renewal Tracking (41/42-day admin reminders) ────────────────────
# Rule: plans >= 90 days → remind every 41 days
#       plans  < 90 days → remind every 42 days

RENEWAL_INTERVAL_LONG  = 41   # days for plans >= 90 days (3M, 6M, 1Y, etc.)
RENEWAL_INTERVAL_SHORT = 42   # days for shorter plans (28d, 30d, 42d)


def _renewal_interval(plan_days: int) -> int:
    """Return the correct reminder interval based on plan duration."""
    return RENEWAL_INTERVAL_LONG if plan_days >= 90 else RENEWAL_INTERVAL_SHORT


def register_manual_renewal(sub_id: str, user_id: int, username: str,
                             product_type: str, plan_name: str,
                             expiry_date: str, plan_days: int = 0):
    """Register a subscription for admin reminder cycle.
    Uses 41-day interval for long plans (>=90 days), 42-day for shorter."""
    interval = _renewal_interval(plan_days)
    ws = get_sheet("manual_renewals")
    headers = SHEET_SCHEMAS["manual_renewals"]
    now = now_mmt()
    next_remind = (now + timedelta(days=interval)).strftime("%Y-%m-%d %H:%M:%S")

    # Remove old entry if exists
    existing = _find_row(ws, "sub_id", sub_id, headers)
    if existing:
        ws.delete_rows(existing)

    row = {h: "" for h in headers}
    row.update({
        "sub_id": sub_id,
        "user_id": user_id,
        "username": username or "",
        "product_type": product_type,
        "plan_name": plan_name,
        "expiry_date": expiry_date,
        "last_reminded_at": "",
        "next_remind_at": next_remind,
        "is_active": "TRUE",
    })
    ws.append_row([row[h] for h in headers])


def get_manual_renewals_due() -> List[Dict]:
    """Return renewals where MMT calendar date >= next_remind_at date AND still active."""
    records = _sheet_to_dicts(get_sheet("manual_renewals"))
    today = now_mmt().date()
    due = []
    for idx, r in enumerate(records):
        if str(r.get("is_active", "")).upper() != "TRUE":
            continue
        next_d = parse_sheet_date(r.get("next_remind_at", ""))
        if next_d is not None and today >= next_d:
            r["_row_idx"] = idx + 2
            due.append(r)
    return due


def mark_manual_renewal_reminded(sub_id: str, plan_days: int = 0, row_idx: Optional[int] = None):
    """After admin is notified, push next_remind_at forward.
    Uses 41 days for long plans (>=90d), 42 days for shorter plans."""
    ws = get_sheet("manual_renewals")
    headers = SHEET_SCHEMAS["manual_renewals"]
    if not row_idx:
        row_idx = _find_row(ws, "sub_id", sub_id, headers)
    if not row_idx:
        return
    if plan_days <= 0:
        try:
            row_vals = ws.row_values(row_idx)
            pt_idx = headers.index("product_type")
            pn_idx = headers.index("plan_name")
            pt = row_vals[pt_idx] if pt_idx < len(row_vals) else ""
            pn = row_vals[pn_idx] if pn_idx < len(row_vals) else ""
            if pt and pn:
                plan_days = get_plan_days(pt, pn, default=0)
        except Exception:
            pass
    interval = _renewal_interval(plan_days)
    now = now_mmt()
    next_remind = (now + timedelta(days=interval)).strftime("%Y-%m-%d %H:%M:%S")
    _update_row_fields(ws, row_idx, headers, {
        "last_reminded_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "next_remind_at": next_remind,
    })


def deactivate_manual_renewal(sub_id: str, row_idx: Optional[int] = None):
    """Stop reminders for a subscription (e.g., expired or cancelled)."""
    ws = get_sheet("manual_renewals")
    headers = SHEET_SCHEMAS["manual_renewals"]
    if not row_idx:
        row_idx = _find_row(ws, "sub_id", sub_id, headers)
    if row_idx:
        _update_row_fields(ws, row_idx, headers, {"is_active": "FALSE"})


def update_manual_renewal_expiry(sub_id: str, new_expiry: str):
    """Update expiry date after admin has renewed the provider account and reset expiry reminders."""
    ws = get_sheet("manual_renewals")
    headers = SHEET_SCHEMAS["manual_renewals"]
    row_idx = _find_row(ws, "sub_id", sub_id, headers)
    if row_idx:
        _update_row_fields(ws, row_idx, headers, {"expiry_date": new_expiry, "is_active": "TRUE"})
    update_subscription(
        sub_id,
        expiry_date=new_expiry,
        status="active",
        reminder_3day_sent="FALSE",
        reminder_2day_sent="FALSE",
        reminder_1day_sent="FALSE",
        reminder_0day_sent="FALSE",
    )


# ─── Bulk Import Helpers ──────────────────────────────────────────────────────

def bulk_import_users(rows: List[Dict]):
    """Import list of user dicts — skips existing user_ids."""
    ws = get_sheet("users")
    headers = SHEET_SCHEMAS["users"]
    existing_ids = {str(r.get("user_id")) for r in _sheet_to_dicts(ws)}
    new_rows = []
    for u in rows:
        if str(u.get("user_id")) in existing_ids:
            continue
        row = {h: "" for h in headers}
        row.update({
            "user_id": u.get("user_id", ""),
            "username": u.get("username", ""),
            "first_name": u.get("first_name", ""),
            "chat_id": u.get("chat_id") or u.get("user_id", ""),
            "joined_at": u.get("joined_at", _now()),
            "last_active": u.get("last_active", _now()),
            "is_blocked": "TRUE" if u.get("is_blocked") else "FALSE",
            "total_orders": u.get("total_orders", 0),
        })
        new_rows.append([row[h] for h in headers])
    if new_rows:
        ws.append_rows(new_rows)
    return len(new_rows)


def bulk_import_subscriptions(rows: List[Dict]):
    """Import list of subscription dicts — skips existing sub IDs."""
    ws = get_sheet("subscriptions")
    headers = SHEET_SCHEMAS["subscriptions"]
    existing_ids = {str(r.get("id")) for r in _sheet_to_dicts(ws)}
    new_rows = []
    for s in rows:
        if str(s.get("id")) in existing_ids:
            continue
        row = {h: "" for h in headers}
        row.update({
            "id": s.get("id", "SUB-" + _gen_id()),
            "user_id": s.get("user_id", ""),
            "chat_id": s.get("chat_id") or s.get("user_id", ""),
            "username": s.get("username", ""),
            "product_type": s.get("product_type", ""),
            "plan_name": s.get("plan_name", ""),
            "expiry_date": s.get("expiry_date", ""),
            "status": s.get("status", "active"),
            "key_or_link": s.get("key_or_link") or s.get("email", ""),
            "email": s.get("email", ""),
            "data_limit_gb": s.get("data_limit_gb", 0),
            "data_used_gb": s.get("data_used_gb", 0),
            "reminder_3day_sent": "FALSE",
            "reminder_2day_sent": "FALSE",
            "reminder_1day_sent": "FALSE",
            "reminder_0day_sent": "FALSE",
            "created_at": s.get("created_at", _now()),
        })
        new_rows.append([row[h] for h in headers])
    if new_rows:
        ws.append_rows(new_rows)
    return len(new_rows)

