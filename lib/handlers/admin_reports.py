"""
Admin Reports: Dashboard, Active Subs Summary, Daily/Weekly, CSV Export
Matches production: active subs by type, revenue, CSV download.
"""
import io
import csv
import telebot
from telebot import types
from datetime import datetime, timedelta
from lib import sheets, config, products
from lib.bot_helpers import esc, send_safe


def is_admin(uid): return uid == config.ADMIN_ID


def register(bot: telebot.TeleBot):

    @bot.callback_query_handler(func=lambda c: c.data == "admin_reports")
    def cb_reports_menu(call: types.CallbackQuery):
        if not is_admin(call.from_user.id): return
        bot.answer_callback_query(call.id)
        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("📊 လက်ရှိ Subscription များ",  callback_data="report_active_subs"),
            types.InlineKeyboardButton("📅 နေ့စဉ် အစီရင်ခံစာ",         callback_data="report_daily"),
            types.InlineKeyboardButton("📅 အပတ်စဉ် အစီရင်ခံစာ",        callback_data="report_weekly"),
            types.InlineKeyboardButton("📄 CSV ထုတ်ရန် (Active)",   callback_data="report_export_active"),
            types.InlineKeyboardButton("📄 CSV ထုတ်ရန် (All)",      callback_data="report_export_all"),
            types.InlineKeyboardButton("⬅️ Admin Panel",           callback_data="admin_panel"),
        )
        send_safe(
            bot,
            call.message.chat.id,
            "📈 <b>အစီရင်ခံစာများ (Reports)</b>\n\nကြည့်ရှုလိုသော အစီရင်ခံစာကို ရွေးချယ်ပါ —",
            reply_markup=markup,
        )

    # ── Active Subscriptions Report ───────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "report_active_subs")
    def cb_active_subs(call: types.CallbackQuery):
        if not is_admin(call.from_user.id): return
        bot.answer_callback_query(call.id, "စာရင်းပြုစုနေပါသည်...")

        subs = sheets._sheet_to_dicts(sheets.get_sheet("subscriptions"))
        today_mmt = sheets.now_mmt().date()

        active = []
        expired_count = 0
        for s in subs:
            exp_d = sheets.parse_sheet_date(s.get("expiry_date", ""))
            st_low = str(s.get("status", "")).lower()
            if st_low == "active" and (exp_d is None or exp_d >= today_mmt):
                active.append(s)
            else:
                expired_count += 1

        by_type = {}
        for s in active:
            pt = str(s.get("product_type","UNKNOWN")).upper()
            by_type[pt] = by_type.get(pt, 0) + 1

        total_users = len(sheets._sheet_to_dicts(sheets.get_sheet("users")))

        type_lines = []
        for pt, cnt in sorted(by_type.items()):
            emoji = products.get_product_icon(pt)
            type_lines.append(f"{emoji} <b>{esc(pt)}:</b> <code>{cnt}</code>")
        type_block = ("\n" + "\n".join(type_lines)) if type_lines else ""

        text = (
            "📊 <b>လက်ရှိ Subscription အစီရင်ခံစာ</b>\n"
            "<blockquote>"
            f"👥 <b>စုစုပေါင်းသုံးစွဲသူ:</b> <code>{total_users}</code>\n"
            f"✅ <b>သက်တမ်းရှိ:</b> <code>{len(active)}</code>\n"
            f"❌ <b>သက်တမ်းကုန်:</b> <code>{expired_count}</code>"
            f"{type_block}"
            "</blockquote>"
        )

        markup = types.InlineKeyboardMarkup(row_width=1)
        markup.add(
            types.InlineKeyboardButton("📄 CSV ထုတ်ရန် (Active)", callback_data="report_export_active"),
            types.InlineKeyboardButton("📄 CSV ထုတ်ရန် (All)",    callback_data="report_export_all"),
            types.InlineKeyboardButton("⬅️ နောက်သို့",               callback_data="admin_reports"),
        )
        send_safe(bot, call.message.chat.id, text, reply_markup=markup)

    # ── Daily Summary ─────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data == "report_daily")
    def cb_daily(call: types.CallbackQuery):
        if not is_admin(call.from_user.id): return
        bot.answer_callback_query(call.id, "တွက်ချက်နေပါသည်...")
        _send_period_report(bot, call.message.chat.id, days=1, label="နေ့စဉ်")

    @bot.callback_query_handler(func=lambda c: c.data == "report_weekly")
    def cb_weekly(call: types.CallbackQuery):
        if not is_admin(call.from_user.id): return
        bot.answer_callback_query(call.id, "တွက်ချက်နေပါသည်...")
        _send_period_report(bot, call.message.chat.id, days=7, label="အပတ်စဉ်")

    def _send_period_report(bot, chat_id, days, label):
        orders = sheets._sheet_to_dicts(sheets.get_sheet("orders"))
        offset = timedelta(seconds=getattr(sheets, '_clock_offset_seconds', 0))
        now = datetime.utcnow() + offset
        cutoff = now - timedelta(days=days)

        period_orders = []
        for o in orders:
            if str(o.get("status","")).lower() not in ("approved", "completed", "manual", "verified"):
                continue
            try:
                created = datetime.strptime(str(o.get("created_at",""))[:19], "%Y-%m-%d %H:%M:%S")
                if created >= cutoff:
                    period_orders.append(o)
            except Exception:
                pass

        total_revenue = sum(int(float(o.get("amount", 0) or 0)) for o in period_orders)
        by_product = {}
        for o in period_orders:
            pt = str(o.get("product_type","?")).upper()
            by_product[pt] = by_product.get(pt, 0) + 1

        prod_lines = "\n".join(
            f"• {products.get_product_icon(pt)} <b>{esc(pt)}:</b> <code>{cnt} ခု</code>"
            for pt, cnt in sorted(by_product.items())
        )
        prod_block = ("\n" + prod_lines) if prod_lines else ""

        text = (
            f"📅 <b>{esc(label)} အစီရင်ခံစာ</b> (<code>{now.strftime('%Y-%m-%d')}</code>)\n"
            "<blockquote>"
            f"🧾 <b>အော်ဒါ:</b> <code>{len(period_orders)} ခု</code>\n"
            f"💰 <b>ဝင်ငွေ:</b> <code>{total_revenue:,} MMK</code>"
            f"{prod_block}"
            "</blockquote>"
        )

        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("⬅️ အစီရင်ခံစာများ", callback_data="admin_reports"))
        send_safe(bot, chat_id, text, reply_markup=markup)

    # ── CSV Export ────────────────────────────────────────────────────────────

    @bot.callback_query_handler(func=lambda c: c.data in ("report_export_active", "report_export_all"))
    def cb_export_csv(call: types.CallbackQuery):
        if not is_admin(call.from_user.id): return
        include_expired = call.data == "report_export_all"
        bot.answer_callback_query(call.id, "CSV ဖိုင် ပြုလုပ်နေပါသည်...")

        subs = sheets._sheet_to_dicts(sheets.get_sheet("subscriptions"))
        users = {str(u.get("user_id")): u
                 for u in sheets._sheet_to_dicts(sheets.get_sheet("users"))}

        today_mmt = sheets.now_mmt().date()

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["ID", "Username", "User ID", "Product", "Plan", "Email/Key",
                         "Status", "Start Date", "Expiry Date", "Days Left"])

        for s in sorted(subs, key=lambda x: str(sheets.parse_sheet_date(x.get("expiry_date","")) or ""), reverse=True):
            status = str(s.get("status","")).lower()
            exp_d = sheets.parse_sheet_date(s.get("expiry_date",""))
            days_left = (exp_d - today_mmt).days if exp_d is not None else None
            if not include_expired and (status != "active" or (days_left is not None and days_left < 0)):
                continue

            user_id = str(s.get("user_id",""))
            u = users.get(user_id, {})
            username = f"@{u.get('username','')}" if u.get("username") else user_id

            if days_left is not None:
                days_label = f"{days_left}d" if days_left >= 0 else "EXPIRED"
            else:
                days_label = "?"

            writer.writerow([
                s.get("id",""), username, user_id,
                s.get("product_type",""), s.get("plan_name",""),
                s.get("key_or_link","") or s.get("email",""),
                status.upper(),
                str(s.get("created_at",""))[:10],
                exp_d.strftime("%Y-%m-%d") if exp_d else str(s.get("expiry_date",""))[:10],
                days_label,
            ])

        output.seek(0)
        file_bytes = io.BytesIO(output.getvalue().encode("utf-8-sig"))  # utf-8-sig = Excel-safe
        label = "all" if include_expired else "active"
        file_bytes.name = f"{label}_subscriptions_{today_mmt.strftime('%Y%m%d')}.csv"

        bot.send_document(
            call.message.chat.id, file_bytes,
            caption=f"📄 {'All' if include_expired else 'Active'} subscriptions export — {today_mmt.strftime('%Y-%m-%d')}",
        )
