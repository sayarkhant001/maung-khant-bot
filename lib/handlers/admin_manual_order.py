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
    if message.text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(
            message.chat.id,
            "❌ Manual အော်ဒါ ဖန်တီးခြင်းကို ပယ်ဖျက်လိုက်ပါသည်။",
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
            bot.send_message(message.chat.id, "❌ User ID မှားနေပါသည်။ Telegram User ID (ဂဏန်း) ကိုသာ ထည့်သွင်းပါ -")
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
            f"✅ ဝယ်သူ: *{display}*\n\n📋 *အဆင့် ၂/၅* — *ဝန်ဆောင်မှု အမျိုးအစား* ရွေးချယ်ပါ -",
            reply_markup=_product_markup(),
        )

    elif step == "product":
        product = text.upper()
        if product not in ("ZOOM", "CANVA"):
            bot.send_message(message.chat.id, "❌ ZOOM သို့မဟုတ် CANVA ကို ရွေးချယ်ပါ", reply_markup=_product_markup())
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
            f"✅ ဝန်ဆောင်မှု: *{product}*\n\n📋 *အဆင့် ၃/၅* — *Plan အမည်* ရိုက်ထည့်ပါ\n_(ဥပမာ - Zoom 1 Month, Canva 1 Year)_",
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
            f"✅ Plan: *{escape_md(text)}*\n\n📋 *အဆင့် ၄/၅* — သက်တမ်း *ရက်အရေအတွက်* ရိုက်ထည့်ပါ\n_(ဥပမာ - 30, 365)_",
            reply_markup=_cancel_markup(),
        )

    elif step == "days":
        try:
            days = int(text)
            if days <= 0:
                raise ValueError
        except ValueError:
            bot.send_message(message.chat.id, "❌ မှန်ကန်သော ရက်အရေအတွက် (ဥပမာ - 30) ကို ထည့်သွင်းပါ -")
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
            f"✅ သက်တမ်း: *{days} ရက်*\n\n"
            f"📋 *အဆင့် ၅/၅* — ဝယ်သူထံ ပေးပို့မည့် *Account / Invite Link* ရိုက်ထည့်ပါ\n"
            f"_(မထည့်လိုပါက `-` ဟု ရိုက်ပို့ပါ)_",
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

        expiry = (sheets.now_mmt() + timedelta(days=int(s["days"]))).strftime("%Y-%m-%d")
        markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
        markup.add("✅ အတည်ပြုမည် (သာမန်)")
        markup.add("🔁 အတည်ပြု + 42 ရက် Renewal မှတ်မည်")
        markup.add("❌ ပယ်ဖျက်မည်")

        send_markdown_safe(
            bot,
            message.chat.id,
            f"📋 *Manual အော်ဒါ အတည်ပြုရန်*\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"👤 ဝယ်သူ:   @{escape_md(s.get('username') or str(s['user_id']))}\n"
            f"📦 ပစ္စည်း:   {escape_md(s['product_type'])}\n"
            f"📄 Plan:     {escape_md(s['plan_name'])}\n"
            f"⏳ ရက်:      {s['days']} ရက်\n"
            f"📅 ကုန်မည့်နေ့: {expiry}\n"
            f"🔑 Delivery: {escape_md('(မရှိ)' if not delivery else delivery[:40])}\n"
            f"━━━━━━━━━━━━━━━━━━━\n\n"
            f"42 ရက်တိုင်း ကိုယ်တိုင်သက်တမ်းတိုးရန် သတိပေးချက် လိုအပ်ပါက *42 ရက် Renewal* ကို ရွေးချယ်ပါ။",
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
                f"❌ Subscription ဖန်တီးရာတွင် အမှားရှိနေပါသည် - {e}",
                reply_markup=types.ReplyKeyboardRemove(),
            )
            return

        expiry = str(sub.get("expiry_date", ""))[:10]
        order_id_ref = sub.get("order_id") or sub["id"]
        renewal_note = "\n🔁 *42 ရက် သက်တမ်းတိုး သတိပေးချက် ဖွင့်ပြီးပါပြီ။*" if needs_renewal else ""

        bot.send_message(
            message.chat.id,
            f"✅ Manual Subscription ဖန်တီးပြီးပါပြီ!\n"
            f"🆔 Order ID: `{order_id_ref}`\n🔑 Sub ID: `{sub['id']}`\n📅 သက်တမ်းကုန်: {expiry}{renewal_note}",
            parse_mode="Markdown",
            reply_markup=types.ReplyKeyboardRemove(),
        )

        try:
            delivery_text = s.get("key_or_link", "")
            customer_msg = MANUAL_ORDER_CREATED.format(
                order_id=order_id_ref,
                product=escape_md(s["product_type"]),
                plan_name=escape_md(s["plan_name"]),
                expiry=expiry,
            )
            if delivery_text:
                customer_msg += f"\n\n📦 *သင်၏ အသုံးပြုရန် အချက်အလက် -*\n`{sanitize_code(delivery_text)}`"
            send_markdown_safe(bot, int(s["chat_id"]), customer_msg)

            try:
                import io as _io
                from lib.receipt import generate_receipt
                start_str = sub.get("created_at", sheets.now_mmt().strftime("%Y-%m-%d"))
                if hasattr(start_str, "strftime"):
                    start_str = start_str.strftime("%Y-%m-%d")
                start_str = str(start_str)[:10]
                receipt_png = generate_receipt(
                    order_id=order_id_ref,
                    product=s["product_type"],
                    plan_name=s["plan_name"],
                    start_date=start_str,
                    expiry_date=expiry,
                    username=s.get("username", ""),
                    issued_at=sheets.now_mmt(),
                )
                bot.send_photo(
                    int(s["chat_id"]),
                    _io.BytesIO(receipt_png),
                    caption="🧾 *သင်၏ တရားဝင် ငွေလက်ခံဖြတ်ပိုင်း (Receipt)*\nKhant Digital Products • @KhantsManagerBot",
                    parse_mode="Markdown",
                )
            except Exception as _re:
                print(f"Receipt error: {_re}")
        except Exception as e:
            bot.send_message(message.chat.id, f"⚠️ ဝယ်သူထံ အကြောင်းကြားရာတွင် အမှားရှိနေပါသည် - {e}")


def handle_renewal_expiry_input(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    sub_id = state_data.get("sub_id", "")
    new_expiry = (message.text or "").strip()
    if new_expiry in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(message.chat.id, "ပယ်ဖျက်လိုက်ပါသည်။", reply_markup=types.ReplyKeyboardRemove())
        return
    try:
        datetime.strptime(new_expiry, "%Y-%m-%d")
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        sheets.update_manual_renewal_expiry(sub_id, new_expiry + " 00:00:00")
        sheets.mark_manual_renewal_reminded(sub_id)
        bot.send_message(
            message.chat.id,
            f"✅ `{sanitize_code(sub_id)}` သက်တမ်းကုန်ရက်ကို `{new_expiry}` သို့ ပြောင်းလဲပြီးပါပြီ။\n"
            f"နောက်တစ်ကြိမ် သတိပေးချက် မှတ်တမ်းတင်ပြီးပါပြီ။",
            parse_mode="Markdown",
        )
    except ValueError:
        bot.send_message(message.chat.id, "❌ နေ့စွဲပုံစံ မှားနေပါသည်။ YYYY-MM-DD ပုံစံဖြင့် ထည့်သွင်းပါ")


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
            "📋 *Manual အော်ဒါ — အဆင့် ၁/၅*\n\n"
            "ဝယ်သူ၏ *Telegram User ID* ကို ရိုက်ထည့်ပါ\n"
            "_(Bot ကို အနည်းဆုံး ၁ ကြိမ် /start နှိပ်ထားသူ ဖြစ်ရပါမည်)_",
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
            "📋 *Manual အော်ဒါ — အဆင့် ၁/၅*\n\n"
            "ဝယ်သူ၏ *Telegram User ID* ကို ရိုက်ထည့်ပါ -",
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
            f"📅 `{sanitize_code(sub_id)}` အတွက် သက်တမ်းကုန်မည့်နေ့ အသစ်ကို ထည့်သွင်းပါ\nပုံစံ - `YYYY-MM-DD`",
            parse_mode="Markdown",
        )


def _cancel_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    markup.add("❌ ပယ်ဖျက်မည်")
    return markup


def _product_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    markup.add("ZOOM", "CANVA")
    markup.add("❌ ပယ်ဖျက်မည်")
    return markup
