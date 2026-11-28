"""
Admin: Plans Management (Zoom & Canva) — serverless-safe via user_states
- View all plans
- Add a new plan (wizard)
- Edit plan price/days/status
- Delete plan
"""
import telebot
from telebot import types

from lib import sheets, config
from lib.bot_helpers import escape_md, sanitize_code, edit_markdown_safe, send_markdown_safe


def is_admin(uid):
    return uid == config.ADMIN_ID


def handle_plan_add_step(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    if message.text == "❌ Cancel":
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(message.chat.id, "Cancelled.", reply_markup=types.ReplyKeyboardRemove())
        return

    step = int(state_data.get("step", 1) or 1)
    product = state_data.get("product", "zoom")
    data = dict(state_data.get("data") or {})
    prompts = {
        1: ("name", "*Step 2/4* — Enter selling price (MMK):", 2),
        2: ("price", "*Step 3/4* — Enter buying price (MMK):", 3),
        3: ("buying_price", "*Step 4/4* — Enter number of days:", 4),
    }
    if step in prompts:
        field, next_prompt, next_step = prompts[step]
        data[field] = (message.text or "").strip()
        sheets.set_user_state(
            message.chat.id,
            "admin_plan_add",
            {"product": product, "step": next_step, "data": data},
            row_idx=row_idx,
        )
        bot.send_message(message.chat.id, next_prompt, parse_mode="Markdown", reply_markup=_cancel_kb())
    elif step == 4:
        data["days"] = (message.text or "").strip()
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        try:
            ws = sheets.get_sheet(f"{product}_plans")
            headers = sheets.SHEET_SCHEMAS[f"{product}_plans"]
            existing = sheets._sheet_to_dicts(ws)
            new_id = str(max([int(p.get("id", 0) or 0) for p in existing] + [0]) + 1)
            sort_order = str(len(existing) + 1)
            row = {h: "" for h in headers}
            row.update({
                "id": new_id,
                "name": data["name"],
                "days": data["days"],
                "price": data["price"],
                "buying_price": data["buying_price"],
                "status": "active",
                "sort_order": sort_order,
                "requires_email": "TRUE",
            })
            ws.append_row([row[h] for h in headers])
            send_markdown_safe(
                bot,
                message.chat.id,
                f"✅ *{escape_md(data['name'])}* added!\nID: `{new_id}` · {escape_md(data['days'])}d · {escape_md(data['price'])} MMK",
                reply_markup=types.ReplyKeyboardRemove(),
            )
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ Error: {e}", reply_markup=types.ReplyKeyboardRemove())


def handle_plan_edit_save(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    if message.text == "❌ Cancel":
        bot.send_message(message.chat.id, "Cancelled.", reply_markup=types.ReplyKeyboardRemove())
        return
    product = state_data.get("product")
    plan_id = state_data.get("plan_id")
    field = state_data.get("field")
    value = (message.text or "").strip()
    try:
        ws = sheets.get_sheet(f"{product}_plans")
        headers = sheets.SHEET_SCHEMAS[f"{product}_plans"]
        plan_row = sheets._find_row(ws, "id", plan_id, headers)
        if not plan_row or field not in headers:
            bot.send_message(message.chat.id, "❌ Plan or field not found.", reply_markup=types.ReplyKeyboardRemove())
            return
        col = headers.index(field) + 1
        ws.update_cell(plan_row, col, value)
        send_markdown_safe(
            bot,
            message.chat.id,
            f"✅ *{escape_md(field)}* updated to `{sanitize_code(value)}`",
            reply_markup=types.ReplyKeyboardRemove(),
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ Error: {e}", reply_markup=types.ReplyKeyboardRemove())


def register(bot: telebot.TeleBot):

    # ── Entry: Plans Menu ────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_plans")
    def cb_plans_menu(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("🎥 Zoom Plans",  callback_data="plans_zoom"),
            types.InlineKeyboardButton("🎨 Canva Plans", callback_data="plans_canva"),
        )
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
        edit_markdown_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            "📦 *Plan Management*\n\nSelect a product:",
            reply_markup=markup,
        )

    # ── List Plans ───────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data in ("plans_zoom", "plans_canva"))
    def cb_list_plans(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        product = "zoom" if call.data == "plans_zoom" else "canva"
        _show_plans(bot, call.message.chat.id, product, call.message.message_id)

    def _show_plans(bot, chat_id, product, edit_id=None):
        sheet_name = f"{product}_plans"
        plans = sheets._sheet_to_dicts(sheets.get_sheet(sheet_name))
        emoji = "🎥" if product == "zoom" else "🎨"
        label = "Zoom" if product == "zoom" else "Canva"

        markup = types.InlineKeyboardMarkup(row_width=2)
        text = f"{emoji} *{label} Plans* ({len(plans)} total)\n\n"

        for p in sorted(plans, key=lambda x: int(x.get("sort_order") or 99)):
            status_icon = "✅" if str(p.get("status", "")).lower() == "active" else "❌"
            price_val = int(float(str(p.get("price") or 0).replace(",", "")))
            text += (
                f"{status_icon} *{escape_md(p.get('name', ''))}*\n"
                f"   {p.get('days', '')}d · {price_val:,} MMK\n"
            )
            markup.row(
                types.InlineKeyboardButton("✏️ Edit", callback_data=f"plan_edit_{product}_{p['id']}"),
                types.InlineKeyboardButton("🗑️ Del",  callback_data=f"plan_del_{product}_{p['id']}"),
            )

        markup.add(types.InlineKeyboardButton("➕ Add Plan", callback_data=f"plan_add_{product}"))
        markup.add(types.InlineKeyboardButton("⬅️ Plans Menu", callback_data="admin_plans"))

        if edit_id:
            edit_markdown_safe(bot, chat_id, edit_id, text, reply_markup=markup)
        else:
            send_markdown_safe(bot, chat_id, text, reply_markup=markup)

    # ── Delete Plan ───────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_del_") and
                                not c.data.startswith("plan_del_confirm_"))
    def cb_del_plan(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        _, _, product, plan_id = call.data.split("_", 3)
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=2)
        markup.add(
            types.InlineKeyboardButton("✅ Yes, Delete", callback_data=f"plan_del_confirm_{product}_{plan_id}"),
            types.InlineKeyboardButton("❌ Cancel",      callback_data=f"plans_{product}"),
        )
        bot.send_message(
            call.message.chat.id,
            f"⚠️ Delete plan `{sanitize_code(plan_id)}` from *{escape_md(product)}*?\nThis cannot be undone.",
            parse_mode="Markdown",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_del_confirm_"))
    def cb_del_confirm(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        parts = call.data.replace("plan_del_confirm_", "").split("_", 1)
        product, plan_id = parts[0], parts[1]
        bot.answer_callback_query(call.id)
        try:
            ws = sheets.get_sheet(f"{product}_plans")
            headers = sheets.SHEET_SCHEMAS[f"{product}_plans"]
            row_idx = sheets._find_row(ws, "id", plan_id, headers)
            if row_idx:
                ws.delete_rows(row_idx)
                bot.send_message(call.message.chat.id, f"✅ Plan `{sanitize_code(plan_id)}` deleted.", parse_mode="Markdown")
            else:
                bot.send_message(call.message.chat.id, "❌ Plan not found.")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"❌ Error: {e}")
        _show_plans(bot, call.message.chat.id, product)

    # ── Edit Plan ─────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_edit_"))
    def cb_edit_plan(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        parts = call.data.replace("plan_edit_", "").split("_", 1)
        product, plan_id = parts[0], parts[1]
        bot.answer_callback_query(call.id)

        ws = sheets.get_sheet(f"{product}_plans")
        plans = sheets._sheet_to_dicts(ws)
        plan = next((p for p in plans if str(p.get("id")) == str(plan_id)), None)
        if not plan:
            bot.send_message(call.message.chat.id, "❌ Plan not found.")
            return

        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("✏️ Change Name",   callback_data=f"plan_field_{product}_{plan_id}_name"),
            types.InlineKeyboardButton("💰 Change Price",  callback_data=f"plan_field_{product}_{plan_id}_price"),
            types.InlineKeyboardButton("📅 Change Days",   callback_data=f"plan_field_{product}_{plan_id}_days"),
            types.InlineKeyboardButton("🔄 Toggle Status", callback_data=f"plan_toggle_{product}_{plan_id}"),
            types.InlineKeyboardButton("⬅️ Back",          callback_data=f"plans_{product}"),
        )
        price_val = int(float(str(plan.get("price") or 0).replace(",", "")))
        send_markdown_safe(
            bot,
            call.message.chat.id,
            f"✏️ *Edit Plan*\n\n"
            f"Name:   {escape_md(plan.get('name'))}\n"
            f"Days:   {plan.get('days')}\n"
            f"Price:  {price_val:,} MMK\n"
            f"Status: {escape_md(plan.get('status') or 'inactive')}",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_toggle_"))
    def cb_toggle_status(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        parts = call.data.replace("plan_toggle_", "").split("_", 1)
        product, plan_id = parts[0], parts[1]
        bot.answer_callback_query(call.id)
        ws = sheets.get_sheet(f"{product}_plans")
        headers = sheets.SHEET_SCHEMAS[f"{product}_plans"]
        plans = sheets._sheet_to_dicts(ws)
        plan = next((p for p in plans if str(p.get("id")) == str(plan_id)), None)
        if not plan:
            bot.send_message(call.message.chat.id, "❌ Not found.")
            return
        new_status = "inactive" if str(plan.get("status", "")).lower() == "active" else "active"
        row_idx = sheets._find_row(ws, "id", plan_id, headers)
        col = headers.index("status") + 1
        ws.update_cell(row_idx, col, new_status)
        bot.send_message(call.message.chat.id, f"✅ Plan status → *{new_status}*", parse_mode="Markdown")

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_field_"))
    def cb_plan_field(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        raw = call.data.replace("plan_field_", "", 1)
        product, rest = raw.split("_", 1)
        plan_id, field = rest.rsplit("_", 1)
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "admin_plan_edit",
            {"product": product, "plan_id": plan_id, "field": field},
        )
        labels = {"name": "new name", "price": "new price (numbers only, MMK)", "days": "number of days"}
        bot.send_message(
            call.message.chat.id,
            f"Enter the {labels.get(field, field)} for this plan:",
            reply_markup=_cancel_kb(),
        )

    # ── Add Plan ──────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_add_"))
    def cb_add_plan(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        product = call.data.replace("plan_add_", "")
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        sheets.set_user_state(
            call.message.chat.id,
            "admin_plan_add",
            {"product": product, "step": 1, "data": {}},
        )
        bot.send_message(
            call.message.chat.id,
            f"➕ *Add {product.title()} Plan*\n\n*Step 1/4* — Enter plan name:",
            parse_mode="Markdown",
            reply_markup=_cancel_kb(),
        )


def _cancel_kb():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    kb.add("❌ Cancel")
    return kb
