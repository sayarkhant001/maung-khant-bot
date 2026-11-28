"""
Keyboard builders and helper utilities for the bot.
"""
import traceback
from telebot import types
from typing import Any, List, Dict


# ─── Markdown / Safe Messaging Helpers ────────────────────────────────────────

def escape_md(text: Any) -> str:
    """Escape Telegram legacy Markdown v1 special characters in dynamic text."""
    s = str(text) if text is not None else ""
    for ch in ("_", "*", "`", "["):
        s = s.replace(ch, f"\\{ch}")
    return s


def sanitize_code(text: Any) -> str:
    """Sanitize text placed inside backtick code spans (where backslashes render literally)."""
    s = str(text) if text is not None else ""
    return s.replace("`", "'")


def send_markdown_safe(bot, chat_id: int, text: str, **kwargs):
    """Send a Markdown message, falling back to plain text if entity parsing fails."""
    try:
        return bot.send_message(chat_id, text, parse_mode="Markdown", **kwargs)
    except Exception as e:
        print(f"Markdown send_message failed ({e}), retrying as plain text")
        return bot.send_message(chat_id, text, **kwargs)


def edit_markdown_safe(bot, chat_id: int, message_id: int, text: str, reply_markup=None):
    """Edit a Markdown message safely, ignoring 'not modified' and falling back to plain text/send."""
    try:
        return bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=message_id,
            parse_mode="Markdown",
            reply_markup=reply_markup,
        )
    except Exception as e:
        msg = str(e).lower()
        if "message is not modified" in msg:
            return None
        try:
            return bot.edit_message_text(
                text,
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=reply_markup,
            )
        except Exception as e2:
            if "message is not modified" in str(e2).lower():
                return None
            return bot.send_message(chat_id, text, reply_markup=reply_markup)


def send_media_safe(
    bot,
    chat_id: int,
    file_id: str,
    caption: str,
    is_document: bool = False,
    reply_markup=None,
):
    """
    Send a photo or document with caption and automatic fallbacks:
    1. Primary media method with Markdown
    2. Primary media method as plain text
    3. Alternate media method (photo <-> document) with Markdown, then plain text
    4. Text message fallback so admin notifications are never dropped
    """
    safe_caption = (caption or "")[:1024]
    primary = bot.send_document if is_document else bot.send_photo
    alternate = bot.send_photo if is_document else bot.send_document

    attempts = [
        (primary, {"parse_mode": "Markdown"}),
        (primary, {}),
        (alternate, {"parse_mode": "Markdown"}),
        (alternate, {}),
    ]
    for fn, extra in attempts:
        try:
            return fn(chat_id, file_id, caption=safe_caption, reply_markup=reply_markup, **extra)
        except Exception as e:
            print(f"Media send attempt failed ({fn.__name__}, {extra}): {e}")

    traceback.print_exc()
    return bot.send_message(chat_id, caption, reply_markup=reply_markup)


# ─── Main Menus ───────────────────────────────────────────────────────────────

def main_menu_keyboard() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("🛒 Plan ဝယ်ယူရန်", callback_data="menu_buy"),
        types.InlineKeyboardButton("📦 ကျွန်ုပ်၏ Plan များ", callback_data="menu_my_subs"),
    )
    markup.add(
        types.InlineKeyboardButton("🎟️ Coupon ထည့်ရန်", callback_data="menu_coupon"),
        types.InlineKeyboardButton("💬 ဆက်သွယ်ရန်", callback_data="menu_support"),
    )
    return markup


def buy_menu_keyboard() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🎥 Zoom Pro Plan များ", callback_data="cat_zoom"),
        types.InlineKeyboardButton("🎨 Canva Pro Plan များ", callback_data="cat_canva"),
    )
    markup.add(types.InlineKeyboardButton("🏠 ပင်မစာမျက်နှာ", callback_data="menu_home"))
    return markup


def back_to_main() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(types.InlineKeyboardButton("🏠 ပင်မစာမျက်နှာ", callback_data="menu_home"))
    return markup


def back_to_buy() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup()
    markup.add(
        types.InlineKeyboardButton("⬅️ Plan များသို့", callback_data="menu_buy"),
        types.InlineKeyboardButton("🏠 ပင်မစာမျက်နှာ", callback_data="menu_home"),
    )
    return markup


# ─── Plan Keyboards ───────────────────────────────────────────────────────────

def zoom_plans_keyboard(plans: List[Dict], renew_eligible: bool = False) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    for p in sorted(plans, key=lambda x: int(x.get("sort_order", 99) or 99)):
        rp = str(p.get("renew_price", "")).strip()
        if renew_eligible and rp and rp not in ("", "0", "0.0"):
            price_label = f"🔄 {rp} MMK (သက်တမ်းတိုး)"
        else:
            price_label = f"{p['price']} MMK"
        label = f"🎥 {p['name']} · {p['days']} ရက် · {price_label}"
        markup.add(types.InlineKeyboardButton(label, callback_data=f"plan_zoom_{p['id']}"))
    markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="menu_buy"))
    return markup


def canva_plans_keyboard(plans: List[Dict], renew_eligible: bool = False) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    for p in sorted(plans, key=lambda x: int(x.get("sort_order", 99) or 99)):
        rp = str(p.get("renew_price", "")).strip()
        if renew_eligible and rp and rp not in ("", "0", "0.0"):
            price_label = f"🔄 {rp} MMK (သက်တမ်းတိုး)"
        else:
            price_label = f"{p['price']} MMK"
        label = f"🎨 {p['name']} · {p['days']} ရက် · {price_label}"
        markup.add(types.InlineKeyboardButton(label, callback_data=f"plan_canva_{p['id']}"))
    markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="menu_buy"))
    return markup


# ─── Payment Keyboards ────────────────────────────────────────────────────────

def payment_methods_keyboard(methods: List[Dict], order_id: str) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    for m in methods:
        label = f"{m.get('icon', '💳')} {m['name']} · {m['account_info']}"
        markup.add(types.InlineKeyboardButton(
            label, callback_data=f"pay_method_{order_id}_{m['name']}"
        ))
    markup.add(types.InlineKeyboardButton("❌ ပယ်ဖျက်မည်", callback_data="menu_home"))
    return markup


def _copy_button(label: str, copy_value: str) -> types.InlineKeyboardButton:
    """Create a Telegram native CopyText inline button compatible with pyTelegramBotAPI 4.14+ and 4.36+."""
    val = str(copy_value).strip()[:256]
    if hasattr(types, "CopyTextButton"):
        return types.InlineKeyboardButton(label, copy_text=types.CopyTextButton(text=val))
    btn = types.InlineKeyboardButton(label)
    btn.to_dict = lambda: {"text": label, "copy_text": {"text": val}}
    return btn


def admin_order_keyboard(order_id: str, email: str = "", tx_no: str = "") -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=2)
    copy_row = []
    if str(email or "").strip():
        copy_row.append(_copy_button("📋 Copy Email", email))
    if str(tx_no or "").strip():
        copy_row.append(_copy_button("📋 Copy Tran ID", tx_no))
    if copy_row:
        markup.row(*copy_row)
    markup.row(
        types.InlineKeyboardButton("✅ အတည်ပြု", callback_data=f"admin_approve_{order_id}"),
        types.InlineKeyboardButton("❌ ငြင်းပယ်", callback_data=f"admin_decline_{order_id}"),
    )
    return markup


def admin_approve_delivery_keyboard(order_id: str, product_type: str) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(types.InlineKeyboardButton(
        "📤 ပစ္စည်းအချက်အလက် ပို့ရန်", callback_data=f"admin_deliver_{order_id}"
    ))
    markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_pending"))
    return markup


# ─── Admin Panel Keyboards ────────────────────────────────────────────────────

def admin_main_keyboard() -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.row(
        types.InlineKeyboardButton("🧾 အော်ဒါများ",        callback_data="admin_pending"),
        types.InlineKeyboardButton("📦 Plan များ",         callback_data="admin_plans"),
    )
    markup.row(
        types.InlineKeyboardButton("📋 Manual အော်ဒါ",   callback_data="admin_manual_order"),
        types.InlineKeyboardButton("🔁 42d သက်တမ်းတိုး",   callback_data="admin_renewals"),
    )
    markup.row(
        types.InlineKeyboardButton("💳 ငွေလက်ခံနည်း",    callback_data="admin_payments"),
        types.InlineKeyboardButton("👥 သုံးစွဲသူများ",      callback_data="admin_users"),
    )
    markup.row(
        types.InlineKeyboardButton("📢 ကြေညာစာပို့",      callback_data="admin_broadcast"),
        types.InlineKeyboardButton("🎟️ Coupon များ",      callback_data="admin_coupons"),
    )
    markup.row(
        types.InlineKeyboardButton("📈 အစီရင်ခံစာ",      callback_data="admin_reports"),
        types.InlineKeyboardButton("📊 စာရင်းချုပ်",        callback_data="admin_stats"),
    )
    return markup


def admin_users_keyboard(users: List[Dict], page: int = 0) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    per_page = 10
    start = page * per_page
    page_users = users[start:start + per_page]
    for u in page_users:
        name = u.get("first_name") or u.get("username") or str(u.get("user_id"))
        markup.add(types.InlineKeyboardButton(
            f"👤 {name}", callback_data=f"admin_user_{u['user_id']}"
        ))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️", callback_data=f"admin_users_page_{page-1}"))
    if start + per_page < len(users):
        nav.append(types.InlineKeyboardButton("➡️", callback_data=f"admin_users_page_{page+1}"))
    if nav:
        markup.add(*nav)
    markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
    return markup


def admin_user_detail_keyboard(user_id: int, is_blocked: bool) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=2)
    block_label = "🔓 ပြန်ဖွင့်ရန်" if is_blocked else "🚫 ပိတ်ထားရန်"
    markup.add(
        types.InlineKeyboardButton(block_label, callback_data=f"admin_toggle_block_{user_id}"),
        types.InlineKeyboardButton("📋 အော်ဒါများ", callback_data=f"admin_user_orders_{user_id}"),
    )
    markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_users"))
    return markup


def admin_coupons_keyboard(coupons: List[Dict]) -> types.InlineKeyboardMarkup:
    markup = types.InlineKeyboardMarkup(row_width=1)
    for c in coupons[:15]:
        status = "✅" if str(c.get("is_active", "")).upper() == "TRUE" else "❌"
        used = c.get("used_count", 0)
        max_u = c.get("max_uses", 1)
        markup.add(types.InlineKeyboardButton(
            f"{status} {c['code']} · {c['product_type']} · {used}/{max_u} ကြိမ်",
            callback_data=f"admin_coupon_{c['code']}"
        ))
    markup.add(
        types.InlineKeyboardButton("➕ Coupon အသစ်", callback_data="admin_coupon_new"),
        types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="admin_panel"),
    )
    return markup


# ─── Subscription Display ─────────────────────────────────────────────────────

def format_subscription(sub: Dict) -> str:
    product = str(sub.get("product_type", "Unknown"))
    plan = str(sub.get("plan_name", ""))
    expiry_raw = sub.get("expiry_date", "N/A")
    expiry = expiry_raw[:10] if isinstance(expiry_raw, str) and len(expiry_raw) > 10 else str(expiry_raw)

    rem_line = ""
    try:
        from lib import sheets
        exp_d = sheets.parse_sheet_date(expiry_raw)
        if exp_d is not None:
            expiry = exp_d.strftime("%Y-%m-%d")
            rem = (exp_d - sheets.now_mmt().date()).days
            if rem == 0:
                rem_line = "⏳ ကျန်ရက်: ယနေ့ သက်တမ်းကုန်မည်\n"
            elif rem > 0:
                rem_line = f"⏳ ကျန်ရက်: `{rem} ရက်`\n"
            else:
                rem_line = f"⚠️ သက်တမ်းကုန်ပြီး (`{abs(rem)} ရက်`)\n"
    except Exception:
        pass

    icons = {"VPN": "🔐", "ZOOM": "🎥", "CANVA": "🎨"}
    icon = icons.get(product.upper(), "📦")

    text = f"{icon} *{escape_md(product)} — {escape_md(plan)}*\n"
    text += f"📅 သက်တမ်းကုန်: `{sanitize_code(expiry)}`\n"
    if rem_line:
        text += rem_line

    if sub.get("key_or_link"):
        text += f"🔑 Key / Link: `{sanitize_code(sub['key_or_link'])}`\n"

    data_limit = sub.get("data_limit_gb")
    if data_limit and str(data_limit) not in ("", "0"):
        used = sub.get("data_used_gb", 0) or 0
        text += f"💾 ဒေတာ: {used}/{data_limit} GB\n"

    return text


def format_payment_methods(methods: List[Dict]) -> str:
    lines = []
    for m in methods:
        icon = m.get("icon", "💳")
        acc = sanitize_code(m.get("account_info", ""))
        name = escape_md(m.get("account_name", ""))
        note = escape_md(m.get("note", ""))
        method_title = escape_md(m.get("name", "Bank"))

        block = f"{icon} *{method_title}*\n"
        if name:
            block += f"👤 {name}\n"
        block += f"🔢 `{acc}`\n"
        if note:
            block += f"📝 _{note}_\n"

        lines.append(block.strip())
    return "\n\n".join(lines)
