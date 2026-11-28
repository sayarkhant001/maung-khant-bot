"""
Admin: Dynamic Plans Management (registry-driven) — serverless-safe via user_states
- View all plans
- Add a new plan (wizard)
- Edit plan price/days/status
- Delete plan
"""
import telebot
from telebot import types

from lib import sheets, config, products
from lib.bot_helpers import esc, edit_safe, send_safe


def is_admin(uid):
    return uid == config.ADMIN_ID


def handle_plan_add_step(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    if message.text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        bot.send_message(message.chat.id, "ပယ်ဖျက်လိုက်ပါသည်။", reply_markup=types.ReplyKeyboardRemove())
        return

    step = int(state_data.get("step", 1) or 1)
    product = state_data.get("product", "zoom")
    data = dict(state_data.get("data") or {})
    prompts = {
        1: ("name", "<b>အဆင့် ၂/၄</b> — ရောင်းဈေး (MMK) ရိုက်ထည့်ပါ —", 2),
        2: ("price", "<b>အဆင့် ၃/၄</b> — အရင်းဈေး / Buying Price (MMK) ရိုက်ထည့်ပါ —", 3),
        3: ("buying_price", "<b>အဆင့် ၄/၄</b> — သက်တမ်း ရက်အရေအတွက် ထည့်သွင်းပါ —", 4),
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
        send_safe(bot, message.chat.id, next_prompt, reply_markup=_cancel_kb())
    elif step == 4:
        data["days"] = (message.text or "").strip()
        sheets.clear_user_state(message.chat.id, row_idx=row_idx)
        try:
            sheet_name = products.get_plan_sheet_name(product)
            ws = sheets.get_sheet(sheet_name)
            headers = sheets.SHEET_SCHEMAS.get(sheet_name) or sheets.SHEET_SCHEMAS["zoom_plans"]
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
                "requires_email": "TRUE" if products.requires_email(product) else "FALSE",
            })
            ws.append_row([row[h] for h in headers])
            send_safe(
                bot,
                message.chat.id,
                f"✅ <b>{esc(data['name'])}</b> ထည့်သွင်းပြီးပါပြီ!\nID: <code>{esc(new_id)}</code> · {esc(data['days'])} ရက် · {esc(data['price'])} MMK",
                reply_markup=types.ReplyKeyboardRemove(),
            )
        except Exception as e:
            bot.send_message(message.chat.id, f"❌ အမှား: {e}", reply_markup=types.ReplyKeyboardRemove())


def handle_plan_edit_save(bot: telebot.TeleBot, message: types.Message, state_data: dict, row_idx=None):
    sheets.clear_user_state(message.chat.id, row_idx=row_idx)
    if message.text in ("❌ Cancel", "❌ ပယ်ဖျက်မည်"):
        bot.send_message(message.chat.id, "ပယ်ဖျက်လိုက်ပါသည်။", reply_markup=types.ReplyKeyboardRemove())
        return
    product = state_data.get("product")
    plan_id = state_data.get("plan_id")
    field = state_data.get("field")
    value = (message.text or "").strip()
    try:
        sheet_name = products.get_plan_sheet_name(product)
        ws = sheets.get_sheet(sheet_name)
        headers = sheets.SHEET_SCHEMAS.get(sheet_name) or sheets.SHEET_SCHEMAS["zoom_plans"]
        plan_row = sheets._find_row(ws, "id", plan_id, headers)
        if not plan_row or field not in headers:
            bot.send_message(message.chat.id, "❌ Plan သို့မဟုတ် Field မတွေ့ပါ။", reply_markup=types.ReplyKeyboardRemove())
            return
        col = headers.index(field) + 1
        ws.update_cell(plan_row, col, value)
        send_safe(
            bot,
            message.chat.id,
            f"✅ <b>{esc(field)}</b> ကို <code>{esc(value)}</code> သို့ ပြင်ဆင်ပြီးပါပြီ။",
            reply_markup=types.ReplyKeyboardRemove(),
        )
    except Exception as e:
        bot.send_message(message.chat.id, f"❌ အမှား: {e}", reply_markup=types.ReplyKeyboardRemove())


def register(bot: telebot.TeleBot):

    # ── Entry: Plans Menu ────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "admin_plans")
    def cb_plans_menu(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=1)
        for spec in products.get_manageable_products():
            markup.add(
                types.InlineKeyboardButton(
                    f"{spec.emoji} {spec.name} Plan များ",
                    callback_data=f"plans_{spec.slug}",
                )
            )
        markup.add(types.InlineKeyboardButton("⬅️ Admin Panel", callback_data="admin_panel"))
        edit_safe(
            bot,
            call.message.chat.id,
            call.message.message_id,
            "📦 <b>Plan စီမံခန့်ခွဲမှု</b>\n\nဝန်ဆောင်မှု ရွေးချယ်ပါ —",
            reply_markup=markup,
        )

    # ── List Plans ───────────────────────────────────────────────────────────

    @bot.callback_query_handler(
        func=lambda c: bool(c.data and c.data.startswith("plans_") and products.get_product(c.data[len("plans_"):]))
    )
    def cb_list_plans(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        bot.answer_callback_query(call.id)
        product = call.data[len("plans_"):]
        _show_plans(bot, call.message.chat.id, product, call.message.message_id)

    def _show_plans(bot, chat_id, product, edit_id=None):
        spec = products.get_product(product)
        sheet_name = spec.sheet_name if spec else products.get_plan_sheet_name(product)
        plans = sheets._sheet_to_dicts(sheets.get_sheet(sheet_name))
        emoji = spec.emoji if spec else products.get_product_icon(product)
        label = spec.name if spec else str(product).title()
        slug = spec.slug if spec else str(product).lower()

        markup = types.InlineKeyboardMarkup(row_width=2)
        text = f"{emoji} <b>{esc(label)} Plan များ</b> (စုစုပေါင်း {len(plans)})\n\n"

        for p in sorted(plans, key=lambda x: int(x.get("sort_order") or 99)):
            status_icon = "✅" if str(p.get("status", "")).lower() == "active" else "❌"
            price_val = int(float(str(p.get("price") or 0).replace(",", "")))
            text += (
                f"{status_icon} <b>{esc(p.get('name', ''))}</b>\n"
                f"   <code>{esc(p.get('days', ''))}</code> ရက် · <code>{price_val:,} MMK</code>\n"
            )
            markup.row(
                types.InlineKeyboardButton("✏️ ပြင်မည်", callback_data=f"plan_edit_{slug}_{p['id']}"),
                types.InlineKeyboardButton("🗑️ ဖျက်မည်", callback_data=f"plan_del_{slug}_{p['id']}"),
            )

        markup.add(types.InlineKeyboardButton("➕ Plan အသစ်ထည့်မည်", callback_data=f"plan_add_{slug}"))
        markup.add(types.InlineKeyboardButton("⬅️ Plan မီနူး", callback_data="admin_plans"))

        if edit_id:
            edit_safe(bot, chat_id, edit_id, text, reply_markup=markup)
        else:
            send_safe(bot, chat_id, text, reply_markup=markup)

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
            types.InlineKeyboardButton("✅ ဖျက်မည်", callback_data=f"plan_del_confirm_{product}_{plan_id}"),
            types.InlineKeyboardButton("❌ မဖျက်ပါ", callback_data=f"plans_{product}"),
        )
        send_safe(
            bot,
            call.message.chat.id,
            f"⚠️ <b>{esc(product)}</b> ထဲမှ Plan <code>{esc(plan_id)}</code> ကို ဖျက်မည်လား?\nပြန်ယူ၍ မရနိုင်ပါ။",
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
            sheet_name = products.get_plan_sheet_name(product)
            ws = sheets.get_sheet(sheet_name)
            headers = sheets.SHEET_SCHEMAS.get(sheet_name) or sheets.SHEET_SCHEMAS["zoom_plans"]
            row_idx = sheets._find_row(ws, "id", plan_id, headers)
            if row_idx:
                ws.delete_rows(row_idx)
                send_safe(bot, call.message.chat.id, f"✅ Plan <code>{esc(plan_id)}</code> ကို ဖျက်ပြီးပါပြီ။")
            else:
                bot.send_message(call.message.chat.id, "❌ Plan မတွေ့ပါ။")
        except Exception as e:
            bot.send_message(call.message.chat.id, f"❌ အမှား: {e}")
        _show_plans(bot, call.message.chat.id, product)

    # ── Edit Plan ─────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_edit_"))
    def cb_edit_plan(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        parts = call.data.replace("plan_edit_", "").split("_", 1)
        product, plan_id = parts[0], parts[1]
        bot.answer_callback_query(call.id)

        ws = sheets.get_sheet(products.get_plan_sheet_name(product))
        plans = sheets._sheet_to_dicts(ws)
        plan = next((p for p in plans if str(p.get("id")) == str(plan_id)), None)
        if not plan:
            bot.send_message(call.message.chat.id, "❌ Plan မတွေ့ပါ။")
            return

        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("✏️ အမည်ပြင်ရန်",   callback_data=f"plan_field_{product}_{plan_id}_name"),
            types.InlineKeyboardButton("💰 ဈေးနှုန်းပြင်ရန်",  callback_data=f"plan_field_{product}_{plan_id}_price"),
            types.InlineKeyboardButton("📅 ရက်ပြင်ရန်",      callback_data=f"plan_field_{product}_{plan_id}_days"),
            types.InlineKeyboardButton("🔄 ဖွင့်/ပိတ် ပြောင်းရန်", callback_data=f"plan_toggle_{product}_{plan_id}"),
            types.InlineKeyboardButton("⬅️ နောက်သို့",          callback_data=f"plans_{product}"),
        )
        price_val = int(float(str(plan.get("price") or 0).replace(",", "")))
        send_safe(
            bot,
            call.message.chat.id,
            "✏️ <b>Plan ပြင်ဆင်ရန်</b>\n"
            "<blockquote>"
            f"<b>အမည်:</b> {esc(plan.get('name'))}\n"
            f"<b>ရက်:</b> <code>{esc(plan.get('days'))} ရက်</code>\n"
            f"<b>ဈေး:</b> <code>{price_val:,} MMK</code>\n"
            f"<b>အခြေအနေ:</b> {esc(plan.get('status') or 'inactive')}"
            "</blockquote>",
            reply_markup=markup,
        )

    @bot.callback_query_handler(func=lambda c: c.data.startswith("plan_toggle_"))
    def cb_toggle_status(call: types.CallbackQuery):
        if not is_admin(call.from_user.id):
            return
        parts = call.data.replace("plan_toggle_", "").split("_", 1)
        product, plan_id = parts[0], parts[1]
        bot.answer_callback_query(call.id)
        sheet_name = products.get_plan_sheet_name(product)
        ws = sheets.get_sheet(sheet_name)
        headers = sheets.SHEET_SCHEMAS.get(sheet_name) or sheets.SHEET_SCHEMAS["zoom_plans"]
        plans = sheets._sheet_to_dicts(ws)
        plan = next((p for p in plans if str(p.get("id")) == str(plan_id)), None)
        if not plan:
            bot.send_message(call.message.chat.id, "❌ မတွေ့ပါ။")
            return
        new_status = "inactive" if str(plan.get("status", "")).lower() == "active" else "active"
        row_idx = sheets._find_row(ws, "id", plan_id, headers)
        col = headers.index("status") + 1
        ws.update_cell(row_idx, col, new_status)
        send_safe(bot, call.message.chat.id, f"✅ Plan အခြေအနေ → <b>{esc(new_status)}</b>")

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
        labels = {"name": "Plan အမည်အသစ်", "price": "ဈေးနှုန်းအသစ် (MMK ဂဏန်း)", "days": "ရက်အရေအတွက်"}
        bot.send_message(
            call.message.chat.id,
            f"ဤ Plan အတွက် {labels.get(field, field)} ကို ရိုက်ထည့်ပါ -",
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
        spec = products.get_product(product)
        title = spec.name if spec else product.title()
        send_safe(
            bot,
            call.message.chat.id,
            f"➕ <b>{esc(title)} Plan အသစ်ထည့်ရန်</b>\n\n<b>အဆင့် ၁/၄</b> — Plan အမည် ရိုက်ထည့်ပါ —",
            reply_markup=_cancel_kb(),
        )


def _cancel_kb():
    kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    kb.add("❌ ပယ်ဖျက်မည်")
    return kb
