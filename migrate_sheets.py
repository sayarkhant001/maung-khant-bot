"""
migrate_sheets.py — Run this locally to add missing columns to Google Sheets.

Usage:
    python migrate_sheets.py

This script compares SHEET_SCHEMAS against the actual column headers in each
Google Sheet tab and appends any missing columns automatically.
"""
import sys
import os

# Load .env
from dotenv import load_dotenv
load_dotenv()

import base64
import json
import gspread
from google.oauth2.service_account import Credentials

SPREADSHEET_ID  = os.environ["GOOGLE_SPREADSHEET_ID"]
SA_JSON_B64     = os.environ["GOOGLE_SERVICE_ACCOUNT_JSON_BASE64"]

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
    "manual_renewals": [
        "sub_id", "user_id", "username", "product_type", "plan_name",
        "expiry_date", "last_reminded_at", "next_remind_at", "is_active"
    ],
}


def get_client():
    json_bytes = base64.b64decode(SA_JSON_B64)
    info = json.loads(json_bytes.decode("utf-8"))
    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_info(info, scopes=scopes)
    return gspread.authorize(creds)


def migrate():
    print("Connecting to Google Sheets...")
    client = get_client()
    ss = client.open_by_key(SPREADSHEET_ID)

    existing_tabs = {ws.title: ws for ws in ss.worksheets()}

    for sheet_name, expected_cols in SHEET_SCHEMAS.items():
        print(f"\n{'-'*50}")
        print(f"Sheet: {sheet_name}")

        if sheet_name not in existing_tabs:
            print(f"  [CREATE] Tab '{sheet_name}' does not exist -- creating...")
            ws = ss.add_worksheet(title=sheet_name, rows=1000, cols=len(expected_cols) + 2)
            ws.append_row(expected_cols)
            print(f"  OK Created with {len(expected_cols)} columns.")
            continue

        ws = existing_tabs[sheet_name]

        # Read current headers (row 1)
        try:
            headers = ws.row_values(1)
        except Exception as e:
            print(f"  WARN Could not read headers: {e}")
            continue

        missing = [c for c in expected_cols if c not in headers]

        if not missing:
            print(f"  OK All {len(expected_cols)} columns present -- no changes needed.")
            continue

        print(f"  Missing columns: {missing}")
        needed_cols = len(headers) + len(missing)
        if needed_cols > ws.col_count:
            ws.add_cols(needed_cols - ws.col_count)
            print(f"  + Expanded sheet columns to {needed_cols}.")
        for col_name in missing:
            next_col = len(headers) + 1
            ws.update_cell(1, next_col, col_name)
            headers.append(col_name)
            print(f"  + Added column '{col_name}' at column {next_col}.")

        print(f"  OK Done -- added {len(missing)} column(s).")

    print(f"\n{'='*50}")
    print("Migration complete!")


if __name__ == "__main__":
    migrate()
