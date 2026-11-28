"""
Admin: Manual Order Creation & Renewal Tracking (serverless-safe via user_states)
Admin can create a subscription for any user directly — no payment required.
Also handles 41/42-day manual renewal acknowledgement.
"""
import telebot
from telebot import types
from datetime import datetime, timedelta

from lib import sheets, config, products
from lib.messages import MANUAL_ORDER_CREATED, ERROR_GENERIC
from lib.bot_helpers import admin_main_keyboard, esc, send_safe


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
        display = f"@{esc(user['username'])}" if user and user.get("username") else f"ID:{user_id}"
        send_safe(
            bot,
            message.chat.id,
            f"✅ ဝယ်သူ: <b>{display}</b>\n\n📋 <b>အဆင့် ၂/၅</b> — <b>ဝန်ဆောင်မှု အမျိုးအစား</b> ရွေးချယ်ပါ —",
            reply_markup=_product_markup(),
        )

    elif step == "product":
        spec = products.get_product(text)
        manageable = {p.code for p in products.get_manageable_products()}
        if not spec or spec.code not in manageable:
            valid_list = " / ".join(sorted(manageable))
            bot.send_message(message.chat.id, f"❌ {valid_list} တစ်ခုခုကို ရွေးချယ်ပါ", reply_markup=_product_markup())
            return

        s["product_type"] = spec.code
        sheets.set_user_state(
            message.chat.id,
            "admin_manual_order",
            {"step": "plan", "data": s},
            row_idx=row_idx,
        )
        send_safe(
            bot,
            message.chat.id,
            f"✅ ဝန်ဆောင်မှု: <b>{esc(spec.code)}</b>\n\n📋 <b>အဆင့် ၃/၅</b> — <b>Plan အမည်</b> ရိုက်ထည့်ပါ\n<i>(ဥပမာ — Zoom 1 Month, Canva 1 Year)</i>",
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
        send_safe(
            bot,
            message.chat.id,
            f"✅ Plan: <b>{esc(text)}</b>\n\n📋 <b>အဆင့် ၄/၅</b> — သက်တမ်း <b>ရက်အရေအတွက်</b> ရိုက်ထည့်ပါ\n<i>(ဥပမာ — 30, 365)</i>",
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
        send_safe(
            bot,
            message.chat.id,
            f"✅ သက်တမ်း: <b>{days} ရက်</b>\n\n"
            f"📋 <b>အဆင့် ၅/၅</b> — ဝယ်သူထံ ပေးပို့မည့် <b>Account / Invite Link</b> ရိုက်ထည့်ပါ\n"
            f"<i>(မထည့်လိုပါက <code>-</code> ဟု ရိုက်ပို့ပါ)</i>",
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

        send_safe(
            bot,
            message.chat.id,
            f"📋 <b>Manual အော်ဒါ အတည်ပြုရန်</b>\n"
            "<blockquote>"
            f"👤 <b>ဝယ်သူ:</b> @{esc(s.get('username') or str(s['user_id']))}\n"
            f"📦 <b>ပစ္စည်း:</b> {esc(s['product_type'])}\n"
            f"📄 <b>Plan:</b> {esc(s['plan_name'])}\n"
            f"⏳ <b>ရက်:</b> {s['days']} ရက်\n"
            f"📅 <b>ကုန်မည့်နေ့:</b> <code>{expiry}</code>\n"
            f"🔑 <b>Delivery:</b> {esc('(မရှိ)' if not delivery else delivery[:40])}"
            "</blockquote>\n\n"
            "42 ရက်တိုင်း ကိုယ်တိုင်သက်တမ်းတိုးရန် သတိပေးချက် လိုအပ်ပါက <b>42 ရက် Renewal</b> ကို ရွေးချယ်ပါ။",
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
        renewal_note = "\n🔁 <b>42 ရက် သက်တမ်းတိုး သတိပေးချက် ဖွင့်ပြီးပါပြီ။</b>" if needs_renewal else ""

        send_safe(
            bot,
            message.chat.id,
            "✅ <b>Manual Subscription ဖန်တီးပြီးပါပြီ!</b>\n"
            f"🆔 <b>Order ID:</b> <code>{esc(order_id_ref)}</code>\n"
            f"🔑 <b>Sub ID:</b> <code>{esc(sub['id'])}</code>\n"
            f"📅 <b>သက်တမ်းကုန်:</b> <code>{esc(expiry)}</code>{renewal_note}",
            reply_markup=types.ReplyKeyboardRemove(),
        )

        try:
            delivery_text = s.get("key_or_link", "")
            customer_msg = MANUAL_ORDER_CREATED.format(
                order_id=esc(order_id_ref),
                product=esc(s["product_type"]),
                plan_name=esc(s["plan_name"]),
                expiry=esc(expiry),
            )
            if delivery_text:
                customer_msg += f"\n\n📦 <b>သင်၏ အသုံးပြုရန် အချက်အလက် —</b>\n<code>{esc(delivery_text)}</code>"
            send_safe(bot, int(s["chat_id"]), customer_msg)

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
                    caption="🧾 <b>သင်၏ တရားဝင် ငွေလက်ခံဖြတ်ပိုင်း (Receipt)</b>\nKhant Digital Products • @KhantsManagerBot",
                    parse_mode="HTML",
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
        send_safe(
            bot,
            message.chat.id,
            f"✅ <code>{esc(sub_id)}</code> သက်တမ်းကုန်ရက်ကို <code>{esc(new_expiry)}</code> သို့ ပြောင်းလဲပြီးပါပြီ။\n"
            f"နောက်တစ်ကြိမ် သတိပေးချက် မှတ်တမ်းတင်ပြီးပါပြီ။",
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
        send_safe(
            bot,
            call.message.chat.id,
            "📋 <b>Manual အော်ဒါ — အဆင့် ၁/၅</b>\n\n"
            "ဝယ်သူ၏ <b>Telegram User ID</b> ကို ရိုက်ထည့်ပါ\n"
            "<i>(Bot ကို အနည်းဆုံး ၁ ကြိမ် /start နှိပ်ထားသူ ဖြစ်ရပါမည်)</i>",
            reply_markup=_cancel_markup(),
        )

    @bot.message_handler(commands=["manual_order"])
    def cmd_manual_order(message: types.Message):
        if not is_admin(message.from_user.id):
            return
        bot.clear_step_handler_by_chat_id(message.chat.id)
        sheets.set_user_state(message.chat.id, "admin_manual_order", {"step": "user_id", "data": {}})
        send_safe(
            bot,
            message.chat.id,
            "📋 <b>Manual အော်ဒါ — အဆင့် ၁/၅</b>\n\n"
            "ဝယ်သူ၏ <b>Telegram User ID</b> ကို ရိုက်ထည့်ပါ —",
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
        send_safe(
            bot,
            call.message.chat.id,
            f"📅 <code>{esc(sub_id)}</code> အတွက် သက်တမ်းကုန်မည့်နေ့ အသစ်ကို ထည့်သွင်းပါ\nပုံစံ — <code>YYYY-MM-DD</code>",
        )


def _cancel_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    markup.add("❌ ပယ်ဖျက်မည်")
    return markup


def _product_markup():
    markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    codes = [p.code for p in products.get_manageable_products()]
    if codes:
        markup.add(*codes)
    markup.add("❌ ပယ်ဖျက်မည်")
    return markup
