"""
Vercel Python entrypoint — Flask app routing all API requests.
  POST/GET /api/webhook  → Telegram bot webhook
  GET      /api/cron     → Daily cron job
  GET      /api/debug    → Diagnostics
"""
import os
import sys
import traceback
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from flask import Flask, request, jsonify
import telebot

app = Flask(__name__)

# ─── Webhook ──────────────────────────────────────────────────────────────────

@app.route("/api/webhook", methods=["GET", "POST"])
def webhook():
    if request.method == "GET":
        return jsonify({"status": "ok", "bot": "@maungkhantsbot running"})
    try:
        from api.webhook import get_bot
        update_dict = request.get_json(force=True, silent=True)
        if not isinstance(update_dict, dict) or "update_id" not in update_dict:
            return jsonify({"ok": True, "ignored": "no update_id"})
        update = telebot.types.Update.de_json(update_dict)
        if update:
            get_bot().process_new_updates([update])
        return jsonify({"ok": True})
    except Exception as e:
        err = traceback.format_exc()
        print(f"Webhook error: {err}")
        return jsonify({"ok": False, "error": str(e)}), 200  # 200 so Telegram doesn't retry


# ─── Cron ─────────────────────────────────────────────────────────────────────

@app.route("/api/cron", methods=["GET"])
def cron():
    from api.cron import run_cron, CRON_SECRET
    header_secret = request.headers.get("x-cron-secret", "").strip()
    auth_header = request.headers.get("Authorization", "").strip()
    bearer_secret = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
    if CRON_SECRET and CRON_SECRET not in (header_secret, bearer_secret):
        return jsonify({"error": "Unauthorized"}), 401
    return jsonify(run_cron())


# ─── Debug ────────────────────────────────────────────────────────────────────

@app.route("/api/debug", methods=["GET"])
def debug():
    result = {"version": "2026-11-28-future-proof"}

    # 1. Check raw env vars
    result["env_BOT_TOKEN"]    = "SET" if os.getenv("BOT_TOKEN") else "MISSING"
    result["env_ADMIN_ID"]     = "SET" if os.getenv("ADMIN_ID") else "MISSING"
    result["env_SPREADSHEET"]  = "SET" if os.getenv("GOOGLE_SPREADSHEET_ID") else "MISSING"
    result["env_SA_JSON"]      = "SET" if os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON_BASE64") else "MISSING"

    # 2. Check OCR & Drive readiness
    try:
        from lib import ocr
        result["ocr"] = ocr.health_check()
    except Exception as e:
        result["ocr_error"] = str(e)
    try:
        from lib import drive
        result["drive"] = drive.health_check()
    except Exception as e:
        result["drive_error"] = str(e)

    # 2. Load config
    try:
        from lib import config, products
        result["config"] = "OK"
        result["bot_mode"] = config.BOT_MODE
        result["enabled_products"] = [p.code for p in products.get_enabled_products()]
        result["bot_token_prefix"] = config.BOT_TOKEN[:8] + "..."
        result["admin_id"] = config.ADMIN_ID
    except Exception as e:
        result["config_error"] = str(e)
        result["config_trace"] = traceback.format_exc()
        return jsonify(result)

    # 3. Init bot
    try:
        from api.webhook import get_bot
        bot = get_bot()
        result["bot_init"] = "OK"
    except Exception as e:
        result["bot_init_error"] = str(e)
        result["bot_init_trace"] = traceback.format_exc()
        return jsonify(result)

    # 4. Test Telegram API
    try:
        me = bot.get_me()
        result["bot_username"] = me.username
        result["telegram_api"] = "OK"
    except Exception as e:
        result["telegram_error"] = str(e)

    # 5. Test Google Sheets
    try:
        from lib import sheets
        sheets.get_sheet("users")
        sheets.get_sheet("user_states")
        result["sheets"] = "OK"
        result["last_order_number"] = sheets.get_config("last_order_number", "0")
        result["pending_review_orders"] = len(sheets.get_pending_orders())
    except Exception as e:
        result["sheets_error"] = str(e)

    return jsonify(result)


# ─── Health check ─────────────────────────────────────────────────────────────

@app.route("/", methods=["GET"])
def index():
    return jsonify({"status": "ok"})


# ─── Test: send message directly ──────────────────────────────────────────────

@app.route("/api/test-message", methods=["GET"])
def test_message():
    try:
        from api.webhook import get_bot
        from lib import config
        bot = get_bot()
        bot.send_message(config.ADMIN_ID, "\u2705 Test from Vercel: bot.send_message() works!")
        return jsonify({"ok": True, "sent_to": config.ADMIN_ID})
    except Exception as e:
        return jsonify({"error": str(e), "trace": traceback.format_exc()})


# ─── Test: simulate a /start webhook update ───────────────────────────────────

@app.route("/api/test-update", methods=["GET"])
def test_update():
    try:
        from api.webhook import get_bot
        from lib import config
        bot = get_bot()
        fake_update = {
            "update_id": 999999,
            "message": {
                "message_id": 1,
                "from": {"id": config.ADMIN_ID, "is_bot": False, "first_name": "Admin", "username": "admin"},
                "chat": {"id": config.ADMIN_ID, "type": "private"},
                "date": 1700000000,
                "text": "/start"
            }
        }
        update = telebot.types.Update.de_json(fake_update)
        bot.process_new_updates([update])
        return jsonify({"ok": True, "message": "Processed /start — check Telegram"})
    except Exception as e:
        return jsonify({"error": str(e), "trace": traceback.format_exc()})


# ─── Receipt preview (browser) ────────────────────────────────────────────────

@app.route("/api/preview-receipt", methods=["GET"])
def preview_receipt():
    try:
        from lib.receipt import generate_receipt
        from lib import sheets
        from flask import Response
        png = generate_receipt(
            order_id="SUB-20260803-001",
            product="ZOOM",
            plan_name="Zoom Pro 30 Days",
            start_date="2026-08-03",
            expiry_date="2026-09-02",
            amount="5,000",
            username="sayarkhant0",
            issued_at=sheets.now_mmt(),
        )
        return Response(png, mimetype="image/png")
    except Exception as e:
        return jsonify({"error": str(e), "trace": traceback.format_exc()})


# Vercel Python runtime entry point
handler = app
