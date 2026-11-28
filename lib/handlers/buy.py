"""
Buy flow driven dynamically by the centralized product catalog (`lib.products`).
Category -> Plan -> [Email if required] -> Checkout -> Payment method -> Screenshot -> Admin notified.
Uses persisted state in Google Sheets so multi-step flows survive Vercel serverless cold starts.
"""
import re
import traceback
import telebot
from telebot import types

from lib import sheets, config, ocr, drive, products
from lib.messages import (
    BUY_MENU, get_category_text,
    PAYMENT_INSTRUCTIONS, ORDER_PENDING_MANUAL,
    EMAIL_REQUEST, EMAIL_INVALID,
)
from lib.bot_helpers import (
    buy_menu_keyboard, plans_keyboard,
    payment_methods_keyboard, back_to_buy, format_payment_methods,
    admin_order_keyboard, esc,
    send_safe, send_media_safe, edit_safe, guard_maintenance,
)

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def _parse_plan_callback(data: str):
    """Parse 'plan_<product_slug>_<plan_id>' only for registered product slugs."""
    if not data or not data.startswith("plan_"):
        return None
    rest = data[len("plan_"):]
    if "_" not in rest:
        return None
    slug, plan_id = rest.split("_", 1)
    spec = products.get_product(slug)
    if not spec or not plan_id:
        return None
    return spec, plan_id


def _parse_price(val) -> int:
    s = str(val or "0").replace(",", "").strip()
    return int(float(s or 0))


def _is_valid_email(text: str) -> bool:
    return bool(_EMAIL_RE.match(text.strip()))


def _is_image_document(document) -> bool:
    if not document:
        return False
    mime = (getattr(document, "mime_type", "") or "").lower()
    fname = (getattr(document, "file_name", "") or "").lower()
    return mime.startswith("image/") or fname.endswith(_IMAGE_EXTS)


def _clear_chat_state(bot: telebot.TeleBot, chat_id: int):
    bot.clear_step_handler_by_chat_id(chat_id)
    try:
        sheets.clear_user_state(chat_id)
    except Exception:
        pass


def register(bot: telebot.TeleBot):

    # ── Browse menu ───────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "menu_buy")
    def cb_buy(call: types.CallbackQuery):
        if guard_maintenance(bot, call.message.chat.id, call.from_user.id, call.id, call.message.message_id):
            return
        bot.answer_callback_query(call.id)
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            BUY_MENU,
            reply_markup=buy_menu_keyboard(),
        )
        _clear_chat_state(bot, call.message.chat.id)

    # ── Dynamic Product Categories & Plans ────────────────────────────────────

    @bot.callback_query_handler(
        func=lambda c: bool(c.data and c.data.startswith("cat_") and products.get_product(c.data[4:]))
    )
    def cb_product_category(call: types.CallbackQuery):
        if guard_maintenance(bot, call.message.chat.id, call.from_user.id, call.id, call.message.message_id):
            return
        slug = call.data[len("cat_"):]
        spec = products.get_product(slug)
        if not spec or not products.is_product_enabled(spec.code):
            bot.answer_callback_query(call.id, "ဤဝန်ဆောင်မှုကို ယာယီပိတ်ထားပါသည်။", show_alert=True)
            return

        plans = sheets.get_active_plans(spec.code)
        if not plans:
            bot.answer_callback_query(call.id, f"လက်ရှိ {spec.name} Plan မရှိသေးပါ။", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        renew_eligible = sheets.is_renewal_eligible(call.from_user.id, spec.code)
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            get_category_text(spec.code),
            reply_markup=plans_keyboard(spec.code, plans, renew_eligible=renew_eligible),
        )

    @bot.callback_query_handler(func=lambda c: _parse_plan_callback(getattr(c, "data", "")) is not None)
    def cb_select_plan(call: types.CallbackQuery):
        if guard_maintenance(bot, call.message.chat.id, call.from_user.id, call.id, call.message.message_id):
            return
        parsed = _parse_plan_callback(call.data)
        if not parsed:
            return
        spec, plan_id = parsed
        _handle_plan_selection(bot, call, spec.sheet_name, spec.code, plan_id)

    # ── Payment method selection ──────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pay_method_"))
    def cb_pay_method(call: types.CallbackQuery):
        if guard_maintenance(bot, call.message.chat.id, call.from_user.id, call.id, call.message.message_id):
            return
        # Format: pay_method_{order_id}_{method_name}
        raw = call.data[len("pay_method_"):]
        if "_" not in raw:
            bot.answer_callback_query(call.id, "ရွေးချယ်မှု မှားယွင်းနေပါသည်။", show_alert=True)
            return
        order_id, method_name = raw.split("_", 1)

        order = sheets.get_order(order_id)
        if not order:
            bot.answer_callback_query(call.id, "အော်ဒါ မတွေ့ပါ။ အစမှ ပြန်စပေးပါ။", show_alert=True)
            return
        if str(order.get("status", "")).lower() not in ("pending", ""):
            bot.answer_callback_query(call.id, "ဤအော်ဒါကို ပေးပို့ပြီးသား သို့မဟုတ် ပိတ်ပြီးသား ဖြစ်ပါသည်။", show_alert=True)
            return

        sheets.update_order(order["order_id"], payment_method=method_name)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "awaiting_screenshot",
            {"order_id": order["order_id"], "payment_method": method_name},
        )
        bot.answer_callback_query(call.id)

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("❌ ပယ်ဖျက်မည်", callback_data="menu_home"))

        prompt_text = (
            f"✅ ငွေလွှဲနည်းလမ်း ရွေးပြီးပါပြီ — <b>{esc(method_name)}</b>\n\n"
            f"📸 ယခု ငွေလွှဲပြေစာ <b>Screenshot</b> ကို ဓာတ်ပုံဖြင့် ပေးပို့ပေးပါ။\n\n"
            f"🆔 Order ID: <code>{esc(order['order_id'])}</code>"
        )
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            prompt_text,
            reply_markup=markup,
        )

    # ── Persisted Media & Text Handlers (Serverless-Safe) ─────────────────────

    @bot.message_handler(content_types=["photo", "document"])
    def on_media_message(message: types.Message):
        if guard_maintenance(bot, message.chat.id, message.from_user.id):
            return
        is_doc = False
        if message.photo:
            file_id = message.photo[-1].file_id
        elif _is_image_document(message.document):
            is_doc = True
            file_id = message.document.file_id
        else:
            st = sheets.get_user_state(message.chat.id)
            if st and st["state"] == "awaiting_screenshot":
                send_safe(
                    bot,
                    message.chat.id,
                    "❌ ငွေလွှဲပြေစာကို <b>ဓာတ်ပုံ (Photo/Image)</b> ဖြင့် ပေးပို့ပေးပါ။",
                )
            return

        st = sheets.get_user_state(message.chat.id)
        if st and st["state"] in ("admin_deliver", "admin_decline"):
            if message.from_user.id == config.ADMIN_ID:
                send_safe(bot, message.chat.id, "❌ ဤလုပ်ဆောင်ချက်အတွက် စာသား (Text) ဖြင့်သာ ပေးပို့ပါ။")
            return

        if st and st["state"] == "awaiting_email":
            send_safe(
                bot,
                message.chat.id,
                "❌ ကျေးဇူးပြု၍ <b>Email လိပ်စာ</b> ကို အရင် ရိုက်ထည့်ပေးပို့ပါ။",
            )
            return

        if st and st["state"] == "awaiting_coupon":
            send_safe(
                bot,
                message.chat.id,
                "❌ ကျေးဇူးပြု၍ <b>Coupon Code</b> ကို စာသားဖြင့် ရိုက်ထည့်ပေးပို့ပါ။",
            )
            return

        order_id = ""
        st_method = ""
        state_row_idx = None
        if st and st["state"] == "awaiting_screenshot":
            order_id = str(st["data"].get("order_id", "")).strip()
            st_method = str(st["data"].get("payment_method", "")).strip()
            state_row_idx = st.get("_row_idx")
        elif st is None or st["state"] in ("", "idle"):
            # Fallback if user_states wasn't populated (e.g. older order)
            pending = sheets.get_latest_pending_order(message.from_user.id)
            if pending:
                order_id = str(pending.get("order_id", "")).strip()
                st_method = str(pending.get("payment_method", "")).strip()

        if not order_id:
            send_safe(
                bot,
                message.chat.id,
                "❌ ငွေပေးချေရန် စောင့်ဆိုင်းနေသော အော်ဒါ မရှိပါ။\n"
                "ဝယ်ယူရန် <b>Plan ဝယ်ယူရန်</b> ကို နှိပ်ပါ သို့မဟုတ် အော်ဒါစာမှ ငွေလွှဲနည်းလမ်းကို ရွေးချယ်ပါ။",
                reply_markup=back_to_buy(),
            )
            return

        _receive_screenshot(
            bot, message, order_id, file_id, st_method,
            is_document=is_doc, state_row_idx=state_row_idx,
        )

    @bot.message_handler(content_types=["text"], func=lambda m: bool(m.text) and not m.text.startswith("/"))
    def on_text_message(message: types.Message):
        if guard_maintenance(bot, message.chat.id, message.from_user.id):
            return
        st = sheets.get_user_state(message.chat.id)
        if not st or st["state"] in ("", "idle"):
            return

        state = st["state"]
        srow = st.get("_row_idx")
        if state == "awaiting_email":
            _collect_email(bot, message, st["data"])
        elif state == "awaiting_screenshot":
            markup = types.InlineKeyboardMarkup()
            markup.add(types.InlineKeyboardButton("❌ ပယ်ဖျက်မည်", callback_data="menu_home"))
            send_safe(
                bot,
                message.chat.id,
                "❌ ကျေးဇူးပြု၍ ငွေလွှဲပြေစာ <b>ဓာတ်ပုံ (Screenshot)</b> ကို ပေးပို့ပေးပါ။",
                reply_markup=markup,
            )
        elif state == "awaiting_coupon":
            from lib.handlers.gift import process_coupon_message
            process_coupon_message(bot, message)
        elif message.from_user.id == config.ADMIN_ID:
            if state == "admin_deliver":
                from lib.handlers.admin import deliver_product_for_order
                deliver_product_for_order(bot, message, st["data"].get("order_id", ""))
            elif state == "admin_decline":
                from lib.handlers.admin import decline_order_for_id
                decline_order_for_id(bot, message, st["data"].get("order_id", ""))
            elif state == "admin_broadcast":
                from lib.handlers.admin import execute_broadcast
                execute_broadcast(bot, message, row_idx=srow)
            elif state == "admin_coupon_new":
                from lib.handlers.admin import create_coupon_from_message
                create_coupon_from_message(bot, message, row_idx=srow)
            elif state == "admin_manual_order":
                from lib.handlers.admin_manual_order import handle_manual_order_step
                handle_manual_order_step(bot, message, st["data"], row_idx=srow)
            elif state == "admin_renewal_expiry":
                from lib.handlers.admin_manual_order import handle_renewal_expiry_input
                handle_renewal_expiry_input(bot, message, st["data"], row_idx=srow)
            elif state == "admin_plan_add":
                from lib.handlers.admin_plans import handle_plan_add_step
                handle_plan_add_step(bot, message, st["data"], row_idx=srow)
            elif state == "admin_plan_edit":
                from lib.handlers.admin_plans import handle_plan_edit_save
                handle_plan_edit_save(bot, message, st["data"], row_idx=srow)
            elif state == "admin_pm_add":
                from lib.handlers.admin_payments import handle_pm_add_step
                handle_pm_add_step(bot, message, st["data"], row_idx=srow)
            elif state == "admin_pm_edit":
                from lib.handlers.admin_payments import handle_pm_edit_save
                handle_pm_edit_save(bot, message, st["data"], row_idx=srow)


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _handle_plan_selection(bot, call, sheet_name, product_type, plan_id):
    """
    Route plan selection: if plan or product requires email -> ask for email first,
    otherwise go straight to checkout.
    """
    plan = sheets.get_plan(sheet_name, plan_id)
    if not plan:
        bot.answer_callback_query(call.id, "Plan မတွေ့ပါ။", show_alert=True)
        return
    bot.answer_callback_query(call.id)

    plan_req = str(plan.get("requires_email", "")).strip().upper()
    needs_email = (plan_req == "TRUE") if plan_req else products.requires_email(product_type)

    if needs_email:
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "awaiting_email",
            {
                "sheet_name": sheet_name,
                "product_type": product_type,
                "plan_id": plan_id,
                "attempt": 1,
            },
        )
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("❌ ပယ်ဖျက်မည်", callback_data="menu_buy"))
        send_safe(
            bot,
            call.message.chat.id,
            EMAIL_REQUEST.format(plan_name=esc(plan["name"])),
            reply_markup=markup,
        )
    else:
        _show_checkout(bot, call.message.chat.id, sheet_name, product_type, plan_id,
                       user=call.from_user, customer_email="")


def _collect_email(bot, message, state_data: dict):
    """Validate the email the customer typed, then proceed to checkout."""
    text = (message.text or "").strip()
    attempt = int(state_data.get("attempt", 1) or 1)

    if not _is_valid_email(text):
        if attempt >= 3:
            _clear_chat_state(bot, message.chat.id)
            send_safe(
                bot,
                message.chat.id,
                "❌ မှားယွင်းမှု များပြားနေပါသည်။ /start နှိပ်၍ အစမှ ပြန်စပေးပါ။",
            )
            return
        updated = dict(state_data)
        updated["attempt"] = attempt + 1
        sheets.set_user_state(message.chat.id, "awaiting_email", updated)
        send_safe(bot, message.chat.id, EMAIL_INVALID)
        return

    _show_checkout(
        bot,
        message.chat.id,
        state_data["sheet_name"],
        state_data["product_type"],
        state_data["plan_id"],
        user=message.from_user,
        customer_email=text,
    )


def _show_checkout(bot, chat_id, sheet_name, product_type, plan_id, user, customer_email=""):
    """Create order and display payment instructions."""
    plan = sheets.get_plan(sheet_name, plan_id)
    if not plan:
        _clear_chat_state(bot, chat_id)
        send_safe(bot, chat_id, "❌ Plan မတွေ့ပါ။ ထပ်မံကြိုးစားပေးပါ။")
        return

    sheets.upsert_user(
        user_id=user.id,
        username=user.username or "",
        first_name=user.first_name or "",
        chat_id=chat_id,
    )

    # Determine price: renewal eligible users get renew_price if set
    renew_eligible = sheets.is_renewal_eligible(user.id, product_type)
    rp = str(plan.get("renew_price", "")).strip()
    if renew_eligible and rp and rp not in ("", "0", "0.0"):
        chosen_price = _parse_price(rp)
        price_label = f"{rp} MMK (သက်တမ်းတိုးဈေး)"
    else:
        chosen_price = _parse_price(plan.get("price", 0))
        price_label = f"{plan.get('price', 0)} MMK"

    order = sheets.create_order(
        user_id=user.id,
        chat_id=chat_id,
        username=user.username or "",
        product_type=product_type,
        plan_name=plan["name"],
        amount=chosen_price,
        customer_email=customer_email,
    )

    methods = sheets.get_active_payment_methods()
    methods_text = format_payment_methods(methods) if methods else "<i>ငွေပေးချေမှု နည်းလမ်းများ မထည့်သွင်းရသေးပါ</i>"

    # Build optional email line for payment summary
    email_line = f"📧 <b>Email:</b> <code>{esc(customer_email)}</code>\n" if customer_email else ""

    text = PAYMENT_INSTRUCTIONS.format(
        plan_name=esc(plan["name"]),
        amount=esc(price_label),
        email_line=email_line,
        payment_methods=methods_text,
    )
    text += f"\n\n🆔 <b>Order ID:</b> <code>{esc(order['order_id'])}</code>"

    bot.clear_step_handler_by_chat_id(chat_id)
    sheets.set_user_state(
        chat_id,
        "awaiting_screenshot",
        {"order_id": order["order_id"], "payment_method": ""},
    )

    send_safe(
        bot,
        chat_id,
        text,
        reply_markup=payment_methods_keyboard(methods, order["order_id"]) if methods else back_to_buy(),
    )


def _download_telegram_file(bot, file_id: str) -> tuple[bytes, str]:
    """Download Telegram photo/document once so OCR and Drive share the same bytes."""
    try:
        file_info = bot.get_file(file_id)
        data = bot.download_file(file_info.file_path)
        return data, (file_info.file_path or "")
    except Exception as e:
        print(f"Telegram file download error for {file_id}: {e}")
        return b"", ""


def _receive_screenshot(
    bot,
    message,
    order_id: str,
    file_id: str,
    st_method: str = "",
    is_document: bool = False,
    state_row_idx: int | None = None,
):
    order = sheets.get_order(order_id)
    if not order:
        _clear_chat_state(bot, message.chat.id)
        bot.send_message(message.chat.id, "❌ အော်ဒါ မတွေ့ပါ။ အစမှ ပြန်စပေးပါ။", reply_markup=back_to_buy())
        return

    order_status = str(order.get("status", "")).lower()
    if order_status not in ("pending", ""):
        _clear_chat_state(bot, message.chat.id)
        send_safe(
            bot,
            message.chat.id,
            f"ℹ️ အော်ဒါ <code>{esc(order['order_id'])}</code> သည် <b>{esc(order_status)}</b> အခြေအနေ ဖြစ်နေပြီးသား ဖြစ်ပါသည်။",
            reply_markup=back_to_buy(),
        )
        return

    image_bytes, file_path = _download_telegram_file(bot, file_id)

    # Analyze screenshot text/fields without blocking or failing the submission
    ocr_data = None
    if image_bytes:
        try:
            ocr_data = ocr.analyze_screenshot_bytes(image_bytes, file_path=file_path)
            if ocr_data.get("ok") and not ocr_data.get("payment_method") and ocr_data.get("raw_text"):
                try:
                    known_methods = sheets.get_active_payment_methods()
                    detected_pm = ocr._detect_payment_method(ocr_data["raw_text"], known_methods=known_methods)
                    if detected_pm:
                        ocr_data["payment_method"] = detected_pm
                except Exception:
                    pass
        except Exception as e:
            print(f"OCR error for order {order['order_id']}: {e}")

    payment_method = str(order.get("payment_method", "")).strip() or st_method
    if not payment_method and ocr_data and ocr_data.get("payment_method"):
        detected = str(ocr_data.get("payment_method")).strip()
        if detected and detected.lower() != "unknown":
            payment_method = detected

    # Upload screenshot evidence to Google Drive (if configured), never blocking admin alert
    drive_url = ""
    if image_bytes:
        try:
            username = getattr(message.from_user, "username", None) or order.get("username") or ""
            drv_res = drive.upload_payment_screenshot(
                image_bytes=image_bytes,
                order_id=order["order_id"],
                payment_method=payment_method or "payment",
                username=username,
                file_path=file_path,
            )
            if drv_res.get("ok"):
                drive_url = drv_res.get("file_url", "")
        except Exception as e:
            print(f"Drive upload error for order {order['order_id']}: {e}")

    sent_ts = getattr(message, "date", None) or int(sheets._corrected_utcnow().timestamp())
    ss_sent_at = ocr.format_mmt_time(sent_ts)

    sheets_warning = ""
    try:
        sheets.attach_screenshot(
            order["order_id"],
            file_id,
            payment_method,
            ocr_data=ocr_data,
            row_idx=order.get("_row_idx"),
            drive_url=drive_url,
            ss_sent_at=ss_sent_at,
        )
    except Exception as e:
        print(f"Sheets attach_screenshot error for order {order['order_id']}: {e}")
        sheets_warning = "⚠️ Google Sheet မှတ်တမ်းတင်ရာတွင် ခေတ္တအမှားရှိနေပါသည်။"

    # Notify admin first so an alert is never lost on transient Sheets error or timeout
    _notify_admin_order(
        bot=bot,
        order=order,
        file_id=file_id,
        payment_method=payment_method,
        from_user=message.from_user,
        ocr_data=ocr_data,
        drive_url=drive_url,
        sheets_warning=sheets_warning,
        is_document=is_document,
        sent_at=sent_ts,
    )

    send_safe(
        bot,
        message.chat.id,
        ORDER_PENDING_MANUAL.format(order_id=esc(order["order_id"])),
        reply_markup=types.InlineKeyboardMarkup().add(
            types.InlineKeyboardButton("🏠 ပင်မစာမျက်နှာ", callback_data="menu_home")
        ),
    )

    bot.clear_step_handler_by_chat_id(message.chat.id)
    try:
        sheets.clear_user_state(message.chat.id, row_idx=state_row_idx)
    except Exception:
        pass


def _notify_admin_order(
    bot,
    order: dict,
    file_id: str,
    payment_method: str,
    from_user,
    ocr_data=None,
    drive_url: str = "",
    sheets_warning: str = "",
    is_document: bool = False,
    sent_at=None,
):
    """Notify admin with a concise Myanmar payment alert card, screenshot, Drive link, and buttons."""
    try:
        username = getattr(from_user, "username", None) or order.get("username") or "N/A"
        user_id = getattr(from_user, "id", None) or order.get("user_id", "")

        verification = ocr.verify_payment_screenshot(order, ocr_data=ocr_data, sent_at=sent_at)
        caption = ocr.format_admin_payment_card(
            order=order,
            verification=verification,
            ocr_data=ocr_data,
            payment_method=payment_method,
            username=username,
            user_id=user_id,
            drive_url=drive_url,
            sheets_warning=sheets_warning,
        )

        send_media_safe(
            bot,
            config.ADMIN_ID,
            file_id,
            caption,
            is_document=is_document,
            reply_markup=admin_order_keyboard(
                order["order_id"],
                email=str(order.get("customer_email", "")).strip(),
                tx_no=ocr.extract_tx_no(order, ocr_data=ocr_data),
            ),
        )
    except Exception as e:
        print(f"Admin notification error for order {order.get('order_id')}: {e}")
        traceback.print_exc()
