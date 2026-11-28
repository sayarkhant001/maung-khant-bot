"""
Admin: Payment Methods Management (serverless-safe via user_states)
- List all methods with account info
- Add new method (wizard)
- Edit method (name, account number, account name, status)
- Delete method
"""
import telebot
from telebot import types
from lib import sheets, config
from lib.bot_helpers import escape_md, sanitize_code, edit_markdown_safe, send_markdown_safe


def is_admin(uid):
    return uid == config.ADMIN_ID


def handle_pm_add_step(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    if message.text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(message.chat.id, "ပယ်ဖျက်လိုက်ပါသည်။", reply_markup=types.ReplyKeyboardRemove())
        return

    step = int(state_data.get("step", 1) or 1)
    data = dict(state_data.get("data") or {})
    prompts = {
        1: ("method_name",  "*အဆင့် ၂/၄* — အကောင့် / ဖုန်းနံပါတ် ရိုက်ထည့်ပါ -", 2),
        2: ("account_info", "*အဆင့် ၃/၄* — အကောင့်ပိုင်ရှင် အမည် ရိုက်ထည့်ပါ -", 3),
        3: ("account_name", "*အဆင့် ၄/၄* — ဝယ်သူများထံ ပြသမည့် မှတ်ချက် (ဥပမာ - 'Note မရေးပါနှင့်') -", 4),
    }
    if step in prompts:
        field, next_prompt, next_step = prompts[step]
        data[field] = (message.text or "").strip()
        sheets.set_user_state(
            message.chat.id,
            "admin_pm_add",
            {"step": next_step, "data": data},
            row_idx=row_idx,
        )
        bot.send_message(message.chat.id, next_prompt, parse_mode="Markdown", reply_markup=_cancel_kb())
    elif step == 4:
        data["note"] = (message.text or "").strip()
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        try:
            ws = sheets.get_sheet("payment_methods")
            headers = sheets.SHEET_SCHEMAS["payment_methods"]
            existing = sheets._sheet_to_dicts(ws)
            new_id = str(max([int(p.get("id", 0) or 0) for p in existing] + [0]) + 1)
            row = {h: "" for h in headers}
            row.update({
                "id": new_id,
                "name": data["method_name"],
                "type": "Mobile Wallet",
                "account_info": data["account_info"],
                "account_name": data.get("account_name", ""),
                "note": data.get("note", ""),
                "icon": "💳",
                "is_active": "TRUE",
            })
            ws.append_row([row[h] for h in headers])
            send_markdown_safe(
                bot,
                message.chat.id,
                f"✅ *{escape_md(data['method_name'])}* ထည့်သွင်းပြီးပါပြီ!\nအကောင့်: `{sanitize_code(data['account_info'])}`",
                reply_markup=types.ReplyKeyboardRemove(),
            )
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ အမှား: {e}", reply_markup=types.ReplyKeyboardRemove())


def handle_pm_edit_save(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    if message.text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        bot.send_message(message.chat.id, "ပယ်ဖျက်လိုက်ပါသည်။", reply_markup=types.ReplyKeyboardRemove())
        return
    method_id = state_data.get("method_id")
    field = state_data.get("field")
    try:
        ws = sheets.get_sheet("payment_methods")
        headers = sheets.SHEET_SCHEMAS["payment_methods"]
        pm_row = sheets._find_row(ws, "id", method_id, headers)
        if not pm_row or field not in headers:
            bot.send_message(message.chat.id, "❌ ငွေလက်ခံနည်းလမ်း သို့မဟုတ် Field မတွေ့ပါ။", reply_markup=types.ReplyKeyboardRemove())
            return
        col = headers.index(field) + 1
        ws.update_cell(pm_row, col, (message.text or "").strip())
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ *{escape_md(field)}* ကို ပြင်ဆင်ပြီးပါပြီ။",
            reply_markup=types.ReplyKeyboardRemove(),
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ အမှား: {e}", reply_markup=types.ReplyKeyboardRemove())


def register(bot: telebot.TeleBot):

    @bot.callback_query_handler(func=lambda c: c.data == "admin_payments")
    def cb_payments(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        _show_methods(bot, call.message.chat.id, call.message.message_id)

    def _show_methods(bot, chat_id, edit_id=None):
        methods = sheets._sheet_to_dicts(sheets.get_sheet("payment_methods"))
        markup = types.InlineKeyboardMarkup(row_width=2)
        text = "💳 *ငွေလက်ခံနည်းလမ်းများ*\n\n"

        for m in methods:
            icon = m.get("icon", "💳")
            status = "✅" if str(m.get("is_active", "")).upper() == "TRUE" else "❌"
            text += (
                f"{status} {icon} *{escape_md(m.get('name', ''))}*\n"
                f"   အကောင့်: `{sanitize_code(m.get('account_info', ''))}`\n\n"
            )
            markup.row(
                types.InlineKeyboardButton("✏️ ပြင်မည်",  callback_data=f"pm_edit_{m['id']}"),
                types.InlineKeyboardButton("🗑️ ဖျက်မည်", callback_data=f"pm_del_{m['id']}"),
            )

        markup.add(types.InlineKeyboardButton("➕ နည်းလမ်းအသစ်ထည့်မည်", callback_data="pm_add"))
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))

        if edit_id:
            edit_markdown_safe(bot, chat_id, edit_id, text, reply_markup=markup)
        else:
            send_markdown_safe(bot, chat_id, text, reply_markup=markup)

    # ── Add Method ────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "pm_add")
    def cb_pm_add(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(call.message.chat.id, "admin_pm_add", {"step": 1, "data": {}})
        bot.send_message(
            call.message.chat.id,
            "💳 *ငွေလက်ခံနည်းလမ်း အသစ်ထည့်ရန်*\n\n*အဆင့် ၁/၄* — နည်းလမ်းအမည် (ဥပမာ - KBZPay) ရိုက်ထည့်ပါ -",
            parse_mode="Markdown",
            reply_markup=_cancel_kb(),
        )

    # ── Edit Method ───────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pm_edit_"))
    def cb_pm_edit(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        method_id = call.data[len("pm_edit_"):]
        bot.answer_callback_query(call.id)
        methods = sheets._sheet_to_dicts(sheets.get_sheet("payment_methods"))
        m = next((x for x in methods if str(x.get("id")) == method_id), None)
        if not m:
            bot.send_message(call.message.chat.id, "❌ မတွေ့ပါ။")
            return
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("✏️ နည်းလမ်းအမည်",   callback_data=f"pm_field_{method_id}_name"),
            types.InlineKeyboardButton("💳 အကောင့်နံပါတ်",  callback_data=f"pm_field_{method_id}_account_info"),
            types.InlineKeyboardButton("👤 အကောင့်အမည်",    callback_data=f"pm_field_{method_id}_account_name"),
            types.InlineKeyboardButton("🔄 ဖွင့်/ပိတ် ပြောင်းရန်", callback_data=f"pm_toggle_{method_id}"),
            types.InlineKeyboardButton("⬅️ နောက်သို့",          callback_data="admin_payments"),
        )
        status = "✅ ဖွင့်ထားသည်" if str(m.get("is_active", "")).upper() == "TRUE" else "❌ ပိတ်ထားသည်"
        send_markdown_safe(
            bot,
            call.message.chat.id,
            f"✏️ *ပြင်ဆင်ရန် - {escape_md(m.get('name', ''))}*\n\n"
            f"အကောင့်: `{sanitize_code(m.get('account_info', ''))}`\n"
            f"အခြေအနေ: {status}",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pm_toggle_"))
    def cb_pm_toggle(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        method_id = call.data[len("pm_toggle_"):]
        bot.answer_callback_query(call.id)
        ws = sheets.get_sheet("payment_methods")
        headers = sheets.SHEET_SCHEMAS["payment_methods"]
        methods = sheets._sheet_to_dicts(ws)
        m = next((x for x in methods if str(x.get("id")) == method_id), None)
        if not m:
            return
        new_is_active = "FALSE" if str(m.get("is_active", "")).upper() == "TRUE" else "TRUE"
        new_status_label = "ဖွင့်ထားသည်" if new_is_active == "TRUE" else "ပိတ်ထားသည်"
        row_idx = sheets._find_row(ws, "id", method_id, headers)
        col = headers.index("is_active") + 1
        ws.update_cell(row_idx, col, new_is_active)
        send_markdown_safe(bot, call.message.chat.id, f"✅ {escape_md(m.get('name', ''))} → *{new_status_label}*")

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pm_field_"))
    def cb_pm_field(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        # Format: pm_field_{method_id}_{field_name} (field_name may contain '_', e.g. account_info)
        raw = call.data[len("pm_field_"):]
        method_id, field = raw.split("_", 1)
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "admin_pm_edit",
            {"method_id": method_id, "field": field},
        )
        labels = {
            "name": "နည်းလမ်းအမည်အသစ်",
            "account_info": "အကောင့်နံပါတ်အသစ်",
            "account_name": "အကောင့်ပိုင်ရှင်အမည်အသစ်",
        }
        bot.send_message(
            call.message.chat.id,
            f"{labels.get(field, field)} ကို ရိုက်ထည့်ပါ -",
            reply_markup=_cancel_kb(),
        )

    # ── Delete Method ─────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pm_del_") and
                                not c.data.startswith("pm_del_confirm_"))
    def cb_pm_del(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        method_id = call.data[len("pm_del_"):]
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("✅ ဖျက်မည်", callback_data=f"pm_del_confirm_{method_id}"),
            types.InlineKeyboardButton("❌ မဖျက်ပါ", callback_data="admin_payments"),
        )
        bot.send_message(
            call.message.chat.id,
            f"⚠️ ငွေလက်ခံနည်းလမ်း `{sanitize_code(method_id)}` ကို ဖျက်မည်လား?",
            parse_mode="Markdown",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("pm_del_confirm_"))
    def cb_pm_del_confirm(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        method_id = call.data[len("pm_del_confirm_"):]
        bot.answer_callback_query(call.id)
        try:
            ws = sheets.get_sheet("payment_methods")
            headers = sheets.SHEET_SCHEMAS["payment_methods"]
            row_idx = sheets._find_row(ws, "id", method_id, headers)
            if row_idx:
                ws.delete_rows(row_idx)
                bot.send_message(call.message.chat.id, "✅ ဖျက်ပြီးပါပြီ။")
            else:
                bot.send_message(call.message.chat.id, "❌ မတွေ့ပါ။")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"❌ အမှား: {e}")
        _show_methods(bot, call.message.chat.id)


def _cancel_kb():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    kb.add("❌ ပယ်ဖျက်မည်")
    return kb
