"""
Admin panel: payment approval, user management, broadcast, reports, coupons, plans.
All handlers require ADMIN_ID check.
"""
import telebot
from telebot import types

from lib import sheets, config, ocr, products
from lib.messages import ADMIN_PANEL, ERROR_GENERIC
from lib.bot_helpers import (
    admin_main_keyboard, admin_order_keyboard,
    esc, send_safe, send_media_safe, edit_safe,
)


def is_admin(user_id: int) -> bool:
    return user_id == config.ADMIN_ID


def deliver_product_for_order(bot: telebot.TeleBot, message: types.Message, order_id: str):
    """Create subscription and send delivery info + receipt for an approved order."""
    try:
        sheets.clear_user_state(message.chat.id)
    except Exception:
        pass

    order = sheets.get_order(order_id)
    if not order:
        bot.send_message(message.chat.id, "❌ အော်ဒါ မတွေ့ပါ။")
        return

    delivery_info = message.text or ""
    user_chat_id = int(order.get("chat_id") or order.get("user_id"))
    product_type = order.get("product_type", "")
    plan_name = order.get("plan_name", "")

    # Create subscription calculated from Admin confirmation time (+ remaining days if renewing)
    plan_days = sheets.get_plan_days(product_type, plan_name, default=30)
    sub = sheets.create_subscription(
        user_id=int(order["user_id"]),
        chat_id=user_chat_id,
        product_type=product_type,
        plan_name=plan_name,
        days=plan_days,
        key_or_link=delivery_info[:500],
        email=order.get("customer_email", ""),
        order_id=order["order_id"],
        username=order.get("username", ""),
        extend_existing=True,
    )

    added_rem = int(sub.get("_added_remaining_days", 0) or 0)
    from lib.messages import ORDER_VERIFIED_MANUAL
    user_msg = ORDER_VERIFIED_MANUAL.format(
        order_id=esc(order["order_id"]),
        product=f"{esc(product_type)} — {esc(plan_name)}",
        delivery_info=esc(delivery_info),
    )
    if added_rem > 0:
        user_msg += (
            f"\n\n🎁 <i>လက်ကျန် +{added_rem} ရက်ကို သက်တမ်းအသစ်တွင် "
            f"ဆက်လက်ပေါင်းထည့်ပေးပြီးပါပြီ (ကုန်ဆုံးရက် — {esc(str(sub.get('expiry_date', ''))[:10])})။</i>"
        )

    try:
        send_safe(bot, user_chat_id, user_msg)

        # Send thermal receipt image
        try:
            import io as _io
            from lib.receipt import generate_receipt
            start_str = sub.get("created_at", "")[:10]
            expiry_str = sub.get("expiry_date", "")[:10]
            receipt_png = generate_receipt(
                order_id=order["order_id"],
                product=product_type,
                plan_name=plan_name,
                start_date=start_str,
                expiry_date=expiry_str,
                amount=str(order.get("amount", "")),
                username=order.get("username", ""),
                issued_at=sheets.now_mmt(),
            )
            bot.send_photo(
                user_chat_id,
                _io.BytesIO(receipt_png),
                caption="🧾 <b>သင်၏ တရားဝင် ငွေလက်ခံဖြတ်ပိုင်း (Receipt)</b>\nKhant Digital Products • @KhantsManagerBot",
                parse_mode="HTML",
            )
        except Exception as _re:
            print(f"Receipt generation error: {_re}")

        rem_note = f"\n➕ <b>လက်ကျန်ပေါင်းရက်:</b> <code>+{added_rem} ရက်</code>" if added_rem > 0 else ""
        send_safe(
            bot,
            message.chat.id,
            f"✅ ပစ္စည်းအချက်အလက်နှင့် Receipt ကို ဝယ်သူထံ ပေးပို့ပြီးပါပြီ။\n"
            f"🆔 <b>Order ID:</b> <code>{esc(order['order_id'])}</code>\n"
            f"🔑 <b>Subscription:</b> <code>{esc(sub['id'])}</code>{rem_note}",
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ ဝယ်သူထံ ပေးပို့ရာတွင် အမှားရှိနေပါသည် - {e}")


def decline_order_for_id(bot: telebot.TeleBot, message: types.Message, order_id: str):
    """Decline an order and notify the customer."""
    try:
        sheets.clear_user_state(message.chat.id)
    except Exception:
        pass

    reason = message.text or "ငွေပေးချေမှုကို အတည်မပြုနိုင်ပါ။"
    order = sheets.get_order(order_id)
    sheets.decline_order(order_id, admin_note=reason)

    if order:
        user_chat_id = int(order.get("chat_id") or order.get("user_id"))
        from lib.messages import ORDER_DECLINED
        try:
            send_safe(
                bot,
                user_chat_id,
                ORDER_DECLINED.format(
                    order_id=esc(order["order_id"]),
                    support=esc(config.SUPPORT_USERNAME),
                ),
            )
        except Exception:
            pass

    send_safe(bot, message.chat.id, f"✅ အော်ဒါ <code>{esc(order_id)}</code> ကို ငြင်းပယ်ပြီးပါပြီ။")


def execute_broadcast(bot: telebot.TeleBot, message: types.Message, row_idx=None):
    try:
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    except Exception:
        pass
    text = message.text or ""
    if not text or text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        bot.send_message(message.chat.id, "❌ ကြေညာစာပေးပို့ခြင်းကို ပယ်ဖျက်လိုက်ပါသည်။")
        return

    users = sheets.get_all_users()
    success = 0
    fail = 0
    for u in users:
        if str(u.get("is_blocked", "")).upper() == "TRUE":
            continue
        try:
            chat_id = int(u.get("chat_id") or u.get("user_id"))
            send_safe(bot, chat_id, text)
            success += 1
        except Exception:
            fail += 1

    send_safe(
        bot,
        message.chat.id,
        f"📢 <b>ကြေညာစာ ပေးပို့ပြီးပါပြီ။</b>\n✅ အောင်မြင်: <code>{success}</code>\n❌ မအောင်မြင်: <code>{fail}</code>",
    )


def create_coupon_from_message(bot: telebot.TeleBot, message: types.Message, row_idx=None):
    try:
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    except Exception:
        pass
    if (message.text or "").strip() in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        bot.send_message(message.chat.id, "❌ ပယ်ဖျက်လိုက်ပါသည်။")
        return
    try:
        parts = (message.text or "").strip().split()
        if len(parts) < 5:
            raise ValueError("အချက်အလက် မပြည့်စုံပါ")
        code, product, plan, days, max_uses = parts[0], parts[1], parts[2], int(parts[3]), int(parts[4])
        sheets.create_coupon(code, product.upper(), plan, days, max_uses)
        send_safe(
            bot,
            message.chat.id,
            "✅ <b>Coupon ဖန်တီးပြီးပါပြီ!</b>\n"
            f"Code: <code>{esc(code.upper())}</code>\n"
            f"ပစ္စည်း: <b>{esc(product.upper())}</b>\n"
            f"Plan: {esc(plan)}\n"
            f"ရက်: <code>{days}</code>\n"
            f"အများဆုံးအကြိမ်: <code>{max_uses}</code>",
        )
    except Exception as e:
        send_safe(
            bot,
            message.chat.id,
            f"❌ အမှား: {esc(e)}\n\nပုံစံ — <code>CODE PRODUCT PLAN_NAME DAYS MAX_USES</code>",
        )


def register(bot: telebot.TeleBot):

    @bot.message_handler(commands=["admin"])
    def cmd_admin(message: types.Message):
        if not is_admin(message.from_user.id):
            return
        bot.clear_step_handler_by_chat_id(message.chat.id)
        try:
            sheets.clear_user_state(message.chat.id)
        except Exception:
            pass
        send_safe(
            bot,
            message.chat.id,
            ADMIN_PANEL,
            reply_markup=admin_main_keyboard(),
        )

    @bot.callback_query_handler(func=lambda c: c.data == "admin_panel")
    def cb_admin_panel(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            bot.answer_callback_query(call.id, "Unauthorized.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        try:
            sheets.clear_user_state(call.message.chat.id)
        except Exception:
            pass
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            ADMIN_PANEL,
            reply_markup=admin_main_keyboard(),
        )

    # ── Stats ─────────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_stats")
    def cb_stats(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id, "စာရင်းများ ခေါ်ယူနေပါသည်...")
        try:
            s = sheets.get_stats()
        except Exception as e:
            bot.answer_callback_query(call.id, f"အမှား: {e}", show_alert=True)
            return

        text = (
            "📊 <b>Bot စာရင်းချုပ်</b>\n"
            "<blockquote>"
            f"👥 <b>စုစုပေါင်းသုံးစွဲသူ:</b> <code>{s['total_users']}</code>\n"
            f"📦 <b>လက်ရှိ Sub များ:</b> <code>{s['active_subscriptions']}</code>\n"
            f"🧾 <b>စုစုပေါင်းအော်ဒါ:</b> <code>{s['total_orders']}</code>\n"
            f"✅ <b>အတည်ပြုပြီး:</b> <code>{s['approved_orders']}</code>\n"
            f"⏳ <b>စစ်ဆေးရန်ကျန်:</b> <code>{s['pending_orders']}</code>"
            "</blockquote>\n"
            "<blockquote>"
            f"💰 <b>စုစုပေါင်းဝင်ငွေ:</b> <code>{s['total_revenue']:,} MMK</code>\n"
            f"📅 <b>ယနေ့အော်ဒါ:</b> <code>{s['today_orders']}</code>\n"
            f"📅 <b>ယနေ့ဝင်ငွေ:</b> <code>{s['today_revenue']:,} MMK</code>"
            "</blockquote>"
        )

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            text,
            reply_markup=markup,
        )

    # ── Pending Orders ────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_pending")
    def cb_pending(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        try:
            orders = sheets.get_pending_orders()
        except Exception as e:
            bot.answer_callback_query(call.id, f"အမှား: {e}", show_alert=True)
            return

        if not orders:
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
            edit_safe(
                bot,
                call.message.chat.id,
                call.message.message_id,
                "✅ စစ်ဆေးရန် ကျန်ရှိသော အော်ဒါ မရှိပါ။",
                reply_markup=markup,
            )
            return

        # Show newest pending orders first
        markup = types.InlineKeyboardMarkup(row_width=1)
        for o in list(reversed(orders))[:20]:
            markup.add(types.InlineKeyboardButton(
                f"🧾 {o['order_id']} · @{o.get('username','?')} · {o['product_type']} · {o['amount']} MMK",
                callback_data=f"admin_order_{o['order_id']}"
            ))
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"⏳ <b>စစ်ဆေးရန် ကျန်ရှိသော အော်ဒါများ</b> ({len(orders)} ခု)",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_order_"))
    def cb_view_order(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        order_id = call.data[len("admin_order_"):]

        order = sheets.get_order(order_id)
        if not order:
            bot.answer_callback_query(call.id, "အော်ဒါ မတွေ့ပါ။", show_alert=True)
            return
        bot.answer_callback_query(call.id)

        file_id = order.get("screenshot_file_id", "")

        # Backfill OCR extraction when viewing an order that wasn't analyzed yet
        ocr_data = None
        has_saved_ocr = any(order.get(k) for k in ("ss_tx_time", "ss_tx_no", "ss_amount", "ss_method", "ss_text"))
        if not has_saved_ocr and file_id:
            try:
                res = ocr.analyze_payment_screenshot(bot, file_id)
                if res.get("ok"):
                    ocr_data = res
                    sheets.update_order(
                        order["order_id"],
                        ss_tx_time=res.get("transaction_time", ""),
                        ss_tx_no=res.get("transaction_no", ""),
                        ss_amount=res.get("amount", ""),
                        ss_method=res.get("payment_method", ""),
                        ss_text=res.get("raw_text", "")[:1000],
                    )
            except Exception as e:
                print(f"View-order OCR error: {e}")

        drive_url = str(order.get("ss_drive_link", "")).strip()
        verification = ocr.verify_payment_screenshot(order, ocr_data=ocr_data)
        text = ocr.format_admin_payment_card(
            order=order,
            verification=verification,
            ocr_data=ocr_data,
            payment_method=order.get("payment_method") or "",
            username=order.get("username") or "N/A",
            user_id=order.get("user_id", ""),
            drive_url=drive_url,
            status_line=str(order.get("status", "")),
        )

        markup = admin_order_keyboard(
            order["order_id"],
            email=str(order.get("customer_email", "")).strip(),
            tx_no=ocr.extract_tx_no(order, ocr_data=ocr_data),
        )
        markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_pending"))

        # Send screenshot if available
        if file_id:
            send_media_safe(bot, call.message.chat.id, file_id, text, reply_markup=markup)
        else:
            send_safe(bot, call.message.chat.id, text, reply_markup=markup)

    # ── Approve / Decline ─────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_approve_"))
    def cb_approve(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        order_id = call.data[len("admin_approve_"):]

        existing = sheets.get_order(order_id)
        if not existing:
            bot.answer_callback_query(call.id, "အော်ဒါ မတွေ့ပါ။", show_alert=True)
            return
        cur_status = str(existing.get("status", "")).lower()
        if cur_status in ("completed", "declined"):
            bot.answer_callback_query(call.id, f"အော်ဒါ {existing['order_id']} သည် {cur_status} ဖြစ်ပြီးသားပါ။", show_alert=True)
            return

        order = sheets.approve_order(order_id) or existing
        bot.answer_callback_query(call.id)

        # Immediately notify customer: order approved, credentials coming soon
        try:
            user_chat_id_now = int(order.get("chat_id") or order.get("user_id"))
            from lib.messages import ORDER_APPROVED_NOTIFICATION
            send_safe(
                bot,
                user_chat_id_now,
                ORDER_APPROVED_NOTIFICATION.format(order_id=esc(order["order_id"])),
            )
        except Exception:
            pass  # don't block admin flow

        # Persist delivery state in Sheets so it survives serverless cold starts
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "admin_deliver",
            {"order_id": order["order_id"]},
        )

        # Ask admin for delivery details (key/link/credentials)
        send_safe(
            bot,
            call.message.chat.id,
            f"✅ အော်ဒါ <code>{esc(order['order_id'])}</code> ကို အတည်ပြုပြီး ဝယ်သူထံ အကြောင်းကြားပြီးပါပြီ။\n\n"
            f"📤 ဝယ်သူထံ ပေးပို့မည့် Account / Link / Key အချက်အလက်ကို ပေးပို့ပါ —\n"
            f"<i>(Zoom credentials, Canva invite link, VPN key စသည်)</i>",
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_decline_"))
    def cb_decline(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        order_id = call.data[len("admin_decline_"):]
        bot.answer_callback_query(call.id)

        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "admin_decline",
            {"order_id": order_id},
        )

        send_safe(
            bot,
            call.message.chat.id,
            f"❌ အော်ဒါ <code>{esc(order_id)}</code> ကို ငြင်းပယ်နေပါသည်။\n"
            "အကြောင်းပြချက် ရိုက်ထည့်ပေးပို့ပါ (သို့မဟုတ် မည်သည့်စာမဆို ပို့ပါ) —",
        )

    # ── Users ─────────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data in ("admin_users",) or
                                c.data.startswith("admin_users_page_"))
    def cb_users(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id, "သုံးစွဲသူစာရင်း ခေါ်ယူနေပါသည်...")
        page = 0
        if call.data.startswith("admin_users_page_"):
            page = int(call.data.replace("admin_users_page_", ""))

        users = sheets.get_all_users()
        from lib.bot_helpers import admin_users_keyboard
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"👥 <b>သုံးစွဲသူများ</b> (စုစုပေါင်း {len(users)} ဦး)",
            reply_markup=admin_users_keyboard(users, page),
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_user_") and
                                not c.data.startswith("admin_user_orders_"))
    def cb_user_detail(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        user_id = int(call.data.replace("admin_user_", ""))
        bot.answer_callback_query(call.id)

        user = sheets.get_user(user_id)
        if not user:
            bot.answer_callback_query(call.id, "သုံးစွဲသူ မတွေ့ပါ။", show_alert=True)
            return

        subs = sheets.get_user_subscriptions(user_id)
        orders = sheets.get_user_orders(user_id)
        is_blocked = str(user.get("is_blocked", "")).upper() == "TRUE"

        text = (
            "👤 <b>သုံးစွဲသူ အချက်အလက်</b>\n"
            "<blockquote>"
            f"<b>အမည်:</b> {esc(user.get('first_name',''))} @{esc(user.get('username') or 'N/A')}\n"
            f"<b>ID:</b> <code>{user_id}</code>\n"
            f"<b>စတင်သုံးရက်:</b> {esc(str(user.get('joined_at',''))[:10])}\n"
            f"<b>ပိတ်ထားမှု:</b> {'ပိတ်ထားသည် ⛔' if is_blocked else 'ဖွင့်ထားသည် ✅'}\n"
            f"<b>လက်ရှိ Sub:</b> <code>{len(subs)}</code>\n"
            f"<b>အော်ဒါ:</b> <code>{len(orders)}</code>"
            "</blockquote>"
        )

        from lib.bot_helpers import admin_user_detail_keyboard
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            text,
            reply_markup=admin_user_detail_keyboard(user_id, is_blocked),
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_user_orders_"))
    def cb_user_orders(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        user_id = int(call.data.replace("admin_user_orders_", ""))
        bot.answer_callback_query(call.id)
        orders = sheets.get_user_orders(user_id)
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data=f"admin_user_{user_id}"))
        if not orders:
            edit_safe(
                bot,
                call.message.chat.id,
                call.message.message_id,
                f"📋 <b>အော်ဒါများ</b> (<code>{user_id}</code>)\n\nအော်ဒါ မရှိသေးပါ။",
                reply_markup=markup,
            )
            return
        items = []
        for o in list(reversed(orders))[:15]:
            items.append(
                f"• <code>{esc(o.get('order_id',''))}</code> · {esc(o.get('product_type',''))} "
                f"· {esc(o.get('plan_name',''))} · {esc(o.get('amount',0))} MMK · <b>{esc(o.get('status',''))}</b>"
            )
        text = (
            f"📋 <b>အော်ဒါများ</b> (<code>{user_id}</code> · စုစုပေါင်း {len(orders)})\n"
            "<blockquote>" + "\n".join(items) + "</blockquote>"
        )
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            text,
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_toggle_block_"))
    def cb_toggle_block(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        user_id = int(call.data.replace("admin_toggle_block_", ""))
        user = sheets.get_user(user_id)
        if not user:
            return
        is_blocked = str(user.get("is_blocked", "")).upper() == "TRUE"
        sheets.set_user_blocked(user_id, not is_blocked)
        action = "ပြန်ဖွင့်ပြီး" if is_blocked else "ပိတ်ထားပြီး"
        bot.answer_callback_query(call.id, f"သုံးစွဲသူ {user_id} ကို {action}။")

    # ── Broadcast ─────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_broadcast")
    def cb_broadcast(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_broadcast", {})
        send_safe(
            bot,
            call.message.chat.id,
            "📢 <b>ကြေညာစာပေးပို့ရန်</b>\n\n"
            "သုံးစွဲသူအားလုံးထံ ပေးပို့လိုသော စာသားကို ရိုက်ထည့်ပို့ပါ (သို့မဟုတ် <code>❌ ပယ်ဖျက်မည်</code> ပို့ပါ) —",
        )

    # ── Coupons ───────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_coupons")
    def cb_coupons(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        coupons = sheets.get_all_coupons()
        from lib.bot_helpers import admin_coupons_keyboard
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"🎟️ <b>Coupon များ</b> (စုစုပေါင်း {len(coupons)})",
            reply_markup=admin_coupons_keyboard(coupons),
        )

    @bot.callback_query_handler(func=lambda c: c.data == "admin_coupon_new")
    def cb_new_coupon(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_coupon_new", {})
        send_safe(
            bot,
            call.message.chat.id,
            "🎟️ <b>Coupon အသစ် ဖန်တီးရန်</b>\n\n"
            "အောက်ပါပုံစံအတိုင်း အချက်အလက် ပေးပို့ပါ —\n"
            "<code>CODE PRODUCT PLAN_NAME DAYS MAX_USES</code>\n\n"
            "ဥပမာ —\n<code>GIFT2026 ZOOM Zoom-Pro 30 5</code>",
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_coupon_toggle_"))
    def cb_coupon_toggle(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        code = call.data[len("admin_coupon_toggle_"):]
        new_state = sheets.toggle_coupon_active(code)
        if new_state is None:
            bot.answer_callback_query(call.id, "Coupon မတွေ့ပါ။", show_alert=True)
            return
        bot.answer_callback_query(call.id, f"{code} -> {'ဖွင့်ထားသည်' if new_state else 'ပိတ်ထားသည်'}")
        coupons = sheets.get_all_coupons()
        from lib.bot_helpers import admin_coupons_keyboard
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"🎟️ <b>Coupon များ</b> (စုစုပေါင်း {len(coupons)})",
            reply_markup=admin_coupons_keyboard(coupons),
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_coupon_") and
                                c.data != "admin_coupon_new" and
                                not c.data.startswith("admin_coupon_toggle_"))
    def cb_coupon_detail(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        code = call.data[len("admin_coupon_"):]
        coupon = sheets.get_coupon(code)
        if not coupon:
            bot.answer_callback_query(call.id, "Coupon မတွေ့ပါ။", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        is_act = str(coupon.get("is_active", "")).upper() == "TRUE"
        text = (
            f"🎟️ <b>Coupon</b> <code>{esc(coupon['code'])}</code>\n"
            "<blockquote>"
            f"<b>ပစ္စည်း:</b> {esc(coupon.get('product_type',''))}\n"
            f"<b>Plan:</b> {esc(coupon.get('plan_name',''))}\n"
            f"<b>ရက်:</b> <code>{esc(coupon.get('days',''))} ရက်</code>\n"
            f"<b>သုံးပြီး:</b> <code>{esc(coupon.get('used_count',0))}/{esc(coupon.get('max_uses',1))} ကြိမ်</code>\n"
            f"<b>အခြေအနေ:</b> {'✅ ဖွင့်ထားသည်' if is_act else '❌ ပိတ်ထားသည်'}"
            "</blockquote>"
        )
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton(
                "❌ ပိတ်မည်" if is_act else "✅ ဖွင့်မည်",
                callback_data=f"admin_coupon_toggle_{coupon['code']}",
            ),
            types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_coupons"),
        )
        edit_safe(bot, call.message.chat.id, call.message.message_id, text, reply_markup=markup)

    # ── 42-Day Manual Renewals List ───────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_renewals")
    def cb_renewals(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id, "စာရင်း ခေါ်ယူနေပါသည်...")
        try:
            records = sheets._sheet_to_dicts(sheets.get_sheet("manual_renewals"))
        except Exception as e:
            bot.answer_callback_query(call.id, f"အမှား: {e}", show_alert=True)
            return

        active = [r for r in records if str(r.get("is_active", "")).upper() == "TRUE"]

        if not active:
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
            edit_safe(
                bot,
                call.message.chat.id,
                call.message.message_id,
                "✅ လက်ရှိ 42 ရက် သက်တမ်းတိုးရန် စာရင်း မရှိပါ။",
                reply_markup=markup,
            )
            return

        today_mmt = sheets.now_mmt().date()
        text = f"🔁 <b>Manual သက်တမ်းတိုး စာရင်း</b> ({len(active)} ခု)\n\n"
        markup = types.InlineKeyboardMarkup(row_width=1)

        for r in active:
            sub_id = r.get("sub_id", "")
            username = r.get("username", "N/A")
            product = r.get("product_type", "")
            plan = r.get("plan_name", "")
            exp_d = sheets.parse_sheet_date(r.get("expiry_date", ""))
            expiry_str = exp_d.strftime("%Y-%m-%d") if exp_d else str(r.get("expiry_date", ""))[:10]
            nxt_d = sheets.parse_sheet_date(r.get("next_remind_at", ""))

            if exp_d is not None:
                days_left = (exp_d - today_mmt).days
                days_label = f"ကျန် {days_left} ရက်" if days_left >= 0 else "ကုန်ဆုံးပြီး"
            else:
                days_label = "?"

            if nxt_d is not None:
                remind_in = (nxt_d - today_mmt).days
                remind_label = f"နောက် {remind_in} ရက်မှ သတိပေး" if remind_in >= 0 else "ယခု သတိပေးချိန်"
            else:
                remind_label = "?"

            text += (
                "<blockquote>"
                f"👤 @{esc(username)} · <b>{esc(product)}</b> · {esc(plan)}\n"
                f"📅 သက်တမ်းကုန်: <code>{esc(expiry_str)}</code> ({days_label}) | {remind_label}\n"
                f"🆔 Sub: <code>{esc(sub_id)}</code>"
                "</blockquote>\n"
            )
            markup.add(types.InlineKeyboardButton(
                f"✅ သက်တမ်းတိုးပြီး: {sub_id}",
                callback_data=f"admin_renewed_{sub_id}"
            ))

        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        send_safe(
            bot,
            call.message.chat.id,
            text,
            reply_markup=markup,
        )
