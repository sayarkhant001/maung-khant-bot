"""
Cron job logic — exposes run_cron() and CRON_SECRET.
Called by api/index.py (Flask entrypoint) at GET /api/cron.
Runs daily at 2:30 AM UTC (exact 9:00 AM Myanmar / Yangon time).
Tasks:
  1. Expire old unsubmitted orders (72h = 3 days for Zoom & Canva plans)
  2. Send expiry reminders to subscribers (3d, 2d, 1d, and 0d Renew Now day) at 9:00 AM MMT
  3. Send 41/42-day manual renewal alerts to admin
"""
import os

import telebot

import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from lib import config, sheets
from lib.bot_helpers import escape_md, sanitize_code, send_markdown_safe
from lib.messages import (
    EXPIRY_REMINDER_3,
    EXPIRY_REMINDER_2,
    EXPIRY_REMINDER_1,
    EXPIRY_REMINDER_0,
    MANUAL_RENEWAL_REMINDER,
)

bot = telebot.TeleBot(config.BOT_TOKEN, parse_mode=None, threaded=False)

CRON_SECRET = os.getenv("CRON_SECRET", "")  # optional security header


def _parse_dt(val: str):
    """Parse any Google Sheets date/datetime string (ISO or M/D/YYYY)."""
    return sheets.parse_sheet_datetime(val)


def _renew_button() -> telebot.types.InlineKeyboardMarkup:
    markup = telebot.types.InlineKeyboardMarkup()
    markup.add(telebot.types.InlineKeyboardButton("🔄 ယခု သက်တမ်းတိုးမည်", callback_data="menu_buy"))
    return markup


def _has_newer_active_sub(sub: dict, all_active: list) -> bool:
    """
    Return True if this customer already has a strictly later-expiring active subscription
    for the same product & email/account (prevents false expiry messages on old rows).
    """
    sub_id = str(sub.get("id", ""))
    sub_exp = sheets.parse_sheet_date(sub.get("expiry_date", ""))
    if sub_exp is None:
        return False
    uid = str(sub.get("user_id", ""))
    pt = str(sub.get("product_type", "")).upper()
    s_email = str(sub.get("email", "")).strip().lower()

    for other in all_active:
        if str(other.get("id", "")) == sub_id:
            continue
        if str(other.get("user_id", "")) != uid:
            continue
        if str(other.get("product_type", "")).upper() != pt:
            continue
        o_email = str(other.get("email", "")).strip().lower()
        if s_email and o_email and s_email != o_email:
            continue
        other_exp = sheets.parse_sheet_date(other.get("expiry_date", ""))
        if other_exp is not None and other_exp > sub_exp:
            return True
    return False


def run_cron() -> dict:
    results = {
        "expired_orders": 0,
        "expiry_reminders_sent": 0,
        "expired_subs_marked": 0,
        "manual_renewal_alerts": 0,
        "errors": [],
    }
    today_mmt = sheets.now_mmt().date()

    # ── 1. Expire old unsubmitted orders ──────────────────────────────────────
    try:
        sheets.expire_old_orders()
        results["expired_orders"] = 1
    except Exception as e:
        results["errors"].append(f"expire_orders: {e}")

    # ── 2. Subscription expiry reminders (3d, 2d, 1d, 0d Renew Now) at 9:00 AM MMT ─
    try:
        subs = sheets.get_all_active_subscriptions()
        try:
            mr_records = sheets._sheet_to_dicts(sheets.get_sheet("manual_renewals"))
            active_mr_rows = {
                str(r.get("sub_id", "")): idx + 2
                for idx, r in enumerate(mr_records)
                if str(r.get("is_active", "")).upper() == "TRUE"
            }
        except Exception:
            active_mr_rows = {}

        renew_markup = _renew_button()

        for sub in subs:
            try:
                expiry_str = sub.get("expiry_date", "")
                exp_date = sheets.parse_sheet_date(expiry_str)
                if exp_date is None:
                    continue
                days_left = (exp_date - today_mmt).days
                chat_id = int(sub.get("chat_id") or sub.get("user_id"))
                sub_id = sub.get("id", "")
                row_idx = sub.get("_row_idx")
                product = str(sub.get("product_type", "subscription") or "subscription")
                plan_name = str(sub.get("plan_name", "") or product)
                exp_disp = exp_date.strftime("%Y-%m-%d")

                rem3 = str(sub.get("reminder_3day_sent", "")).upper()
                rem2 = str(sub.get("reminder_2day_sent", "")).upper()
                rem1 = str(sub.get("reminder_1day_sent", "")).upper()
                rem0 = str(sub.get("reminder_0day_sent", "")).upper()

                # Suppress notifications if customer already holds a newer active sub for same product
                superseded = _has_newer_active_sub(sub, subs)

                sent = False

                if days_left <= 0:
                    updates = {"status": "expired"}
                    if days_left == 0 and not superseded and rem0 != "TRUE":
                        try:
                            send_markdown_safe(
                                bot,
                                chat_id,
                                EXPIRY_REMINDER_0.format(
                                    product=escape_md(product),
                                    plan_name=escape_md(plan_name),
                                    expiry_date=exp_disp,
                                ),
                                reply_markup=renew_markup,
                            )
                            sent = True
                        except Exception as send_err:
                            results["errors"].append(f"send 0d sub {sub_id}: {send_err}")
                    if days_left <= 0 and rem0 != "TRUE":
                        updates["reminder_0day_sent"] = "TRUE"
                    sheets.update_subscription(sub_id, row_idx=row_idx, **updates)
                    if str(sub_id) in active_mr_rows:
                        sheets.deactivate_manual_renewal(sub_id, row_idx=active_mr_rows[str(sub_id)])
                    results["expired_subs_marked"] += 1

                elif superseded:
                    continue

                elif days_left == 1 and rem1 != "TRUE":
                    try:
                        send_markdown_safe(
                            bot,
                            chat_id,
                            EXPIRY_REMINDER_1.format(
                                product=escape_md(product),
                                plan_name=escape_md(plan_name),
                                expiry_date=exp_disp,
                            ),
                            reply_markup=renew_markup,
                        )
                        sent = True
                    except Exception as send_err:
                        results["errors"].append(f"send 1d sub {sub_id}: {send_err}")
                    sheets.update_subscription(sub_id, row_idx=row_idx, reminder_1day_sent="TRUE")

                elif days_left == 2 and rem2 != "TRUE":
                    try:
                        send_markdown_safe(
                            bot,
                            chat_id,
                            EXPIRY_REMINDER_2.format(
                                product=escape_md(product),
                                plan_name=escape_md(plan_name),
                                expiry_date=exp_disp,
                            ),
                            reply_markup=renew_markup,
                        )
                        sent = True
                    except Exception as send_err:
                        results["errors"].append(f"send 2d sub {sub_id}: {send_err}")
                    sheets.update_subscription(sub_id, row_idx=row_idx, reminder_2day_sent="TRUE")

                elif days_left == 3 and rem3 != "TRUE":
                    try:
                        send_markdown_safe(
                            bot,
                            chat_id,
                            EXPIRY_REMINDER_3.format(
                                product=escape_md(product),
                                plan_name=escape_md(plan_name),
                                expiry_date=exp_disp,
                            ),
                            reply_markup=renew_markup,
                        )
                        sent = True
                    except Exception as send_err:
                        results["errors"].append(f"send 3d sub {sub_id}: {send_err}")
                    sheets.update_subscription(sub_id, row_idx=row_idx, reminder_3day_sent="TRUE")

                if sent:
                    results["expiry_reminders_sent"] += 1

            except Exception as e:
                results["errors"].append(f"reminder sub {sub.get('id')}: {e}")

    except Exception as e:
        results["errors"].append(f"expiry_reminders: {e}")

    # ── 3. 41/42-day manual renewal alerts to ADMIN ───────────────────────────
    try:
        due = sheets.get_manual_renewals_due()

        for r in due:
            sub_id = r.get("sub_id", "")
            mr_row_idx = r.get("_row_idx")
            user_id = r.get("user_id", "")
            username = r.get("username", "N/A")
            product = r.get("product_type", "")
            plan = r.get("plan_name", "")
            exp_d = sheets.parse_sheet_date(r.get("expiry_date", ""))
            expiry_str = exp_d.strftime("%Y-%m-%d") if exp_d else str(r.get("expiry_date", ""))[:10]
            days_left = (exp_d - today_mmt).days if exp_d is not None else "?"

            # Deactivate stale manual renewals whose subscription already expired
            if isinstance(days_left, int) and days_left < 0:
                sheets.deactivate_manual_renewal(sub_id, row_idx=mr_row_idx)
                continue

            markup = telebot.types.InlineKeyboardMarkup()
            markup.add(
                telebot.types.InlineKeyboardButton(
                    "✅ သက်တမ်းတိုးပြီး မှတ်မည်",
                    callback_data=f"admin_renewed_{sub_id}"
                )
            )
            markup.add(
                telebot.types.InlineKeyboardButton(
                    "🔕 သတိပေးချက် ပိတ်မည်",
                    callback_data=f"admin_stop_renewal_{sub_id}"
                )
            )

            send_markdown_safe(
                bot,
                config.ADMIN_ID,
                MANUAL_RENEWAL_REMINDER.format(
                    username=escape_md(username),
                    user_id=user_id,
                    product=escape_md(product),
                    plan_name=escape_md(plan),
                    sub_id=sanitize_code(sub_id),
                    expiry=expiry_str,
                    days_left=days_left,
                ),
                reply_markup=markup,
            )

            plan_days = sheets.get_plan_days(product, plan, default=0)
            sheets.mark_manual_renewal_reminded(sub_id, plan_days=plan_days, row_idx=mr_row_idx)
            results["manual_renewal_alerts"] += 1

    except Exception as e:
        results["errors"].append(f"manual_renewals: {e}")

    return results
