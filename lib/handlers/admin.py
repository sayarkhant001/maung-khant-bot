"""
Admin panel: payment approval, user management, broadcast, reports, coupons, plans.
All handlers require ADMIN_ID check.
"""
import telebot
from telebot import types

from lib import sheets, config, ocr
from lib.messages import ADMIN_PANEL, ERROR_GENERIC
from lib.bot_helpers import (
    admin_main_keyboard, admin_order_keyboard,
    escape_md, sanitize_code, send_markdown_safe, send_media_safe, edit_markdown_safe,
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
        order_id=order["order_id"],
        product=f"{escape_md(product_type)} — {escape_md(plan_name)}",
        delivery_info=delivery_info,
    )
    if added_rem > 0:
        user_msg += f"\n\n🎁 _လက်ကျန် +{added_rem} ရက်ကို သက်တမ်းအသစ်တွင် ဆက်လက်ပေါင်းထည့်ပေးပြီးပါပြီ (ကုန်ဆုံးရက် - {str(sub.get('expiry_date', ''))[:10]})။_"

    try:
        send_markdown_safe(bot, user_chat_id, user_msg)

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
                caption="🧾 *သင်၏ တရားဝင် ငွေလက်ခံဖြတ်ပိုင်း (Receipt)*\nKhant Digital Products • @KhantsManagerBot",
                parse_mode="Markdown",
            )
        except Exception as _re:
            print(f"Receipt generation error: {_re}")

        rem_note = f"\n➕ လက်ကျန်ပေါင်းရက်: +{added_rem} ရက်" if added_rem > 0 else ""
        bot.send_message(
            message.chat.id,
            f"✅ ပစ္စည်းအချက်အလက်နှင့် Receipt ကို ဝယ်သူထံ ပေးပို့ပြီးပါပြီ။\n🆔 Order ID: `{order['order_id']}`\n🔑 Subscription: `{sub['id']}`{rem_note}",
            parse_mode="Markdown",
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
            send_markdown_safe(
                bot,
                user_chat_id,
                ORDER_DECLINED.format(
                    order_id=order["order_id"],
                    support=escape_md(config.SUPPORT_USERNAME),
                ),
            )
        except Exception:
            pass

    bot.send_message(message.chat.id, f"✅ အော်ဒါ `{order_id}` ကို ငြင်းပယ်ပြီးပါပြီ။", parse_mode="Markdown")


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
            send_markdown_safe(bot, chat_id, text)
            success += 1
        except Exception:
            fail += 1

    bot.send_message(
        message.chat.id,
        f"📢 ကြေညာစာ ပေးပို့ပြီးပါပြီ။\n✅ အောင်မြင်: {success}\n❌ မအောင်မြင်: {fail}",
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
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ Coupon ဖန်တီးပြီးပါပြီ!\nCode: `{sanitize_code(code.upper())}`\nပစ္စည်း: {escape_md(product.upper())}\nPlan: {escape_md(plan)}\nရက်: {days}\nအများဆုံးအကြိမ်: {max_uses}",
        )
    except Exception as e:
        bot.send_message(
            message.chat.id,
            f"❌ အမှား: {e}\n\nပုံစံ - `CODE PRODUCT PLAN_NAME DAYS MAX_USES`",
            parse_mode="Markdown",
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
        bot.send_message(
            message.chat.id,
            ADMIN_PANEL,
            parse_mode="Markdown",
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
        bot.edit_message_text(
            ADMIN_PANEL,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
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

        text = f"""📊 *Bot စာရင်းချုပ်*
━━━━━━━━━━━━━━━━━━━
👥 စုစုပေါင်းသုံးစွဲသူ:   {s['total_users']}
📦 လက်ရှိ Sub များ:     {s['active_subscriptions']}
━━━━━━━━━━━━━━━━━━━
🧾 စုစုပေါင်းအော်ဒါ:     {s['total_orders']}
✅ အတည်ပြုပြီး:        {s['approved_orders']}
⏳ စစ်ဆေးရန်ကျန်:      {s['pending_orders']}
━━━━━━━━━━━━━━━━━━━
💰 စုစုပေါင်းဝင်ငွေ:     {s['total_revenue']:,} MMK
📅 ယနေ့အော်ဒါ:         {s['today_orders']}
📅 ယနေ့ဝင်ငွေ:         {s['today_revenue']:,} MMK"""

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        bot.edit_message_text(
            text,
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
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
            bot.edit_message_text(
                "✅ စစ်ဆေးရန် ကျန်ရှိသော အော်ဒါ မရှိပါ။",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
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

        bot.edit_message_text(
            f"⏳ *စစ်ဆေးရန် ကျန်ရှိသော အော်ဒါများ* ({len(orders)} ခု)",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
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
            send_markdown_safe(bot, call.message.chat.id, text, reply_markup=markup)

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
            send_markdown_safe(
                bot,
                user_chat_id_now,
                ORDER_APPROVED_NOTIFICATION.format(order_id=order["order_id"]),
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
        bot.send_message(
            call.message.chat.id,
            f"✅ အော်ဒါ `{order['order_id']}` ကို အတည်ပြုပြီး ဝယ်သူထံ အကြောင်းကြားပြီးပါပြီ။\n\n"
            f"📤 ဝယ်သူထံ ပေးပို့မည့် Account / Link / Key အချက်အလက်ကို ပေးပို့ပါ -\n"
            f"_(Zoom credentials, Canva invite link, VPN key စသည်)_",
            parse_mode="Markdown",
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

        bot.send_message(
            call.message.chat.id,
            f"❌ အော်ဒါ `{order_id}` ကို ငြင်းပယ်နေပါသည်။\nအကြောင်းပြချက် ရိုက်ထည့်ပေးပို့ပါ (သို့မဟုတ် မည်သည့်စာမဆို ပို့ပါ) -",
            parse_mode="Markdown",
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
        bot.edit_message_text(
            f"👥 *သုံးစွဲသူများ* (စုစုပေါင်း {len(users)} ဦး)",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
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

        text = f"""👤 *သုံးစွဲသူ အချက်အလက်*
━━━━━━━━━━━━━━━━━━━
အမည်:        {escape_md(user.get('first_name',''))} @{escape_md(user.get('username') or 'N/A')}
ID:          `{user_id}`
စတင်သုံးရက်:  {escape_md(str(user.get('joined_at',''))[:10])}
ပိတ်ထားမှု:     {'ပိတ်ထားသည် ⛔' if is_blocked else 'ဖွင့်ထားသည် ✅'}
လက်ရှိ Sub:    {len(subs)}
အော်ဒါ:        {len(orders)}"""

        from lib.bot_helpers import admin_user_detail_keyboard
        edit_markdown_safe(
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
            edit_markdown_safe(
                bot,
                call.message.chat.id,
                call.message.message_id,
                f"📋 *အော်ဒါများ* (`{user_id}`)\n\nအော်ဒါ မရှိသေးပါ။",
                reply_markup=markup,
            )
            return
        lines = [f"📋 *အော်ဒါများ* (`{user_id}` · စုစုပေါင်း {len(orders)})", "━━━━━━━━━━━━━━━━━━━"]
        for o in list(reversed(orders))[:15]:
            lines.append(
                f"• `{sanitize_code(o.get('order_id',''))}` · {escape_md(o.get('product_type',''))} "
                f"· {escape_md(o.get('plan_name',''))} · {o.get('amount',0)} MMK · *{escape_md(o.get('status',''))}*"
            )
        edit_markdown_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            "\n".join(lines),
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
        bot.send_message(
            call.message.chat.id,
            "📢 *ကြေညာစာပေးပို့ရန်*\n\nသုံးစွဲသူအားလုံးထံ ပေးပို့လိုသော စာသားကို ရိုက်ထည့်ပို့ပါ (သို့မဟုတ် `❌ ပယ်ဖျက်မည်` ပို့ပါ) -",
            parse_mode="Markdown",
        )

    # ── Coupons ───────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_coupons")
    def cb_coupons(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        coupons = sheets.get_all_coupons()
        from lib.bot_helpers import admin_coupons_keyboard
        bot.edit_message_text(
            f"🎟️ *Coupon များ* (စုစုပေါင်း {len(coupons)})",
            chat_id=call.message.chat.id,
            message_id=call.message.message_id,
            parse_mode="Markdown",
            reply_markup=admin_coupons_keyboard(coupons),
        )

    @bot.callback_query_handler(func=lambda c: c.data == "admin_coupon_new")
    def cb_new_coupon(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_coupon_new", {})
        bot.send_message(
            call.message.chat.id,
            "🎟️ *Coupon အသစ် ဖန်တီးရန်*\n\n"
            "အောက်ပါပုံစံအတိုင်း အချက်အလက် ပေးပို့ပါ -\n"
            "`CODE PRODUCT PLAN_NAME DAYS MAX_USES`\n\n"
            "ဥပမာ -\n`GIFT2026 ZOOM Zoom-Pro 30 5`",
            parse_mode="Markdown",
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
        edit_markdown_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"🎟️ *Coupon များ* (စုစုပေါင်း {len(coupons)})",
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
            f"🎟️ *Coupon* `{sanitize_code(coupon['code'])}`\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"ပစ္စည်း:   {escape_md(coupon.get('product_type',''))}\n"
            f"Plan:     {escape_md(coupon.get('plan_name',''))}\n"
            f"ရက်:     {coupon.get('days','')} ရက်\n"
            f"သုံးပြီး:   {coupon.get('used_count',0)}/{coupon.get('max_uses',1)} ကြိမ်\n"
            f"အခြေအနေ: {'✅ ဖွင့်ထားသည်' if is_act else '❌ ပိတ်ထားသည်'}"
        )
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton(
                "❌ ပိတ်မည်" if is_act else "✅ ဖွင့်မည်",
                callback_data=f"admin_coupon_toggle_{coupon['code']}",
            ),
            types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_coupons"),
        )
        edit_markdown_safe(bot, call.message.chat.id, call.message.message_id, text, reply_markup=markup)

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
            bot.edit_message_text(
                "✅ လက်ရှိ 42 ရက် သက်တမ်းတိုးရန် စာရင်း မရှိပါ။",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=markup,
            )
            return

        today_mmt = sheets.now_mmt().date()
        text = f"🔁 *Manual သက်တမ်းတိုး စာရင်း* ({len(active)} ခု)\n\n"
        markup = types.InlineKeyboardMarkup(row_width=1)

        for r in active:
            sub_id = r.get("sub_id", "")
            username = r.get("username", "N/A")
            product = r.get("product_type", "")
            plan = r.get("plan_name", "")
            exp_d = sheets.parse_sheet_date(r.get("expiry_date", ""))
            expiry_str = exp_d.strftime("%Y-%m-%d") if exp_d else str(r.get("expiry_date", ""))[:10]
            nxt_d = sheets.parse_sheet_date(r.get("next_remind_at", ""))

            # Days until expiry (MMT calendar date)
            if exp_d is not None:
                days_left = (exp_d - today_mmt).days
                days_label = f"ကျန် {days_left} ရက်" if days_left >= 0 else "ကုန်ဆုံးပြီး"
            else:
                days_label = "?"

            # Days until next reminder (MMT calendar date)
            if nxt_d is not None:
                remind_in = (nxt_d - today_mmt).days
                remind_label = f"နောက် {remind_in} ရက်မှ သတိပေး" if remind_in >= 0 else "ယခု သတိပေးချိန်"
            else:
                remind_label = "?"

            text += (
                f"👤 @{escape_md(username)} · {escape_md(product)} · {escape_md(plan)}\n"
                f"   သက်တမ်းကုန်: `{expiry_str}` ({days_label}) | {remind_label}\n"
                f"   Sub: `{sanitize_code(sub_id)}`\n\n"
            )
            markup.add(types.InlineKeyboardButton(
                f"✅ သက်တမ်းတိုးပြီး: {sub_id}",
                callback_data=f"admin_renewed_{sub_id}"
            ))

        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        # May exceed edit limit; send new message
        send_markdown_safe(
            bot,
            call.message.chat.id,
            text,
            reply_markup=markup,
        )
