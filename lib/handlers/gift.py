"""
Gift / Coupon redemption handler.
"""
import telebot
from telebot import types
from datetime import datetime

from lib import sheets, config
from lib.messages import (
    ERROR_INVALID_COUPON, ERROR_COUPON_CLAIMED,
    SUCCESS_COUPON_CLAIMED, ERROR_GENERIC
)
from lib.bot_helpers import back_to_main, esc, send_safe, edit_safe, guard_maintenance


def process_coupon_message(bot: telebot.TeleBot, message: types.Message):
    """Redeem coupon sent by user (serverless-safe, clears awaiting_coupon state)."""
    if guard_maintenance(bot, message.chat.id, message.from_user.id):
        return
    try:
        sheets.clear_user_state(message.chat.id)
    except Exception:
        pass

    code = message.text.strip().upper() if message.text else ""
    user_id = message.from_user.id

    if not code:
        send_safe(
            bot,
            message.chat.id,
            "❌ မှန်ကန်သော Coupon Code ကို ပေးပို့ပေးပါ။",
            reply_markup=back_to_main(),
        )
        return

    coupon = sheets.get_coupon(code)

    if not coupon or str(coupon.get("is_active", "")).upper() != "TRUE":
        send_safe(bot, message.chat.id, ERROR_INVALID_COUPON, reply_markup=back_to_main())
        return

    # Check expiry
    exp_str = coupon.get("expires_at", "")
    if exp_str:
        try:
            exp = datetime.strptime(str(exp_str), "%Y-%m-%d %H:%M:%S")
            if datetime.utcnow() > exp:
                send_safe(bot, message.chat.id, ERROR_INVALID_COUPON, reply_markup=back_to_main())
                return
        except Exception:
            pass

    # Check if user already used this coupon
    if sheets.has_used_coupon(code, user_id):
        send_safe(bot, message.chat.id, ERROR_COUPON_CLAIMED, reply_markup=back_to_main())
        return

    # Check uses limit
    max_uses = int(coupon.get("max_uses", 1) or 1)
    used = int(coupon.get("used_count", 0) or 0)
    if used >= max_uses:
        send_safe(bot, message.chat.id, ERROR_INVALID_COUPON, reply_markup=back_to_main())
        return

    # Activate subscription
    product_type = coupon.get("product_type", "").upper()
    plan_name = coupon.get("plan_name", "")
    days = int(coupon.get("days", 30) or 30)

    sheets.upsert_user(
        user_id=user_id,
        username=message.from_user.username or "",
        first_name=message.from_user.first_name or "",
        chat_id=message.chat.id,
    )

    sub = sheets.create_subscription(
        user_id=user_id,
        chat_id=message.chat.id,
        product_type=product_type,
        plan_name=plan_name,
        days=days,
        username=message.from_user.username or "",
        extend_existing=True,
    )

    # Mark coupon as used
    sheets.use_coupon(code, user_id, sub["id"])

    expiry_date = sub.get("expiry_date", "")
    if isinstance(expiry_date, str) and len(expiry_date) > 10:
        expiry_date = expiry_date[:10]

    send_safe(
        bot,
        message.chat.id,
        SUCCESS_COUPON_CLAIMED.format(
            product=esc(product_type),
            plan_name=esc(plan_name),
            expiry_date=esc(expiry_date),
        ),
        reply_markup=back_to_main(),
    )

    # Notify admin of coupon use
    try:
        uname = esc(message.from_user.username or str(user_id))
        send_safe(
            bot,
            config.ADMIN_ID,
            f"🎟️ Coupon <code>{esc(code)}</code> ကို @{uname} မှ အသုံးပြုသွားပါသည်\n"
            f"📦 {esc(product_type)} · {esc(plan_name)} · {days} ရက်",
        )
    except Exception:
        pass


def register(bot: telebot.TeleBot):

    @bot.callback_query_handler(func=lambda c: c.data == "menu_coupon")
    def cb_coupon_menu(call: types.CallbackQuery):
        if guard_maintenance(bot, call.message.chat.id, call.from_user.id, call.id, call.message.message_id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        try:
            sheets.set_user_state(call.message.chat.id, "awaiting_coupon", {})
        except Exception:
            pass
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🏠 ပင်မစာမျက်နှာ", callback_data="menu_home"))

        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            "🎟️ <b>Coupon အသုံးပြုရန်</b>\n\nသင်၏ Coupon Code ကို ရိုက်ထည့်ပေးပို့ပါ —",
            reply_markup=markup,
        )
