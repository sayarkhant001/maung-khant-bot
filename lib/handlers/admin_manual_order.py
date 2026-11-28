"""
Admin: Manual Order Creation & Renewal Tracking (serverless-safe via user_states)
Admin can create a subscription for any user directly — no payment required.
Also handles 41/42-day manual renewal acknowledgement.
"""
import telebot
from telebot import types
from datetime import datetime, timedelta

from lib import sheets, config
from lib.messages import MANUAL_ORDER_CREATED, ERROR_GENERIC
from lib.bot_helpers import admin_main_keyboard, escape_md, sanitize_code, send_markdown_safe


def is_admin(user_id: int) -> bool:
    return user_id == config.ADMIN_ID


def handle_manual_order_step(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    """Serverless-safe state machine for the 5-step /manual_order flow."""
    if message.text == "❌ Cancel":
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(
            message.chat.id,
            "❌ Manual order cancelled.",
            reply_markup=types.ReplyKeyboardRemove(),
        )
        return

    step = state_data.get("step", "user_id")
    s = dict(state_data.get("data") or {})
    text = (message.text or "").strip()

    if step == "user_id":
        try:
            user_id = int(text)
        except ValueError:
            bot.send_message(message.chat.id, "❌ Invalid ID. Enter a numeric Telegram user ID:")
            return

        user = sheets.get_user(user_id)
        s["user_id"] = user_id
        s["username"] = user.get("username", "") if user else ""
        s["chat_id"] = int(user.get("chat_id") or user_id) if user else user_id
        s["first_name"] = user.get("first_name", "") if user else ""

        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "product", "data": s},
            row_idx=row_idx,
        )
        display = f"@{escape_md(user['username'])}" if user and user.get("username") else f"ID:{user_id}"
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ User: *{display}*\n\n📋 *Step 2/5* — Select *Product Type*:",
            reply_markup=_product_markup(),
        )

    elif step == "product":
        product = text.upper()
        if product not in ("ZOOM", "CANVA"):
            bot.send_message(message.chat.id, "❌ Choose: ZOOM or CANVA", reply_markup=_product_markup())
            return

        s["product_type"] = product
        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "plan", "data": s},
            row_idx=row_idx,
        )
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ Product: *{product}*\n\n📋 *Step 3/5* — Enter *Plan Name*\n_(e.g. Zoom 1 Month, Canva 1 Year)_",
            reply_markup=_cancel_markup(),
        )

    elif step == "plan":
        s["plan_name"] = text
        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "days", "data": s},
            row_idx=row_idx,
        )
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ Plan: *{escape_md(text)}*\n\n📋 *Step 4/5* — How many *days* is this subscription valid?\n_(e.g. 30, 365)_",
            reply_markup=_cancel_markup(),
        )

    elif step == "days":
        try:
            days = int(text)
            if days <= 0:
                raise ValueError
        except ValueError:
            bot.send_message(message.chat.id, "❌ Enter a valid number of days (e.g. 30):")
            return

        s["days"] = days
        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "delivery", "data": s},
            row_idx=row_idx,
        )
        bot.send_message(
            message.chat.id,
            f"✅ Duration: *{days} days*\n\n"
            f"📋 *Step 5/5* — Enter *delivery info* to send to customer\n"
            f"_(Account credentials, invite link, etc. Type `-` to skip)_",
            parse_mode="Markdown",
            reply_markup=_cancel_markup(),
        )

    elif step == "delivery":
        delivery = "" if text == "-" else text
        s["key_or_link"] = delivery
        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "confirm", "data": s},
            row_idx=row_idx,
        )

        expiry = (datetime.utcnow() + timedelta(days=int(s["days"]))).strftime("%Y-%m-%d")
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
        markup.add("✅ Confirm (Normal)")
        markup.add("🔁 Confirm + Track 42-day Renewals")
        markup.add("❌ Cancel")

        send_markdown_safe(
            bot,
            message.chat.id,
            f"📋 *Confirm Manual Order*\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"User:    @{escape_md(s.get('username') or str(s['user_id']))}\n"
            f"Product: {escape_md(s['product_type'])}\n"
            f"Plan:    {escape_md(s['plan_name'])}\n"
            f"Days:    {s['days']}\n"
            f"Expiry:  {expiry}\n"
            f"Delivery: {escape_md('(none)' if not delivery else delivery[:40])}\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"Choose *Confirm + Track 42-day Renewals* if you need to manually "
            f"renew this account every 42 days and want reminders.",
            reply_markup=markup,
        )

    elif step == "confirm":
        needs_renewal = "42" in text
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        try:
            sub = sheets.create_manual_subscription(
                user_id=int(s["user_id"]),
                chat_id=int(s["chat_id"]),
                username=s.get("username", ""),
                product_type=s["product_type"],
                plan_name=s["plan_name"],
                days=int(s["days"]),
                key_or_link=s.get("key_or_link", ""),
                needs_manual_renewal=needs_renewal,
            )
        except Exception as e:
            bot.send_message(
                message.chat.id,
                f"❌ Error creating subscription: {e}",
                reply_markup=types.ReplyKeyboardRemove(),
            )
            return

        expiry = str(sub.get("expiry_date", ""))[:10]
        renewal_note = "\n🔁 *42-day renewal reminders enabled.*" if needs_renewal else ""

        bot.send_message(
            message.chat.id,
            f"✅ Manual subscription created!\n"
            f"Sub ID: `{sub['id']}`\nExpiry: {expiry}{renewal_note}",
            parse_mode="Markdown",
            reply_markup=types.ReplyKeyboardRemove(),
        )

        try:
            delivery_text = s.get("key_or_link", "")
            customer_msg = MANUAL_ORDER_CREATED.format(
                order_id=sub["id"],
                product=escape_md(s["product_type"]),
                plan_name=escape_md(s["plan_name"]),
                expiry=expiry,
            )
            if delivery_text:
                customer_msg += f"\n\n📦 *Your Access Details:*\n`{sanitize_code(delivery_text)}`"
            send_markdown_safe(bot, int(s["chat_id"]), customer_msg)

            try:
                import io as _io
                from lib.receipt import generate_receipt
                start_str = sub.get("created_at", datetime.utcnow().strftime("%Y-%m-%d"))
                if hasattr(start_str, "strftime"):
                    start_str = start_str.strftime("%Y-%m-%d")
                start_str = str(start_str)[:10]
                receipt_png = generate_receipt(
                    order_id=sub["id"],
                    product=s["product_type"],
                    plan_name=s["plan_name"],
                    start_date=start_str,
                    expiry_date=expiry,
                    username=s.get("username", ""),
                )
                bot.send_photo(
                    int(s["chat_id"]),
                    _io.BytesIO(receipt_png),
                    caption="🧾 *Your Official Receipt*\nKhant Digital Products • @KhantsManagerBot",
                    parse_mode="Markdown",
                )
            except Exception as _re:
                print(f"Receipt error: {_re}")
        except Exception as e:
            bot.send_message(message.chat.id, f"⚠️ Could not notify customer: {e}")


def handle_renewal_expiry_input(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    sub_id = state_data.get("sub_id", "")
    new_expiry = (message.text or "").strip()
    if new_expiry == "❌ Cancel":
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(message.chat.id, "Cancelled.", reply_markup=types.ReplyKeyboardRemove())
        return
    try:
        datetime.strptime(new_expiry, "%Y-%m-%d")
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        sheets.update_manual_renewal_expiry(sub_id, new_expiry + " 00:00:00")
        sheets.mark_manual_renewal_reminded(sub_id)
        bot.send_message(
            message.chat.id,
            f"✅ `{sanitize_code(sub_id)}` expiry updated to `{new_expiry}`.\n"
            f"Next reminder scheduled.",
            parse_mode="Markdown",
        )
    except ValueError:
        bot.send_message(message.chat.id, "❌ Invalid date format. Use YYYY-MM-DD")


def register(bot: telebot.TeleBot):

    @bot.callback_query_handler(func=lambda c: c.data == "admin_manual_order")
    def cb_manual_order(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_manual_order", {"step": "user_id", "data": {}})
        bot.send_message(
            call.message.chat.id,
            "📋 *Manual Order — Step 1/5*\n\n"
            "Enter the *Telegram User ID* of the customer\n"
            "_(They must have started the bot at least once)_",
            parse_mode="Markdown",
            reply_markup=_cancel_markup(),
        )

    @bot.message_handler(commands=["manual_order"])
    def cmd_manual_order(message: types.Message):
        if not is_admin(message.from_user.id):
            return
        bot.clear_step_handler_by_chat_id(message.chat.id)
        sheets.set_user_state(message.chat.id, "admin_manual_order", {"step": "user_id", "data": {}})
        bot.send_message(
            message.chat.id,
            "📋 *Manual Order — Step 1/5*\n\n"
            "Enter the *Telegram User ID* of the customer:",
            parse_mode="Markdown",
            reply_markup=_cancel_markup(),
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_renewed_"))
    def cb_mark_renewed(call: types.CallbackQuery):
        """Admin taps 'Mark as Renewed' after doing the provider-side renewal."""
        if not is_admin(call.from_user.id):
            return
        sub_id = call.data.replace("admin_renewed_", "")
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_renewal_expiry", {"sub_id": sub_id})
        bot.send_message(
            call.message.chat.id,
            f"📅 Enter new expiry date for `{sanitize_code(sub_id)}`\nFormat: `YYYY-MM-DD`",
            parse_mode="Markdown",
        )


def _cancel_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    markup.add("❌ Cancel")
    return markup


def _product_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    markup.add("ZOOM", "CANVA")
    markup.add("❌ Cancel")
    return markup
