"""
Keyboard builders, safe HTML/Markdown formatting, and helper utilities for the bot.
"""
import html
import re
import traceback
from telebot import types
from typing import Any, List, Dict

from lib import config, products


# ─── Safe Formatting & Messaging Helpers ──────────────────────────────────────

_TG_HTML_TAG_RE = re.compile(r"</?([a-z]+)(?:\s+[^>]*)?>", re.IGNORECASE)
_SELF_CLOSING_OR_ALLOWED = {"b", "strong", "i", "em", "u", "ins", "s", "strike", "del", "code", "pre", "blockquote", "a", "tg-spoiler"}


def esc(text: Any) -> str:
    """Escape HTML special characters (<, >, &) in dynamic values safely."""
    s = str(text) if text is not None else ""
    return html.escape(s, quote=False)


def strip_html_tags(text: str) -> str:
    """Strip Telegram HTML formatting tags and unescape entities for plain-text fallback."""
    if not text:
        return ""
    stripped = _TG_HTML_TAG_RE.sub(
        lambda m: "" if m.group(1).lower() in _SELF_CLOSING_OR_ALLOWED else m.group(0),
        text,
    )
    return html.unescape(stripped)


def truncate_html(text: str, max_len: int = 1020) -> str:
    """
    Truncate Telegram HTML without splitting an open tag or HTML entity,
    then close any still-open tags in LIFO order within max_len.
    """
    s = str(text or "")
    if len(s) <= max_len:
        return s

    suffix = "..."
    budget = max(0, max_len - len(suffix) - 48)
    cut = s[:budget]

    # Never end inside an incomplete <tag ... or &entity;
    last_lt = cut.rfind("<")
    last_gt = cut.rfind(">")
    if last_lt > last_gt:
        cut = cut[:last_lt]
    last_amp = cut.rfind("&")
    last_semi = cut.rfind(";")
    if last_amp > last_semi and (len(cut) - last_amp) <= 10:
        cut = cut[:last_amp]

    stack: List[str] = []
    for m in _TG_HTML_TAG_RE.finditer(cut):
        tag = m.group(1).lower()
        if tag not in _SELF_CLOSING_OR_ALLOWED:
            continue
        is_close = m.group(0).startswith("</")
        if is_close:
            if stack and stack[-1] == tag:
                stack.pop()
            elif tag in stack:
                idx = len(stack) - 1 - stack[::-1].index(tag)
                del stack[idx:]
        else:
            stack.append(tag)

    closing = "".join(f"</{tag}>" for tag in reversed(stack))
    result = f"{cut.rstrip()}{suffix}{closing}"
    if len(result) > max_len:
        excess = len(result) - max_len
        cut = cut[:max(0, len(cut) - excess)]
        result = f"{cut.rstrip()}{suffix}{closing}"
    return result


def is_maintenance_mode() -> bool:
    """Return True when BOT_MODE is configured as maintenance."""
    return str(getattr(config, "BOT_MODE", "live") or "live").strip().lower() == "maintenance"


def guard_maintenance(
    bot,
    chat_id: int,
    user_id: int,
    callback_id: str = "",
    message_id: int = 0,
) -> bool:
    """
    Block non-admin users politely when BOT_MODE is 'maintenance'.
    Returns True if blocked (caller should return immediately).
    """
    if not is_maintenance_mode() or user_id == config.ADMIN_ID:
        return False
    from lib.messages import MAINTENANCE_MESSAGE
    if callback_id:
        try:
            bot.answer_callback_query(
                callback_id,
                "🛠️ စနစ် ခေတ္တပြုပြင်နေပါသည်။",
                show_alert=False,
            )
        except Exception:
            pass
    if message_id:
        edit_safe(bot, chat_id, message_id, MAINTENANCE_MESSAGE)
    else:
        send_safe(bot, chat_id, MAINTENANCE_MESSAGE)
    return True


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


def _plain_fallback_text(text: str, parse_mode: str) -> str:
    if parse_mode and parse_mode.upper() == "HTML":
        return strip_html_tags(text)
    return text


def send_safe(bot, chat_id: int, text: str, parse_mode: str = "HTML", **kwargs):
    """Send an HTML (default) message, falling back cleanly to plain text on entity errors."""
    try:
        return bot.send_message(chat_id, text, parse_mode=parse_mode, **kwargs)
    except Exception as e:
        print(f"{parse_mode} send_message failed ({e}), retrying as plain text")
        return bot.send_message(chat_id, _plain_fallback_text(text, parse_mode), **kwargs)


def edit_safe(
    bot,
    chat_id: int,
    message_id: int,
    text: str,
    reply_markup=None,
    parse_mode: str = "HTML",
):
    """Edit an HTML (default) message safely, ignoring 'not modified' and falling back gracefully."""
    try:
        return bot.edit_message_text(
            text,
            chat_id=chat_id,
            message_id=message_id,
            parse_mode=parse_mode,
            reply_markup=reply_markup,
        )
    except Exception as e:
        if "message is not modified" in str(e).lower():
            return None
        plain = _plain_fallback_text(text, parse_mode)
        try:
            return bot.edit_message_text(
                plain,
                chat_id=chat_id,
                message_id=message_id,
                reply_markup=reply_markup,
            )
        except Exception as e2:
            if "message is not modified" in str(e2).lower():
                return None
            return send_safe(bot, chat_id, text, parse_mode=parse_mode, reply_markup=reply_markup)


def send_markdown_safe(bot, chat_id: int, text: str, **kwargs):
    """Send a Markdown message, falling back to plain text if entity parsing fails."""
    return send_safe(bot, chat_id, text, parse_mode="Markdown", **kwargs)


def edit_markdown_safe(bot, chat_id: int, message_id: int, text: str, reply_markup=None):
    """Edit a Markdown message safely, ignoring 'not modified' and falling back to plain text/send."""
    return edit_safe(bot, chat_id, message_id, text, reply_markup=reply_markup, parse_mode="Markdown")


def send_media_safe(
    bot,
    chat_id: int,
    file_id: str,
    caption: str,
    is_document: bool = False,
    reply_markup=None,
    parse_mode: str = "HTML",
):
    """
    Send a photo or document with caption and automatic fallbacks:
    1. Primary media method with formatted caption (HTML by default)
    2. Primary media method with plain caption (tags stripped)
    3. Alternate media method (photo <-> document) formatted, then plain
    4. Formatted text message fallback so admin notifications are never dropped
    """
    is_html = bool(parse_mode and parse_mode.upper() == "HTML")
    formatted_caption = truncate_html(caption or "", 1020) if is_html else (caption or "")[:1024]
    plain_caption = (_plain_fallback_text(caption or "", parse_mode))[:1024]

    primary = bot.send_document if is_document else bot.send_photo
    alternate = bot.send_photo if is_document else bot.send_document

    attempts = [
        (primary, formatted_caption, {"parse_mode": parse_mode}),
        (primary, plain_caption, {}),
        (alternate, formatted_caption, {"parse_mode": parse_mode}),
        (alternate, plain_caption, {}),
    ]
    for fn, cap, extra in attempts:
        try:
            return fn(chat_id, file_id, caption=cap, reply_markup=reply_markup, **extra)
        except Exception as e:
            print(f"Media send attempt failed ({fn.__name__}, {extra}): {e}")

    traceback.print_exc()
    return send_safe(bot, chat_id, caption, parse_mode=parse_mode, reply_markup=reply_markup)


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
    for spec in products.get_enabled_products():
        markup.add(types.InlineKeyboardButton(spec.menu_label, callback_data=f"cat_{spec.slug}"))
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

def plans_keyboard(product_type: str, plans: List[Dict], renew_eligible: bool = False) -> types.InlineKeyboardMarkup:
    """Build a plan selection keyboard dynamically from the product registry."""
    spec = products.get_product(product_type)
    emoji = spec.emoji if spec else products.get_product_icon(product_type)
    slug = spec.slug if spec else str(product_type or "zoom").strip().lower()

    markup = types.InlineKeyboardMarkup(row_width=1)
    for p in sorted(plans, key=lambda x: int(x.get("sort_order", 99) or 99)):
        rp = str(p.get("renew_price", "")).strip()
        if renew_eligible and rp and rp not in ("", "0", "0.0"):
            price_label = f"🔄 {rp} MMK (သက်တမ်းတိုး)"
        else:
            price_label = f"{p['price']} MMK"
        label = f"{emoji} {p['name']} · {p['days']} ရက် · {price_label}"
        markup.add(types.InlineKeyboardButton(label, callback_data=f"plan_{slug}_{p['id']}"))
    markup.add(types.InlineKeyboardButton("⬅️ နောက်သို့", callback_data="menu_buy"))
    return markup


def zoom_plans_keyboard(plans: List[Dict], renew_eligible: bool = False) -> types.InlineKeyboardMarkup:
    return plans_keyboard("ZOOM", plans, renew_eligible=renew_eligible)


def canva_plans_keyboard(plans: List[Dict], renew_eligible: bool = False) -> types.InlineKeyboardMarkup:
    return plans_keyboard("CANVA", plans, renew_eligible=renew_eligible)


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
                rem_line = "⏳ ကျန်ရက်: <b>ယနေ့ သက်တမ်းကုန်မည်</b>\n"
            elif rem > 0:
                rem_line = f"⏳ ကျန်ရက်: <code>{rem} ရက်</code>\n"
            else:
                rem_line = f"⚠️ သက်တမ်းကုန်ပြီး (<code>{abs(rem)} ရက်</code>)\n"
    except Exception:
        pass

    icon = products.get_product_icon(product)

    text = f"{icon} <b>{esc(product)} — {esc(plan)}</b>\n"
    text += f"📅 သက်တမ်းကုန်: <code>{esc(expiry)}</code>\n"
    if rem_line:
        text += rem_line

    if sub.get("key_or_link"):
        text += f"🔑 Key / Link: <code>{esc(sub['key_or_link'])}</code>\n"

    data_limit = sub.get("data_limit_gb")
    if data_limit and str(data_limit) not in ("", "0"):
        used = sub.get("data_used_gb", 0) or 0
        text += f"💾 ဒေတာ: <code>{esc(used)}/{esc(data_limit)} GB</code>\n"

    return text


def format_payment_methods(methods: List[Dict]) -> str:
    lines = []
    for m in methods:
        icon = m.get("icon", "💳")
        acc = esc(m.get("account_info", ""))
        name = esc(m.get("account_name", ""))
        note = esc(m.get("note", ""))
        method_title = esc(m.get("name", "Bank"))

        block = f"{esc(icon)} <b>{method_title}</b>\n"
        if name:
            block += f"👤 {name}\n"
        block += f"🔢 <code>{acc}</code>\n"
        if note:
            block += f"📝 <i>{note}</i>\n"

        lines.append(block.strip())
    return "\n\n".join(lines)
