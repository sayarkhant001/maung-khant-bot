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
        bot.send_message(message.chat.id, "❌ Order not found.")
        return

    delivery_info = message.text or ""
    user_chat_id = int(order.get("chat_id") or order.get("user_id"))
    product_type = order.get("product_type", "")
    plan_name = order.get("plan_name", "")

    # Create subscription with actual plan duration
    plan_days = sheets.get_plan_days(product_type, plan_name, default=30)
    sub = sheets.create_subscription(
        user_id=int(order["user_id"]),
        chat_id=user_chat_id,
        product_type=product_type,
        plan_name=plan_name,
        days=plan_days,
        key_or_link=delivery_info[:500],
        order_id=order["order_id"],
        username=order.get("username", ""),
    )

    from lib.messages import ORDER_VERIFIED_MANUAL
    user_msg = ORDER_VERIFIED_MANUAL.format(
        order_id=order["order_id"],
        product=f"{escape_md(product_type)} — {escape_md(plan_name)}",
        delivery_info=delivery_info,
    )

    try:
        send_markdown_safe(bot, user_chat_id, user_msg)

        # Send thermal receipt image
        try:
            import io as _io
            from lib.receipt import generate_receipt
            start_str = sub.get("created_at", "")[:10]
            expiry_str = sub.get("expiry_date", "")[:10]
            receipt_png = generate_receipt(
                order_id=sub["id"],
                product=product_type,
                plan_name=plan_name,
                start_date=start_str,
                expiry_date=expiry_str,
                amount=str(order.get("amount", "")),
                username=order.get("username", ""),
            )
            bot.send_photo(
                user_chat_id,
                _io.BytesIO(receipt_png),
                caption="🧾 *Your Official Receipt*\nKhant Digital Products • @KhantsManagerBot",
                parse_mode="Markdown",
            )
        except Exception as _re:
            print(f"Receipt generation error: {_re}")

        bot.send_message(
            message.chat.id,
            f"✅ Delivery + receipt sent to user.\nSubscription: `{sub['id']}`",
            parse_mode="Markdown",
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"⚠️ Failed to notify user: {e}")


def decline_order_for_id(bot: telebot.TeleBot, message: types.Message, order_id: str):
    """Decline an order and notify the customer."""
    try:
        sheets.clear_user_state(message.chat.id)
    except Exception:
        pass

    reason = message.text or "Payment could not be verified."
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

    bot.send_message(message.chat.id, f"✅ Order `{order_id}` declined.", parse_mode="Markdown")


def execute_broadcast(bot: telebot.TeleBot, message: types.Message, row_idx=None):
    try:
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    except Exception:
        pass
    text = message.text or ""
    if not text or text == "❌ Cancel":
        bot.send_message(message.chat.id, "❌ Broadcast cancelled.")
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
        f"📢 Broadcast complete.\n✅ Sent: {success}\n❌ Failed: {fail}",
    )


def create_coupon_from_message(bot: telebot.TeleBot, message: types.Message, row_idx=None):
    try:
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    except Exception:
        pass
    if (message.text or "").strip() == "❌ Cancel":
        bot.send_message(message.chat.id, "❌ Cancelled.")
        return
    try:
        parts = (message.text or "").strip().split()
        if len(parts) < 5:
            raise ValueError("Not enough parts")
        code, product, plan, days, max_uses = parts[0], parts[1], parts[2], int(parts[3]), int(parts[4])
        sheets.create_coupon(code, product.upper(), plan, days, max_uses)
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ Coupon created!\nCode: `{sanitize_code(code.upper())}`\nProduct: {escape_md(product.upper())}\nPlan: {escape_md(plan)}\nDays: {days}\nMax Uses: {max_uses}",
        )
    except Exception as e:
        bot.send_message(
            message.chat.id,
            f"❌ Error: {e}\n\nFormat: `CODE PRODUCT PLAN_NAME DAYS MAX_USES`",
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
        bot.answer_callback_query(call.id, "Loading stats...")
        try:
            s = sheets.get_stats()
        except Exception as e:
            bot.answer_callback_query(call.id, f"Error: {e}", show_alert=True)
            return

        text = f"""📊 *Bot Statistics*
━━━━━━━━━━━━━━━━━━━
👥 Total Users:        {s['total_users']}
📦 Active Subs:        {s['active_subscriptions']}
━━━━━━━━━━━━━━━━━━━
🧾 Total Orders:       {s['total_orders']}
✅ Approved:           {s['approved_orders']}
⏳ Pending Review:     {s['pending_orders']}
━━━━━━━━━━━━━━━━━━━
💰 Total Revenue:      {s['total_revenue']:,} MMK
📅 Today's Orders:     {s['today_orders']}
📅 Today's Revenue:    {s['today_revenue']:,} MMK"""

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
            bot.answer_callback_query(call.id, f"Error: {e}", show_alert=True)
            return

        if not orders:
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
            bot.edit_message_text(
                "✅ No pending orders.",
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
            f"⏳ *Pending Orders* ({len(orders)})",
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
            bot.answer_callback_query(call.id, "Order not found.", show_alert=True)
            return
        bot.answer_callback_query(call.id)

        file_id = order.get("screenshot_file_id", "")

        # Backfill OCR extraction when viewing an order that wasn't analyzed yet
        ocr_data = None
        if any(order.get(k) for k in ("ss_tx_time", "ss_tx_no", "ss_amount", "ss_method", "ss_text")):
            ocr_data = order
        elif file_id:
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

        email = str(order.get("customer_email", "")).strip()
        email_line = f"\nEmail:     `{sanitize_code(email)}`" if email else ""
        drive_url = str(order.get("ss_drive_link", "")).strip()
        drive_line = f"\nDrive:     {drive_url}" if drive_url else ""

        verification = ocr.verify_payment_screenshot(order, ocr_data=ocr_data) if file_id else None
        banner = "🚨 *SUSPECTED FAKE PAYMENT — CHECK MANUALLY*\n" if (verification and verification["is_fake"]) else ""

        text = f"""{banner}🧾 *Order Details*
━━━━━━━━━━━━━━━━━━━
Order ID:  `{sanitize_code(order['order_id'])}`
User:      @{escape_md(order.get('username') or 'N/A')} (`{order['user_id']}`)
Product:   {escape_md(order['product_type'])}
Plan:      {escape_md(order['plan_name'])}
Amount:    {order['amount']} MMK
Method:    {escape_md(order.get('payment_method') or 'Not specified')}{email_line}{drive_line}
Status:    {escape_md(order['status'])}
Created:   {escape_md(order.get('created_at', ''))}"""

        verify_block = ocr.format_verification_alert(verification)
        if verify_block:
            text += verify_block

        remaining = max(0, 1020 - len(text))
        ocr_block = ocr.format_ocr_details(ocr_data, max_caption_remaining=remaining)
        if ocr_block:
            text += ocr_block

        markup = admin_order_keyboard(order["order_id"])
        markup.add(types.InlineKeyboardButton("⬅️ Back", callback_data="admin_pending"))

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
            bot.answer_callback_query(call.id, "Order not found.", show_alert=True)
            return
        cur_status = str(existing.get("status", "")).lower()
        if cur_status in ("completed", "declined"):
            bot.answer_callback_query(call.id, f"Order {existing['order_id']} is already {cur_status}.", show_alert=True)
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
            f"✅ Order `{order['order_id']}` approved. Customer notified.\n\n"
            f"📤 Send the delivery info to forward to the user:\n"
            f"_(VPN key, Zoom credentials, Canva invite link, etc.)_",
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
            f"❌ Declining order `{order_id}`.\nSend a reason (optional):",
            parse_mode="Markdown",
        )

    # ── Users ─────────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data in ("admin_users",) or
                                c.data.startswith("admin_users_page_"))
    def cb_users(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id, "Loading users...")
        page = 0
        if call.data.startswith("admin_users_page_"):
            page = int(call.data.replace("admin_users_page_", ""))

        users = sheets.get_all_users()
        from lib.bot_helpers import admin_users_keyboard
        bot.edit_message_text(
            f"👥 *Users* ({len(users)} total)",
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
            bot.answer_callback_query(call.id, "User not found.", show_alert=True)
            return

        subs = sheets.get_user_subscriptions(user_id)
        orders = sheets.get_user_orders(user_id)
        is_blocked = str(user.get("is_blocked", "")).upper() == "TRUE"

        text = f"""👤 *User Details*
━━━━━━━━━━━━━━━━━━━
Name:       {escape_md(user.get('first_name',''))} @{escape_md(user.get('username') or 'N/A')}
ID:         `{user_id}`
Joined:     {escape_md(str(user.get('joined_at',''))[:10])}
Blocked:    {'Yes ⛔' if is_blocked else 'No ✅'}
Active Subs: {len(subs)}
Orders:     {len(orders)}"""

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
        markup.add(types.InlineKeyboardButton("⬅️ Back", callback_data=f"admin_user_{user_id}"))
        if not orders:
            edit_markdown_safe(
                bot,
                call.message.chat.id,
                call.message.message_id,
                f"📋 *Orders for* `{user_id}`\n\nNo orders yet.",
                reply_markup=markup,
            )
            return
        lines = [f"📋 *Orders for* `{user_id}` ({len(orders)} total)", "━━━━━━━━━━━━━━━━━━━"]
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
        action = "Unblocked" if is_blocked else "Blocked"
        bot.answer_callback_query(call.id, f"{action} user {user_id}.")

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
            "📢 *Broadcast*\n\nSend the message to broadcast to all users (or send `❌ Cancel`):",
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
            f"🎟️ *Coupons* ({len(coupons)} total)",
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
            "🎟️ *New Coupon*\n\n"
            "Send coupon details in this format:\n"
            "`CODE PRODUCT PLAN_NAME DAYS MAX_USES`\n\n"
            "Example:\n`GIFT2024 VPN 30GB-30Day 30 5`",
            parse_mode="Markdown",
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("admin_coupon_toggle_"))
    def cb_coupon_toggle(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        code = call.data[len("admin_coupon_toggle_"):]
        new_state = sheets.toggle_coupon_active(code)
        if new_state is None:
            bot.answer_callback_query(call.id, "Coupon not found.", show_alert=True)
            return
        bot.answer_callback_query(call.id, f"{code} -> {'Active' if new_state else 'Inactive'}")
        coupons = sheets.get_all_coupons()
        from lib.bot_helpers import admin_coupons_keyboard
        edit_markdown_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            f"🎟️ *Coupons* ({len(coupons)} total)",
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
            bot.answer_callback_query(call.id, "Coupon not found.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        is_act = str(coupon.get("is_active", "")).upper() == "TRUE"
        text = (
            f"🎟️ *Coupon* `{sanitize_code(coupon['code'])}`\n"
            f"━━━━━━━━━━━━━━━━━━━\n"
            f"Product:  {escape_md(coupon.get('product_type',''))}\n"
            f"Plan:     {escape_md(coupon.get('plan_name',''))}\n"
            f"Days:     {coupon.get('days','')}\n"
            f"Uses:     {coupon.get('used_count',0)}/{coupon.get('max_uses',1)}\n"
            f"Status:   {'✅ Active' if is_act else '❌ Inactive'}"
        )
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton(
                "❌ Deactivate" if is_act else "✅ Activate",
                callback_data=f"admin_coupon_toggle_{coupon['code']}",
            ),
            types.InlineKeyboardButton("⬅️ Back", callback_data="admin_coupons"),
        )
        edit_markdown_safe(bot, call.message.chat.id, call.message.message_id, text, reply_markup=markup)

    # ── 42-Day Manual Renewals List ───────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_renewals")
    def cb_renewals(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id, "Loading renewals...")
        try:
            records = sheets._sheet_to_dicts(sheets.get_sheet("manual_renewals"))
        except Exception as e:
            bot.answer_callback_query(call.id, f"Error: {e}", show_alert=True)
            return

        active = [r for r in records if str(r.get("is_active", "")).upper() == "TRUE"]

        if not active:
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
            bot.edit_message_text(
                "✅ No active manual renewal subscriptions.",
                chat_id=call.message.chat.id,
                message_id=call.message.message_id,
                reply_markup=markup,
            )
            return

        from datetime import datetime
        now = datetime.utcnow()
        text = f"🔁 *Manual Renewal Subscriptions* ({len(active)} active)\n\n"
        markup = types.InlineKeyboardMarkup(row_width=1)

        for r in active:
            sub_id = r.get("sub_id", "")
            username = r.get("username", "N/A")
            product = r.get("product_type", "")
            plan = r.get("plan_name", "")
            expiry_str = str(r.get("expiry_date", ""))[:10]
            next_remind = str(r.get("next_remind_at", ""))[:10]

            # Days until expiry
            try:
                exp_dt = datetime.strptime(expiry_str, "%Y-%m-%d")
                days_left = (exp_dt - now).days
                days_label = f"{days_left}d left" if days_left >= 0 else "EXPIRED"
            except Exception:
                days_label = "?"

            # Days until next reminder
            try:
                nxt_dt = datetime.strptime(next_remind, "%Y-%m-%d")
                remind_in = (nxt_dt - now).days
                remind_label = f"remind in {remind_in}d" if remind_in >= 0 else "DUE NOW"
            except Exception:
                remind_label = "?"

            text += (
                f"👤 @{escape_md(username)} · {escape_md(product)} · {escape_md(plan)}\n"
                f"   Expiry: `{expiry_str}` ({days_label}) | {remind_label}\n"
                f"   Sub: `{sanitize_code(sub_id)}`\n\n"
            )
            markup.add(types.InlineKeyboardButton(
                f"✅ Mark Renewed: {sub_id}",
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
