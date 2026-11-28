"""
Message templates (Polite, neat Myanmar language + Telegram HTML card layout)
"""

from __future__ import annotations

from html import escape as _html_escape

from lib import products


def format_welcome_message() -> str:
    """Build the /start welcome message dynamically from enabled products."""
    services_overview = products.build_services_overview_html()
    return (
        "✦ <b>Khant's Premium Services မှ ကြိုဆိုပါသည်</b>\n\n"
        "ယုံကြည်စိတ်ချရပြီး မြန်ဆန်သော Digital Service များကို "
        "သင့်တင့်သော ဈေးနှုန်းဖြင့် ဝန်ဆောင်မှုပေးနေပါသည်။\n\n"
        "<blockquote>"
        "<b>✨ ရရှိနိုင်သော ဝန်ဆောင်မှုများ</b>\n"
        f"{services_overview}"
        "</blockquote>\n\n"
        "စတင်ဝယ်ယူရန် အောက်ပါခလုတ်များမှ ရွေးချယ်ပါ။"
    )


def get_category_text(product_type: str) -> str:
    """Build category selection prompt dynamically from product registry."""
    spec = products.get_product(product_type)
    if not spec:
        return f"📦 <b>{_html_escape(str(product_type))} Plan များ</b>\nမိမိအသုံးပြုလိုသော Plan ကို ရွေးချယ်ပါ —"
    return (
        f"<b>{_html_escape(spec.category_title)}</b>\n"
        f"{_html_escape(spec.category_subtitle)}"
    )


WELCOME_MESSAGE = format_welcome_message()

MAIN_MENU_TEXT = (
    "🏠 <b>ပင်မစာမျက်နှာ</b>\n"
    "မည်သည့်ဝန်ဆောင်မှုကို ရယူလိုပါသလဲ?"
)

BUY_MENU = (
    "🛒 <b>Plan များ ရွေးချယ်ရန်</b>\n"
    "ဝယ်ယူလိုသော အမျိုးအစားကို ရွေးချယ်ပါ —"
)

ZOOM_CATEGORY_TEXT = get_category_text("ZOOM")
CANVA_CATEGORY_TEXT = get_category_text("CANVA")

MAINTENANCE_MESSAGE = (
    "🛠️ <b>စနစ် ခေတ္တပြုပြင်မွမ်းမံနေပါသည်</b>\n\n"
    "<blockquote>"
    "လူကြီးမင်းတို့ ပိုမိုကောင်းမွန်စွာ အသုံးပြုနိုင်ရန် Bot စနစ်ကို ခေတ္တပြုပြင်နေပါသည်။\n"
    "မကြာမီ ပြန်လည်ဖွင့်လှစ်ပေးပါမည်။ ခေတ္တသည်းခံစောင့်ဆိုင်းပေးပါရန် မေတ္တာရပ်ခံအပ်ပါသည်။"
    "</blockquote>"
)

BLOCKED_USER_MESSAGE = (
    "⚠️ <b>အသုံးပြုခွင့် ယာယီပိတ်ထားပါသည်</b>\n"
    "အသေးစိတ်သိရှိလိုပါက Support ထံ ဆက်သွယ်မေးမြန်းနိုင်ပါသည်။"
)

PAYMENT_INSTRUCTIONS = """💳 <b>ငွေပေးချေမှု အကျဉ်းချုပ်</b>
<blockquote>📦 <b>Plan:</b> {plan_name}
💰 <b>ကျသင့်ငွေ:</b> <code>{amount}</code>
{email_line}</blockquote>

<b>ငွေလွှဲနိုင်သော နည်းလမ်းများ</b>
{payment_methods}

📸 <b>နောက်တစ်ဆင့်</b>
ဖော်ပြထားသော ငွေပမာဏအတိအကျ လွှဲပြီး ငွေလွှဲပြေစာ (Screenshot) ပေးပို့ပေးပါ။"""

ORDER_PENDING_MANUAL = """📋 <b>အော်ဒါ လက်ခံရရှိပါသည်</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📌 <b>အခြေအနေ:</b> စစ်ဆေးနေပါသည်</blockquote>

ငွေလွှဲပြေစာ (Screenshot) ကို လက်ခံရရှိပြီး စစ်ဆေးနေပါသည်။
အတည်ပြုပြီးသည်နှင့် အကြောင်းကြားပေးပါမည်။

<i>ပုံမှန်စစ်ဆေးချိန် — မိနစ်အနည်းငယ်မှ ၂၄ နာရီအတွင်း</i>"""

ORDER_VERIFIED_VPN = """✅ <b>ငွေပေးချေမှု အတည်ပြုပြီးပါပြီ</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📌 <b>အခြေအနေ:</b> အတည်ပြုပြီး</blockquote>

🔐 <b>သင်၏ VPN Access Key</b>
<code>{key}</code>

📅 <b>သက်တမ်းကုန်:</b> <code>{expiry}</code>
💾 <b>ဒေတာပမာဏ:</b> <code>{data_gb} GB</code>

<i>Key ကို Copy ကူးပြီး VPN App ထဲတွင် ထည့်သွင်းအသုံးပြုပါ။</i>"""

ORDER_VERIFIED_MANUAL = """✅ <b>ငွေပေးချေမှု အတည်ပြုပြီးပါပြီ</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📦 <b>ဝန်ဆောင်မှု:</b> {product}</blockquote>

{delivery_info}

ဝယ်ယူအားပေးမှုအတွက် ကျေးဇူးအထူးတင်ရှိပါသည်! 🎉"""

ORDER_APPROVED_NOTIFICATION = """✅ <b>အော်ဒါ အတည်ပြုပြီးပါပြီ!</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📌 <b>အခြေအနေ:</b> ✅ အတည်ပြုပြီး</blockquote>

ငွေပေးချေမှု စစ်ဆေးအတည်ပြုပြီးပါပြီ! 🎉
Account / ဝန်ဆောင်မှု အချက်အလက်ကို <b>မကြာမီ</b> ပေးပို့ပေးပါမည်။

<i>ခဏစောင့်ဆိုင်းပေးပါ...</i>"""

ORDER_DECLINED = """⚠️ <b>ငွေပေးချေမှု ပြန်လည်စစ်ဆေးရန် လိုအပ်ပါသည်</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📌 <b>အခြေအနေ:</b> အတည်မပြုနိုင်သေးပါ</blockquote>

သင်၏ ငွေလွှဲပြေစာကို ယခုအကြိမ် အတည်မပြုနိုင်သေးပါ။
ပြန်လည်စစ်ဆေးရန် သို့မဟုတ် အကူအညီလိုအပ်ပါက {support} သို့ ဆက်သွယ်ပေးပါ။"""

MY_SUBSCRIPTIONS_HEADER = "📦 <b>ကျွန်ုပ်၏ Subscription များ</b>"

NO_SUBSCRIPTIONS = """📦 <b>လက်ရှိ Plan မရှိသေးပါ</b>

လက်ရှိ အသုံးပြုနေသော Subscription မရှိသေးပါ။
Plan အသစ်များကို ကြည့်ရှုဝယ်ယူနိုင်ပါသည်။"""

SUPPORT_MESSAGE = """💬 <b>အကူအညီနှင့် ဆက်သွယ်ရန်</b>
<blockquote>အကူအညီ လိုအပ်ပါက အောက်ပါ Admin / Support ထံ ဆက်သွယ်နိုင်ပါသည် —

👤 {support_username}</blockquote>

<i>ပုံမှန်အားဖြင့် နာရီအနည်းငယ်အတွင်း ပြန်လည်ဖြေကြားပေးပါသည်။</i>"""

ADMIN_PANEL = "⚙️ <b>Admin ထိန်းချုပ်ခန်း</b>"

ORDER_NOTIFICATION = """🔔 <b>အော်ဒါအသစ် — ငွေလွှဲပြီး</b>
<blockquote>🆔 <b>Order:</b> <code>{order_id}</code>
👤 <b>ဝယ်သူ:</b> @{username} (<code>{user_id}</code>)
📦 <b>ပစ္စည်း:</b> {product} — {plan_name}
💰 <b>ပမာဏ:</b> <code>{amount} MMK</code>
💳 <b>နည်းလမ်း:</b> {method}{email_line}</blockquote>"""

EMAIL_REQUEST = """📧 <b>Email လိုအပ်ပါသည်</b>
<blockquote>📦 <b>Plan:</b> {plan_name}</blockquote>

ဤ Plan သည် Email ဖြင့် Invite ပေးပို့ရန် လိုအပ်ပါသည်။
သင်၏ Email လိပ်စာကို ရိုက်ထည့်ပေးပို့ပါ —

<i>ဥပမာ — yourname@gmail.com</i>"""

EMAIL_INVALID = "❌ Email ပုံစံ မမှန်ကန်ပါ။ ကျေးဇူးပြု၍ ပြန်လည်ရိုက်ထည့်ပေးပါ —"

ERROR_GENERIC = "⚠️ အမှားအယွင်း ဖြစ်ပေါ်နေပါသည်။ ထပ်မံကြိုးစားကြည့်ပါ သို့မဟုတ် Support ကို ဆက်သွယ်ပါ။"
ERROR_RATE_LIMIT = "⏳ ခေတ္တစောင့်ပြီးမှ ထပ်မံတောင်းဆိုပေးပါ။"
ERROR_INVALID_COUPON = "❌ ဤ Coupon Code သည် မှားယွင်းနေပါသည် သို့မဟုတ် သက်တမ်းကုန်ဆုံးသွားပါပြီ။"
ERROR_COUPON_CLAIMED = "❌ ဤ Coupon ကို အသုံးပြုပြီးသား ဖြစ်ပါသည်။"

MANUAL_ORDER_CREATED = """✨ <b>Subscription ဖွင့်ပေးပြီးပါပြီ</b>
<blockquote>🆔 <b>Order ID:</b> <code>{order_id}</code>
📦 <b>ဝန်ဆောင်မှု:</b> {product}
📄 <b>Plan:</b> {plan_name}
📅 <b>သက်တမ်းကုန်:</b> <code>{expiry}</code></blockquote>

သင်၏ Subscription ကို Admin မှ အောင်မြင်စွာ ဖွင့်လှစ်ပေးပြီးပါပြီ။ ✅"""

MANUAL_RENEWAL_REMINDER = """🔔 <b>[ADMIN] 42 ရက် သက်တမ်းတိုးရန် သတိပေးချက်</b>
<blockquote>👤 <b>ဝယ်သူ:</b> @{username} (<code>{user_id}</code>)
📦 <b>ပစ္စည်း:</b> {product} — {plan_name}
🆔 <b>Sub ID:</b> <code>{sub_id}</code>
📅 <b>သက်တမ်းကုန်:</b> <code>{expiry}</code>
⏳ <b>ကျန်ရက်:</b> <code>{days_left} ရက်</code></blockquote>

⚠️ <b>လုပ်ဆောင်ရန်:</b> Provider ဘက်တွင် ဤ Account ကို ကိုယ်တိုင် သက်တမ်းတိုးပေးပါ။"""

SUCCESS_COUPON_CLAIMED = """🎟️ <b>Coupon အသုံးပြုပြီးပါပြီ!</b>
<blockquote>📦 <b>ဝန်ဆောင်မှု:</b> {product}
📄 <b>Plan:</b> {plan_name}
📅 <b>သက်တမ်းကုန်:</b> <code>{expiry_date}</code></blockquote>

သင်၏ Subscription ကို စတင်အသုံးပြုနိုင်ပါပြီ! ✅"""

EXPIRY_REMINDER = """⏰ <b>သက်တမ်းတိုးရန် သတိပေးချက်</b>

မင်္ဂလာပါ 🙏
လူကြီးမင်း အသုံးပြုနေသော <b>{product}</b> ဝန်ဆောင်မှုသည် နောက် <b>{days} ရက်</b> အတွင်း သက်တမ်းကုန်ဆုံးပါမည်။

<blockquote>💡 ယခုပင် ကြိုတင်သက်တမ်းတိုးထားပါက လက်ရှိကျန်ရှိသော ရက်များ ဆုံးရှုံးမည်မဟုတ်ဘဲ ဆက်လက်ပေါင်းထည့်ပေးသွားပါမည်။</blockquote>"""

EXPIRY_REMINDER_3 = """⏰ <b>သက်တမ်းတိုးရန် ကြိုတင်သတိပေးချက် (၃ ရက်အလို)</b>

မင်္ဂလာပါ 🙏
လူကြီးမင်း အသုံးပြုနေသော <b>{product}</b> ({plan_name}) ဝန်ဆောင်မှုသည် နောက် <b>၃ ရက်</b> (<code>{expiry_date}</code>) တွင် သက်တမ်းကုန်ဆုံးပါမည်။

<blockquote>💡 ယခုပင် ကြိုတင်သက်တမ်းတိုးထားပါက လက်ရှိကျန်ရှိသော ရက်များ ဆုံးရှုံးမည်မဟုတ်ဘဲ ဆက်လက်ပေါင်းထည့်ပေးသွားပါမည်။</blockquote>"""

EXPIRY_REMINDER_2 = """⏰ <b>သက်တမ်းတိုးရန် သတိပေးချက် (၂ ရက်အလို)</b>

မင်္ဂလာပါ 🙏
လူကြီးမင်း၏ <b>{product}</b> ({plan_name}) ဝန်ဆောင်မှုသည် နောက် <b>၂ ရက်</b> (<code>{expiry_date}</code>) တွင် သက်တမ်းကုန်ဆုံးတော့မည် ဖြစ်ပါသည်။

<blockquote>💡 အဆင်ပြေချိန်တွင် ကြိုတင်သက်တမ်းတိုးနိုင်ပါပြီ။ ကျန်ရှိသော ရက်များကိုလည်း ဆက်လက်ပေါင်းထည့်ပေးသွားပါမည်။</blockquote>"""

EXPIRY_REMINDER_1 = """⏳ <b>သက်တမ်းတိုးရန် အရေးကြီးသတိပေးချက် (၁ ရက်အလို)</b>

မင်္ဂလာပါ 🙏
လူကြီးမင်း၏ <b>{product}</b> ({plan_name}) ဝန်ဆောင်မှုသည် <b>မနက်ဖြန်</b> (<code>{expiry_date}</code>) တွင် သက်တမ်းကုန်ဆုံးပါမည်။

<blockquote>💡 ဝန်ဆောင်မှု ပြတ်တောက်မှုမရှိစေရန် ယနေ့ပင် သက်တမ်းတိုးနိုင်ပါသည်။ ကျန်ရှိသည့် ရက်ကိုလည်း ဆက်လက်ပေါင်းထည့်ပေးပါမည်။</blockquote>"""

EXPIRY_REMINDER_0 = """🔔 <b>သက်တမ်းတိုးရန် အချိန်ရောက်ရှိပါပြီ</b>

မင်္ဂလာပါ 🙏
လူကြီးမင်း၏ <b>{product}</b> ({plan_name}) ဝန်ဆောင်မှုသည် <b>ယနေ့</b> (<code>{expiry_date}</code>) တွင် သက်တမ်းကုန်ဆုံးပါမည်။

<blockquote>🔄 ဝန်ဆောင်မှု ဆက်လက်အသုံးပြုနိုင်ရန် ယခုပင် အောက်ပါခလုတ်မှတစ်ဆင့် သက်တမ်းတိုးဝယ်ယူနိုင်ပါသည်။</blockquote>"""
