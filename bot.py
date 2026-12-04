import asyncio
import copy
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from pymongo import MongoClient

# Python 3.12+ / 3.14: Pyrogram import cheyyunnathinu munpe oru event loop undaakkanam.
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.errors import FloodWait, MessageNotModified, UserNotParticipant
from pyrogram.handlers import MessageHandler, EditedMessageHandler
from pyrogram.types import (
    ChatJoinRequest,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


# ---------------- CONFIG ----------------
def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Environment variable '{name}' set cheythittilla.")
    return value


API_ID = int(required("API_ID"))
API_HASH = required("API_HASH")

MAIN_BOT_TOKEN = required("MAIN_BOT_TOKEN")
FILE_BOT_TOKEN = required("FILE_BOT_TOKEN")  # default file bot (settings-il ninnu maattaam)

MONGO_URI = required("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "FcsonicBotDB")

DB_CHANNEL_ID = int(required("DB_CHANNEL_ID"))
REQ_CHANNEL_ID_ENV = os.getenv("REQ_CHANNEL_ID")
DEFAULT_REQ_CHANNEL_ID = int(REQ_CHANNEL_ID_ENV) if REQ_CHANNEL_ID_ENV else None

START_IMAGE = os.getenv("START_IMAGE", "img/startingimg.jpg")
MAIN_CHANNEL_URL = os.getenv("MAIN_CHANNEL_URL", "https://t.me/")
UPDATE_CHANNEL_URL = os.getenv("UPDATE_CHANNEL_URL", "https://t.me/")

ADMIN_IDS = {1841239906}
# ----------------------------------------


# ---------------- HEALTH SERVER ----------------
class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        pass


def start_health_server():
    port = int(os.getenv("PORT", "8000"))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"Health server listening on port {port}", flush=True)


# ---------------- DATABASE ----------------
mongo_client = MongoClient(MONGO_URI)
db = mongo_client[DB_NAME]
files_col = db["files"]
req_col = db["join_requests"]
settings_col = db["bot_settings"]
tokens_col = db["dl_tokens"]
del_col = db["auto_delete"]
batch_col = db["batches"]
search_pages_col = db["search_pages"]
users_col = db["bot_users"]

try:
    mongo_client.admin.command("ping")
    print("MongoDB connected successfully!", flush=True)
except Exception as e:
    print("MongoDB connection error:", e, flush=True)

try:
    tokens_col.create_index("created_at", expireAfterSeconds=3600)
    del_col.create_index("delete_at")
    search_pages_col.create_index("created_at", expireAfterSeconds=3600)
except Exception as e:
    print("Index error:", e, flush=True)


DEFAULT_SETTINGS = {
    "_id": "main_config",
    "start_text": (
        "👋 **Hey {user_name}!** 💙 **A SUPER-FAST FILE SEARCH BOT**\n"
        "**FILE-INTE PERU TYPE CHEYYUKA, FILE KITTUM**\n"
        "**ADD ME TO YOUR GROUP TO SEE MY FEATURES** ✨"
    ),
    "start_photo": START_IMAGE,
    "start_buttons": [],
    "use_default_start_buttons": True,
    # Search list
    "search_header": "🔎 **{query}** — {count} result(s)",
    "search_btn": "[{size}] {name}",
    "search_limit": 10,
    "next_page_btn": "➡️ Next Page",
    "prev_page_btn": "⬅️ Previous Page",
    "movie_not_found_msg": "😕 ഫയൽ കിട്ടിയില്ല. സ്പെല്ലിംഗ് ഒന്ന് ചെക്ക് ചെയ്യൂ.",
    "movie_not_found_buttons": [],
    # Request
    "request_enabled": bool(DEFAULT_REQ_CHANNEL_ID),
    "request_channels": (
        [{"link": UPDATE_CHANNEL_URL, "chat_id": DEFAULT_REQ_CHANNEL_ID}]
        if DEFAULT_REQ_CHANNEL_ID
        else []
    ),
    "request_msg": "⚠️ Movie/File ലഭിക്കാൻ താഴെ കാണുന്ന ചാനലിൽ **Request** അയക്കുക, എന്നിട്ട് **Try Again** ക്ലിക്ക് ചെയ്യുക.",
    "req_btn_text": "📩 Request Channel",
    # Join
    "join_enabled": False,
    "join_channels": [],
    "join_msg": "⚠️ Movie/File ലഭിക്കാൻ താഴെ കാണുന്ന ചാനലിൽ **Join** ചെയ്യുക (Join ചെയ്താൽ മാത്രമേ മൂവി കിട്ടൂ), എന്നിട്ട് **Try Again** ക്ലിക്ക് ചെയ്യുക.",
    "join_btn_text": "➕ Join Channel",
    "retry_btn_text": "🔄 Try Again",
    # Get file
    "get_file_msg": "✅ Verification പൂർത്തിയായി! ഫയൽ എടുക്കാൻ താഴെയുള്ള ബട്ടൺ ക്ലിക്ക് ചെയ്യുക:\n\n**{file_name}**",
    "get_file_btn": "⬇️ Get The File",
    # Caption and extra URL buttons shown under each delivered file
    "file_caption": "🎬 **{file_name}**",
    "file_buttons": [],
    # Auto delete (minutes, 0 = OFF)
    "file_del_min": 10,
    "search_del_min": 5,
    "get_del_min": 5,
    "file_warn_msg": "⚠️ ഈ ഫയൽ **{time} മിനിറ്റിനുള്ളിൽ** ഡിലീറ്റ് ആകും (Copyright കാരണം). വേഗം Save / Forward ചെയ്യൂ!",
    "file_deleted_msg": "🗑️ Copyright കാരണം ഫയൽ ഡിലീറ്റ് ചെയ്തു. വീണ്ടും വേണമെങ്കിൽ സെർച്ച് ചെയ്യൂ.",
    # File bot (None = ENV token)
    "file_bot_token": None,
}

# field -> (label, back menu, hint)
TEXT_FIELDS = {
    "start_text": ("Start Msg", "main", "`{user_name}` = user-inte peru.\n"),
    "search_header": ("Search List Msg", "search", "`{query}` = search cheytha vaakku, `{count}` = ennam.\n"),
    "search_btn": ("Search List Button", "search", "`{size}` = file size, `{name}` = file name.\n"),
    "next_page_btn": ("Next Page Button", "search", ""),
    "prev_page_btn": ("Previous Page Button", "search", ""),
    "movie_not_found_msg": ("Movie Not Found Msg", "search", ""),
    "request_msg": ("Request Msg", "req", ""),
    "req_btn_text": ("Request Button", "req", ""),
    "join_msg": ("Join Msg", "join", ""),
    "join_btn_text": ("Join Button", "join", ""),
    "retry_btn_text": ("Try Again Button", "join", ""),
    "get_file_msg": ("Get File Msg", "get", "`{file_name}` = file-inte peru.\n"),
    "get_file_btn": ("Get File Button", "get", ""),
    "file_caption": ("Delivered File Caption", "get", "`{file_name}` = movie/file name, `{user_name}` = user's first name, `{username}` = Telegram username. ഇവ ഉപയോഗിച്ച് caption തയ്യാറാക്കാം.\n"),
    "file_warn_msg": ("File Warning Msg", "ad", "`{time}` = minute.\n"),
    "file_deleted_msg": ("File Deleted Msg", "ad", ""),
}

# field -> (label, back menu, min, max, is_minutes)
NUM_FIELDS = {
    "file_del_min": ("File Auto Delete", "ad", 0, 1440, True),
    "search_del_min": ("Search List Auto Delete", "search", 0, 1440, True),
    "get_del_min": ("Get File Msg Auto Delete", "get", 0, 1440, True),
}


def get_settings() -> dict:
    doc = settings_col.find_one({"_id": "main_config"})
    if not doc:
        settings_col.insert_one(copy.deepcopy(DEFAULT_SETTINGS))
        return copy.deepcopy(DEFAULT_SETTINGS)
    merged = copy.deepcopy(DEFAULT_SETTINGS)
    merged.update(doc)
    return merged


def save_settings(updates: dict):
    settings_col.update_one({"_id": "main_config"}, {"$set": updates}, upsert=True)


def as_int(v, default=0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def human_size(size_bytes) -> str:
    mb = (size_bytes or 0) / (1024 * 1024)
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    return f"{mb:.1f} MB"


# ---------------- CLIENTS ----------------
main_bot = Client(
    "MainSearchBot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=MAIN_BOT_TOKEN,
)

file_bot = None            # start_file_bot() set cheyyum
file_bot_username = None

_cached_main_username = None
ADMIN_STATES = {}
_worker_task = None


async def get_main_bot_username() -> str:
    global _cached_main_username
    if not _cached_main_username:
        me = await main_bot.get_me()
        _cached_main_username = me.username
    return _cached_main_username


async def safe_edit(msg, text, kb=None):
    try:
        await msg.edit_text(text, reply_markup=kb)
    except MessageNotModified:
        pass


# ---------------- AUTO DELETE ----------------
def schedule_delete(bot: str, chat_id: int, msg_ids, minutes, notice: dict = None):
    minutes = as_int(minutes)
    if minutes <= 0 or not msg_ids:
        return
    job = {
        "bot": bot,
        "chat_id": int(chat_id),
        "msg_ids": [int(m) for m in msg_ids],
        "delete_at": datetime.now(timezone.utc) + timedelta(minutes=minutes),
    }
    if notice:
        job["notice"] = notice
    try:
        del_col.insert_one(job)
    except Exception as e:
        print(f"[AUTO DELETE SAVE ERROR] {e}", flush=True)


async def auto_delete_worker():
    while True:
        try:
            now = datetime.now(timezone.utc)
            jobs = list(del_col.find({"delete_at": {"$lte": now}}).limit(50))
            for job in jobs:
                client = main_bot if job.get("bot") == "main" else file_bot
                if client is None:
                    del_col.delete_one({"_id": job["_id"]})
                    continue
                try:
                    await client.delete_messages(job["chat_id"], job["msg_ids"])
                except Exception as e:
                    print(f"[AUTO DELETE ERROR] {job['chat_id']}: {e}", flush=True)

                notice = job.get("notice")
                if notice and notice.get("text"):
                    try:
                        if notice.get("msg_id"):
                            await client.edit_message_text(job["chat_id"], notice["msg_id"], notice["text"])
                        else:
                            await client.send_message(job["chat_id"], notice["text"])
                    except Exception:
                        try:
                            await client.send_message(job["chat_id"], notice["text"])
                        except Exception as e2:
                            print(f"[AUTO DELETE NOTICE ERROR] {e2}", flush=True)

                del_col.delete_one({"_id": job["_id"]})
        except Exception as e:
            print(f"[AUTO DELETE WORKER ERROR] {e}", flush=True)
        await asyncio.sleep(15)


# ---------------- SETTINGS UI ----------------
def onoff(v) -> str:
    return "ON ✅" if v else "OFF ❌"


def mins(v) -> str:
    v = as_int(v)
    return f"{v} min" if v > 0 else "OFF ❌"


def main_text(cfg: dict) -> str:
    st_msg = cfg.get("start_text") or ""
    st_preview = st_msg if len(st_msg) <= 120 else st_msg[:120] + "..."
    btns = cfg.get("start_buttons", [])
    btn_lbl = f"{len(btns)} Extra" if btns else ("Default" if cfg.get("use_default_start_buttons", True) else "None")
    return (
        "⚙️ **Bot Settings Panel**\n\n"
        f"📝 **Start Msg:** {st_preview}\n"
        f"🖼️ **Start Photo:** `{'Set ✅' if cfg.get('start_photo') else 'None ❌'}`\n"
        f"🔘 **Start Buttons:** `{btn_lbl}`\n"
        f"📩 **Request:** `{onoff(cfg.get('request_enabled'))}` ({len(cfg.get('request_channels', []))} ch)\n"
        f"➕ **Join:** `{onoff(cfg.get('join_enabled'))}` ({len(cfg.get('join_channels', []))} ch)\n"
        f"⏱️ **Auto Delete:** File `{mins(cfg.get('file_del_min'))}` | "
        f"List `{mins(cfg.get('search_del_min'))}` | Get File `{mins(cfg.get('get_del_min'))}`\n"
        f"🤖 **File Bot:** @{file_bot_username or '-'}"
    )


def main_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Start Msg", callback_data="st_edit:start_text"),
            InlineKeyboardButton("🖼️ Start Photo", callback_data="st_photo"),
        ],
        [
            InlineKeyboardButton("🔘 Start Buttons", callback_data="st_menu:btns"),
            InlineKeyboardButton("🔎 Search List", callback_data="st_menu:search"),
        ],
        [
            InlineKeyboardButton(f"📩 Request ({onoff(cfg.get('request_enabled'))})", callback_data="st_menu:req"),
            InlineKeyboardButton(f"➕ Join ({onoff(cfg.get('join_enabled'))})", callback_data="st_menu:join"),
        ],
        [
            InlineKeyboardButton("🎟️ Get File", callback_data="st_menu:get"),
            InlineKeyboardButton("⏱️ Auto Delete", callback_data="st_menu:ad"),
        ],
        [
            InlineKeyboardButton("🤖 File Bot", callback_data="st_menu:fb"),
            InlineKeyboardButton("🔗 Batch Link", callback_data="st_batch"),
        ],
        [InlineKeyboardButton("📢 Send Message to Users", callback_data="st_broadcast")],
        [InlineKeyboardButton("📊 About / Bot Stats", callback_data="st_about")],
        [InlineKeyboardButton("❌ Close", callback_data="st_close")],
    ])


def search_text(cfg: dict) -> str:
    return (
        "🔎 **Search List Settings**\n\n"
        f"💬 **List Msg:** {cfg.get('search_header')}\n"
        f"🔘 **Button Format:** `{cfg.get('search_btn')}`\n"
        f"🔢 **Results Per Page:** `10`\n"
        f"➡️ **Next Button:** `{cfg.get('next_page_btn')}`\n"
        f"⬅️ **Previous Button:** `{cfg.get('prev_page_btn')}`\n"
        f"😕 **Not Found Msg:** {cfg.get('movie_not_found_msg')}\n"
        f"🔗 **Not Found Buttons:** `{len(cfg.get('movie_not_found_buttons', []) or [])}`\n"
        f"⏱️ **Auto Delete:** `{mins(cfg.get('search_del_min'))}`"
    )


def search_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ List Msg", callback_data="st_edit:search_header"),
            InlineKeyboardButton("🔘 Button Format", callback_data="st_edit:search_btn"),
        ],
        [
            InlineKeyboardButton("➡️ Next Button", callback_data="st_edit:next_page_btn"),
            InlineKeyboardButton("⬅️ Previous Button", callback_data="st_edit:prev_page_btn"),
        ],
        [InlineKeyboardButton("😕 Not Found Msg", callback_data="st_edit:movie_not_found_msg")],
        [InlineKeyboardButton("🔗 Not Found Buttons", callback_data="st_nf_buttons")],
        [InlineKeyboardButton(f"⏱️ Delete: {mins(cfg.get('search_del_min'))}", callback_data="st_num:search_del_min")],
        [InlineKeyboardButton("⬅️ Back", callback_data="st_back")],
    ])


def not_found_buttons_text(cfg: dict) -> str:
    buttons = cfg.get("movie_not_found_buttons", []) or []
    if not buttons:
        return "🔗 **Movie Not Found Buttons**\n\nഇപ്പോൾ ബട്ടണുകൾ ഒന്നുമില്ല. Add Button അമർത്തി ചേർക്കാം.\nFormat: `Button Name | https://example.com`"
    lines = ["🔗 **Movie Not Found Buttons**\n"]
    for i, b in enumerate(buttons, 1):
        lines.append(f"{i}. **{b.get('text', 'Button')}** — `{b.get('url', '')}`")
    return "\n".join(lines)

def not_found_buttons_kb(cfg: dict) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("➕ Add Button", callback_data="st_nf_btn_add")]]
    for i, b in enumerate(cfg.get("movie_not_found_buttons", []) or []):
        rows.append([
            InlineKeyboardButton(f"✏️ Edit: {b.get('text', 'Button')[:20]}", callback_data=f"st_nf_btn_edit:{i}"),
            InlineKeyboardButton("🗑️ Remove", callback_data=f"st_nf_btn_del:{i}"),
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_menu:search")])
    return InlineKeyboardMarkup(rows)

def not_found_markup(cfg: dict):
    rows, row = [], []
    for b in cfg.get("movie_not_found_buttons", []) or []:
        label, url = str(b.get("text") or "Link")[:64], str(b.get("url") or "")
        if label and url.startswith(("http://", "https://", "tg://")):
            row.append(InlineKeyboardButton(label, url=url))
            if len(row) == 2:
                rows.append(row)
                row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows) if rows else None

def record_user(user):
    if not user:
        return
    users_col.update_one(
        {"_id": int(user.id)},
        {"$set": {"first_name": getattr(user, "first_name", None),
                  "username": getattr(user, "username", None),
                  "last_seen": datetime.now(timezone.utc)}},
        upsert=True,
    )

def about_text() -> str:
    try:
        file_count = files_col.count_documents({})
        user_count = users_col.count_documents({})
        return ("📊 **Bot About / Statistics**\n\n"
                f"📁 **Saved Files:** `{file_count:,}`\n"
                f"👥 **Users:** `{user_count:,}`")
    except Exception as e:
        print(f"[ABOUT STATS ERROR] {e}", flush=True)
        return "📊 **Bot About / Statistics**\n\nStats ഇപ്പോൾ ലഭ്യമല്ല. MongoDB connection പരിശോധിക്കുക."


def req_text(cfg: dict) -> str:
    return (
        "📩 **Request Settings**\n\n"
        f"**Status:** `{onoff(cfg.get('request_enabled'))}`\n"
        f"🔘 **Button:** `{cfg.get('req_btn_text')}`\n"
        f"💬 **Msg:** {cfg.get('request_msg')}"
    )


def req_kb(cfg: dict) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(f"Request: {onoff(cfg.get('request_enabled'))}", callback_data="st_req_toggle"),
            InlineKeyboardButton("➕ Add Req Ch", callback_data="st_req_add"),
        ],
        [
            InlineKeyboardButton("✏️ Request Msg", callback_data="st_edit:request_msg"),
            InlineKeyboardButton("🔘 Request Button", callback_data="st_edit:req_btn_text"),
        ],
    ]
    for i, ch in enumerate(cfg.get("request_channels", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Del Req #{i + 1} ({ch.get('chat_id')})", callback_data=f"st_req_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def join_text(cfg: dict) -> str:
    return (
        "➕ **Join Settings**\n\n"
        f"**Status:** `{onoff(cfg.get('join_enabled'))}`\n"
        f"🔘 **Join Button:** `{cfg.get('join_btn_text')}`\n"
        f"🔄 **Try Again Button:** `{cfg.get('retry_btn_text')}`\n"
        f"💬 **Msg:** {cfg.get('join_msg')}"
    )


def join_kb(cfg: dict) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(f"Join: {onoff(cfg.get('join_enabled'))}", callback_data="st_join_toggle"),
            InlineKeyboardButton("➕ Add Join Ch", callback_data="st_join_add"),
        ],
        [
            InlineKeyboardButton("✏️ Join Msg", callback_data="st_edit:join_msg"),
            InlineKeyboardButton("🔘 Join Button", callback_data="st_edit:join_btn_text"),
        ],
        [InlineKeyboardButton("🔄 Try Again Button", callback_data="st_edit:retry_btn_text")],
    ]
    for i, ch in enumerate(cfg.get("join_channels", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Del Join #{i + 1} ({ch.get('chat_id')})", callback_data=f"st_join_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def get_text(cfg: dict) -> str:
    return (
        "🎟️ **Get File Settings**\n\n"
        f"🔘 **Get Link Button:** `{cfg.get('get_file_btn')}`\n"
        f"📝 **Delivered File Caption:** {cfg.get('file_caption', DEFAULT_SETTINGS['file_caption'])}\n"
        f"🔗 **Extra File Buttons:** `{len(cfg.get('file_buttons', []))}`\n"
        f"⏱️ **Auto Delete:** `{mins(cfg.get('get_del_min'))}`\n"
        f"💬 **Get Link Msg:** {cfg.get('get_file_msg')}"
    )


def get_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Get File Msg", callback_data="st_edit:get_file_msg"),
            InlineKeyboardButton("🔘 Get Link Button", callback_data="st_edit:get_file_btn"),
        ],
        [InlineKeyboardButton("📝 File Caption", callback_data="st_edit:file_caption"),
         InlineKeyboardButton("🔗 Extra File Buttons", callback_data="st_file_buttons")],
        [InlineKeyboardButton(f"⏱️ Delete: {mins(cfg.get('get_del_min'))}", callback_data="st_num:get_del_min")],
        [InlineKeyboardButton("⬅️ Back", callback_data="st_back")],
    ])


def file_buttons_text(cfg: dict) -> str:
    buttons = cfg.get("file_buttons", []) or []
    if not buttons:
        return (
            "🔗 **Delivered File Extra Buttons**\n\n"
            "ഇപ്പോൾ ഫയലിന്റെ അടിയിൽ കാണിക്കുന്ന Extra Buttons ഒന്നുമില്ല.\n"
            "പുതിയത് ചേർക്കാൻ **➕ Add Button** അമർത്തുക.\n\n"
            "Format: `Button Name | https://example.com`"
        )
    lines = ["🔗 **Delivered File Extra Buttons**\n"]
    for i, button in enumerate(buttons, 1):
        lines.append(f"{i}. **{button.get('text', 'Button')}** — `{button.get('url', '')}`")
    return "\n".join(lines)


def file_buttons_kb(cfg: dict) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton("➕ Add Button", callback_data="st_file_btn_add")]]
    for i, button in enumerate(cfg.get("file_buttons", []) or []):
        rows.append([
            InlineKeyboardButton(f"✏️ Edit: {button.get('text', 'Button')[:20]}", callback_data=f"st_file_btn_edit:{i}"),
            InlineKeyboardButton("🗑️ Remove", callback_data=f"st_file_btn_del:{i}"),
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_menu:get")])
    return InlineKeyboardMarkup(rows)


def ad_text(cfg: dict) -> str:
    return (
        "⏱️ **Auto Delete Settings** (`0` = OFF)\n\n"
        f"📁 **File:** `{mins(cfg.get('file_del_min'))}`\n"
        f"🔎 **Search List:** `{mins(cfg.get('search_del_min'))}`\n"
        f"🎟️ **Get File Msg:** `{mins(cfg.get('get_del_min'))}`\n\n"
        f"⚠️ **Warning Msg:** {cfg.get('file_warn_msg')}\n\n"
        f"🗑️ **Deleted Msg:** {cfg.get('file_deleted_msg')}"
    )


def ad_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"📁 File: {mins(cfg.get('file_del_min'))}", callback_data="st_num:file_del_min"),
            InlineKeyboardButton(f"🔎 List: {mins(cfg.get('search_del_min'))}", callback_data="st_num:search_del_min"),
        ],
        [InlineKeyboardButton(f"🎟️ Get File: {mins(cfg.get('get_del_min'))}", callback_data="st_num:get_del_min")],
        [
            InlineKeyboardButton("✏️ Warning Msg", callback_data="st_edit:file_warn_msg"),
            InlineKeyboardButton("✏️ Deleted Msg", callback_data="st_edit:file_deleted_msg"),
        ],
        [InlineKeyboardButton("⬅️ Back", callback_data="st_back")],
    ])


def fb_text(cfg: dict) -> str:
    src = "Settings" if cfg.get("file_bot_token") else "ENV (FILE_BOT_TOKEN)"
    return (
        "🤖 **File Bot Settings**\n\n"
        f"**നിലവിലെ File Bot:** @{file_bot_username or '-'}\n"
        f"**Token from:** `{src}`\n\n"
        "Copyright കാരണം bot പോയാൽ BotFather-ൽ പുതിയ bot ഉണ്ടാക്കി **🔄 Change File Bot** ഞെക്കി token അയക്കുക.\n"
        "⚠️ പുതിയ bot-നെ **DB Channel-ൽ Admin** ആക്കാൻ മറക്കരുത്."
    )


def fb_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔄 Change File Bot", callback_data="st_fb_change")],
        [InlineKeyboardButton("♻️ Reset to ENV Bot", callback_data="st_fb_reset")],
        [InlineKeyboardButton("⬅️ Back", callback_data="st_back")],
    ])


def start_buttons_text(cfg: dict) -> str:
    btns = cfg.get("start_buttons", [])
    if not btns:
        mode = "Default buttons" if cfg.get("use_default_start_buttons", True) else "No custom buttons"
        return (
            f"🔘 **Start Buttons**\n\n"
            f"നിലവിൽ Extra buttons ഒന്നും ഇല്ല ({mode}).\n"
            "പുതിയ ബട്ടൺ ചേർക്കാൻ **➕ Add Button** ഞെക്കുക."
        )
    lines = ["🔘 **Start Buttons**\n\n**നിലവിലുള്ള ബട്ടണുകൾ:**"]
    for idx, b in enumerate(btns, start=1):
        lines.append(f"{idx}. **{b.get('text')}** — `{b.get('url')}`")
    return "\n".join(lines)


def start_buttons_kb(cfg: dict) -> InlineKeyboardMarkup:
    rows = [[
        InlineKeyboardButton("➕ Add Button", callback_data="st_btn_add"),
        InlineKeyboardButton("🔄 Reset Default", callback_data="st_btn_default"),
    ]]
    for i, b in enumerate(cfg.get("start_buttons", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Remove: {b.get('text', 'Button')[:25]}", callback_data=f"st_btn_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def batch_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("💾 Save", callback_data="st_batch_save"),
        InlineKeyboardButton("❌ Cancel", callback_data="st_batch_cancel"),
    ]])


PAGE_SIZE = 10


def make_page_markup(token: str, page: int, total: int, cfg: dict):
    rows = []
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(
            (cfg.get("prev_page_btn") or DEFAULT_SETTINGS["prev_page_btn"])[:64],
            callback_data=f"page:{token}:{page - 1}",
        ))
    if (page + 1) * PAGE_SIZE < total:
        nav.append(InlineKeyboardButton(
            (cfg.get("next_page_btn") or DEFAULT_SETTINGS["next_page_btn"])[:64],
            callback_data=f"page:{token}:{page + 1}",
        ))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(rows) if rows else None


def make_file_rows(items, main_user: str, cfg: dict):
    btn_tpl = cfg.get("search_btn") or DEFAULT_SETTINGS["search_btn"]
    rows = []
    for item in items:
        file_uid = item.get("file_unique_id")
        if not file_uid:
            continue
        name = item.get("title") or item.get("file_name") or "File"
        label = btn_tpl.replace("{size}", human_size(item.get("file_size"))).replace("{name}", name)
        rows.append([InlineKeyboardButton(
            label[:64], url=f"https://t.me/{main_user}?start=file_{file_uid}"
        )])
    return rows


async def create_listing_session(owner_id: int, chat_id: int, kind: str, query: str = "", batch_key: str = "") -> str:
    token = secrets.token_urlsafe(6)
    search_pages_col.insert_one({
        "_id": token,
        "owner_id": int(owner_id),
        "chat_id": int(chat_id),
        "kind": kind,
        "query": query,
        "batch_key": batch_key,
        "page": 0,
        "created_at": datetime.now(timezone.utc),
    })
    return token


async def render_listing_page(token: str, page: int, main_user: str):
    session = search_pages_col.find_one({"_id": token})
    if not session:
        return None, None, 0
    cfg = get_settings()
    page = max(0, int(page))
    if session.get("kind") == "batch":
        batch = batch_col.find_one({"_id": session.get("batch_key")})
        all_items = (batch or {}).get("items") or []
        total = len(all_items)
        query_label = (batch or {}).get("title") or "Batch Link"
    else:
        words = [re.escape(w) for w in (session.get("query") or "").split() if w]
        pattern = ".*".join(words)
        query_filter = {"title": {"$regex": pattern, "$options": "i"}}
        total = files_col.count_documents(query_filter)
        query_label = session.get("query") or "Search"

    max_page = max(0, (total - 1) // PAGE_SIZE)
    page = min(page, max_page)
    if page != int(session.get("page", 0)):
        search_pages_col.update_one({"_id": token}, {"$set": {"page": page}})

    if session.get("kind") == "batch":
        page_items = all_items[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        enriched = []
        for item in page_items:
            file_uid = item.get("file_unique_id")
            indexed = None
            if not file_uid:
                indexed = files_col.find_one({"chat_id": item.get("chat_id"), "msg_id": item.get("msg_id")})
                file_uid = (indexed or {}).get("file_unique_id")
            if file_uid:
                doc = files_col.find_one({"file_unique_id": file_uid}) or indexed or {}
                enriched.append({**item, **doc, "file_unique_id": file_uid})
    else:
        enriched = list(files_col.find(query_filter).sort("title", 1).skip(page * PAGE_SIZE).limit(PAGE_SIZE))
    rows = make_file_rows(enriched, main_user, cfg)
    if not rows:
        return None, None, total
    header = (cfg.get("search_header") or DEFAULT_SETTINGS["search_header"])
    header = header.replace("{query}", str(query_label)).replace("{count}", str(total))
    header += f"\n\n📄 Page {page + 1}/{max_page + 1}"
    markup_rows = list(rows)
    nav_markup = make_page_markup(token, page, total, cfg)
    if nav_markup:
        markup_rows.extend(nav_markup.inline_keyboard)
    return header, InlineKeyboardMarkup(markup_rows), total


def menu_view(name: str, cfg: dict):
    views = {
        "search": (search_text, search_kb),
        "req": (req_text, req_kb),
        "join": (join_text, join_kb),
        "get": (get_text, get_kb),
        "ad": (ad_text, ad_kb),
        "fb": (fb_text, fb_kb),
        "btns": (start_buttons_text, start_buttons_kb),
    }
    t, k = views.get(name, (main_text, main_kb))
    return t(cfg), k(cfg)


# ---------------- JOIN REQUEST & ACCESS CHECK ----------------
@main_bot.on_chat_join_request()
async def handle_join_request(client, join_request: ChatJoinRequest):
    if not join_request.from_user or not join_request.chat:
        return
    user_id = int(join_request.from_user.id)
    chat_id = int(join_request.chat.id)
    print(f"[JOIN REQUEST] user_id={user_id}, chat_id={chat_id}", flush=True)
    req_col.update_one(
        {"user_id": user_id, "chat_id": chat_id},
        {"$set": {"user_id": user_id, "chat_id": chat_id, "status": "requested"}},
        upsert=True,
    )


async def is_channel_member(cid: int, uid: int):
    """Return True/False for known membership, None when Telegram cannot verify it.

    getChatMember is reliable for other users only when this bot is an admin in
    the target channel. Treat API/permission failures as UNKNOWN, not as LEFT;
    otherwise already-joined users get a false Join/Request wall.
    """
    try:
        member = await main_bot.get_chat_member(int(cid), int(uid))
    except UserNotParticipant:
        return False
    except Exception as e:
        print(
            f"[MEMBER CHECK UNKNOWN] chat={cid}, user={uid}: {type(e).__name__}: {e}. "
            "Ensure MAIN BOT is admin in this channel.",
            flush=True,
        )
        return None

    status = getattr(member, "status", None)
    status = getattr(status, "value", status)
    status = str(status).lower() if status is not None else ""

    if status in {"owner", "creator", "administrator", "admin", "member"}:
        return True
    if status == "restricted":
        return bool(getattr(member, "is_member", False))
    # LEFT / BANNED and any other explicit non-member status.
    return False


async def main_bot_is_channel_admin(cid: int) -> bool:
    """Check whether the main bot has the admin rights needed for membership checks."""
    try:
        me = await main_bot.get_me()
        member = await main_bot.get_chat_member(int(cid), int(me.id))
        status = getattr(member, "status", None)
        status = getattr(status, "value", status)
        return str(status).lower() in {"owner", "creator", "administrator", "admin"}
    except Exception as e:
        print(f"[CHANNEL ADMIN CHECK ERROR] chat={cid}: {e}", flush=True)
        return False


async def check_access(user_id: int, kind: str, key: str):
    """Returns: (is_allowed, prompt_message, buttons_rows). kind = 'f' (file) / 'b' (batch)."""
    cfg = get_settings()
    uid = int(user_id)

    # Bot admins must never be stopped by force-join/request verification.
    if uid in ADMIN_IDS:
        return True, "", []

    buttons, messages = [], []

    req_btn = (cfg.get("req_btn_text") or "").strip() or DEFAULT_SETTINGS["req_btn_text"]
    join_btn = (cfg.get("join_btn_text") or "").strip() or DEFAULT_SETTINGS["join_btn_text"]
    retry_btn = (cfg.get("retry_btn_text") or "").strip() or DEFAULT_SETTINGS["retry_btn_text"]

    if cfg.get("request_enabled"):
        need = False
        for ch in cfg.get("request_channels") or []:
            raw_cid, link = ch.get("chat_id"), (ch.get("link") or "").strip()
            if raw_cid is None or not link:
                continue
            cid = int(raw_cid)
            # A pending join request is enough: do not show Request button again.
            # Also check actual membership so already-joined users pass even if
            # their old request record is missing from MongoDB.
            membership = await is_channel_member(cid, uid)
            request_doc = req_col.find_one({"user_id": uid, "chat_id": cid})
            has_requested = bool(
                request_doc and request_doc.get("status") in (None, "requested", "approved")
            )
            # Joined users pass. A pending request also passes (no duplicate
            # Request button). If Telegram cannot verify membership due to bot
            # permissions/API trouble, do not falsely block a legitimate user.
            if membership is True or has_requested or membership is None:
                continue
            need = True
            buttons.append([InlineKeyboardButton(req_btn, url=link)])
        if need:
            messages.append((cfg.get("request_msg") or "").strip() or DEFAULT_SETTINGS["request_msg"])

    if cfg.get("join_enabled"):
        need = False
        for ch in cfg.get("join_channels") or []:
            raw_cid, link = ch.get("chat_id"), (ch.get("link") or "").strip()
            if raw_cid is None or not link:
                continue
            membership = await is_channel_member(int(raw_cid), uid)
            # Only show Join when Telegram explicitly confirms LEFT/BANNED.
            # UNKNOWN means permission/API issue; avoid a false-positive gate.
            if membership is False:
                need = True
                buttons.append([InlineKeyboardButton(join_btn, url=link)])
        if need:
            messages.append((cfg.get("join_msg") or "").strip() or DEFAULT_SETTINGS["join_msg"])

    if not buttons:
        return True, "", []

    buttons.append([InlineKeyboardButton(retry_btn, callback_data=f"retry:{kind}:{key}")])
    return False, "\n\n".join(messages), buttons


def resolve_target(kind: str, key: str):
    """Returns (title, items) or None. item = {chat_id, msg_id, file_name}"""
    if kind == "b":
        batch = batch_col.find_one({"_id": key})
        if not batch or not batch.get("items"):
            return None
        return batch.get("title") or f"📦 {len(batch['items'])} Files", batch["items"]

    doc = files_col.find_one({"file_unique_id": key})
    if not doc or doc.get("msg_id") is None:
        return None
    title = doc.get("file_name") or doc.get("title") or "File"
    item = {"chat_id": doc.get("chat_id", DB_CHANNEL_ID), "msg_id": doc["msg_id"], "file_name": doc.get("file_name")}
    return title, [item]


def create_dl_token(user_id: int, kind: str, key: str) -> str:
    token = secrets.token_urlsafe(9)
    tokens_col.insert_one({
        "_id": token,
        "user_id": int(user_id),
        "kind": kind,
        "key": key,
        "created_at": datetime.now(timezone.utc),
    })
    return token


def get_file_screen(user_id: int, kind: str, key: str, title: str):
    cfg = get_settings()
    raw_msg = cfg.get("get_file_msg") or DEFAULT_SETTINGS["get_file_msg"]
    if "{file_name}" in raw_msg:
        text = raw_msg.replace("{file_name}", title)
    else:
        text = f"{raw_msg}\n\n**{title}**"

    token = create_dl_token(user_id, kind, key)
    btn_label = (cfg.get("get_file_btn") or "").strip() or DEFAULT_SETTINGS["get_file_btn"]
    dl_url = f"https://t.me/{file_bot_username}?start=dl_{token}"
    return text, InlineKeyboardMarkup([[InlineKeyboardButton(btn_label, url=dl_url)]])


async def gate_view(user_id: int, kind: str, key: str):
    """Returns (status, text, markup). status = ok / blocked / missing"""
    target = resolve_target(kind, key)
    if not target:
        cfg = get_settings()
        return "missing", (cfg.get("movie_not_found_msg") or DEFAULT_SETTINGS["movie_not_found_msg"]), not_found_markup(cfg)
    ok, msg, btns = await check_access(user_id, kind, key)
    if not ok:
        return "blocked", msg, InlineKeyboardMarkup(btns)
    text, markup = get_file_screen(user_id, kind, key, target[0])
    return "ok", text, markup


# ---------------- /SETTINGS & CALLBACKS ----------------
@main_bot.on_message(filters.private & filters.command("settings"))
async def settings_cmd(client, message):
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.reply_text("⛔ ഈ കമാൻഡ് ഉപയോഗിക്കാൻ നിങ്ങൾക്ക് അനുമതിയില്ല.")
        return
    ADMIN_STATES.pop(message.from_user.id, None)
    cfg = get_settings()
    await message.reply_text(main_text(cfg), reply_markup=main_kb(cfg))


@main_bot.on_callback_query(filters.regex(r"^st_"))
async def settings_cb(client, cq):
    uid = cq.from_user.id if cq.from_user else 0
    if uid not in ADMIN_IDS:
        await cq.answer("Admin മാത്രം!", show_alert=True)
        return

    data = cq.data
    cfg = get_settings()

    if data == "st_about":
        await safe_edit(cq.message, about_text(), InlineKeyboardMarkup([[InlineKeyboardButton("🔄 Refresh", callback_data="st_about")], [InlineKeyboardButton("⬅️ Back", callback_data="st_back")]]))
        return

    if data == "st_broadcast":
        ADMIN_STATES[uid] = {"step": "broadcast_wait", "data": {}}
        await safe_edit(
            cq.message,
            "📢 **Send Message to Users**\\n\\n"
            "ഇപ്പോൾ അയക്കുന്ന അടുത്ത message / photo / video / document / audio / sticker users-ക്ക് broadcast ചെയ്യും. "
            "Text, media എന്നിവയുടെ caption-ഉം സാധാരണ copy ചെയ്യും.\\n\\n"
            "അയക്കേണ്ട post ഇവിടെ അയക്കുക. നിർത്താൻ `/cancel` അയക്കുക.",
            InlineKeyboardMarkup([[InlineKeyboardButton("❌ Cancel", callback_data="st_broadcast_cancel")],
                                  [InlineKeyboardButton("⬅️ Back", callback_data="st_back")]])
        )
        return

    if data == "st_broadcast_cancel":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, main_text(get_settings()), main_kb(get_settings()))
        await cq.answer("Broadcast cancelled")
        return

    if data == "st_nf_buttons":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, not_found_buttons_text(cfg), not_found_buttons_kb(cfg))
        return

    if data == "st_nf_btn_add":
        ADMIN_STATES[uid] = {"step": "add_nf_btn", "data": {}}
        await safe_edit(cq.message, "➕ **Movie Not Found Button ചേർക്കുക**\n\n`Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.\nറദ്ദാക്കാൻ `/cancel`:")
        return

    if data.startswith("st_nf_btn_edit:"):
        idx = as_int(data.split(":", 1)[1], -1)
        buttons = list(cfg.get("movie_not_found_buttons", []) or [])
        if not (0 <= idx < len(buttons)):
            await cq.answer("Button ലഭിച്ചില്ല.", show_alert=True)
            return
        ADMIN_STATES[uid] = {"step": "edit_nf_btn", "index": idx, "data": {}}
        b = buttons[idx]
        await safe_edit(cq.message, f"✏️ **Button Edit**\nനിലവിൽ: **{b.get('text')}** — `{b.get('url')}`\n\n`Button Name | https://example.com` അയക്കൂ:")
        return

    if data.startswith("st_nf_btn_del:"):
        idx = as_int(data.split(":", 1)[1], -1)
        buttons = list(cfg.get("movie_not_found_buttons", []) or [])
        if 0 <= idx < len(buttons):
            buttons.pop(idx)
            save_settings({"movie_not_found_buttons": buttons})
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, not_found_buttons_text(updated), not_found_buttons_kb(updated))
        return

    if data == "st_close":
        ADMIN_STATES.pop(uid, None)
        await cq.message.delete()
        return

    if data == "st_back":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, main_text(cfg), main_kb(cfg))
        return

    if data.startswith("st_menu:"):
        ADMIN_STATES.pop(uid, None)
        text, kb = menu_view(data.split(":", 1)[1], cfg)
        await safe_edit(cq.message, text, kb)
        return

    if data.startswith("st_edit:"):
        field = data.split(":", 1)[1]
        if field not in TEXT_FIELDS:
            await cq.answer("Unknown field")
            return
        label, back, hint = TEXT_FIELDS[field]
        ADMIN_STATES[uid] = {"step": "edit_text", "field": field, "back": back, "data": {}}
        await safe_edit(
            cq.message,
            f"✏️ **{label}**\n\n**നിലവിൽ:**\n{cfg.get(field)}\n\n{hint}പുതിയത് അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):",
        )
        return

    if data.startswith("st_num:"):
        field = data.split(":", 1)[1]
        if field not in NUM_FIELDS:
            await cq.answer("Unknown field")
            return
        label, back, lo, hi, is_min = NUM_FIELDS[field]
        ADMIN_STATES[uid] = {"step": "edit_num", "field": field, "back": back, "data": {}}
        cur = mins(cfg.get(field)) if is_min else str(cfg.get(field))
        extra = " (`0` = OFF)" if is_min else ""
        await safe_edit(
            cq.message,
            f"🔢 **{label}**\n\n**നിലവിൽ:** `{cur}`\n\n"
            f"`{lo}` മുതൽ `{hi}` വരെ നമ്പർ അയക്കൂ{extra}, അല്ലെങ്കിൽ `/cancel`:",
        )
        return

    if data == "st_photo":
        ADMIN_STATES[uid] = {"step": "set_start_photo", "data": {}}
        await safe_edit(
            cq.message,
            f"🖼️ **നിലവിലുള്ള Start Photo:** `{cfg.get('start_photo') or 'None'}`\n\nപുതിയ ഫോട്ടോ അയക്കൂ, `none` എന്ന് അയക്കൂ, അല്ലെങ്കിൽ `/cancel`:",
        )
        return

    # ---- Start buttons ----
    if data == "st_btn_add":
        ADMIN_STATES[uid] = {"step": "add_start_btn", "data": {}}
        await safe_edit(
            cq.message,
            "➕ **പുതിയ Button ചേർക്കുക**\n\nഇങ്ങനെ അയക്കൂ:\n`Button Name | https://example.com`\n\nറദ്ദാക്കാൻ `/cancel`:",
        )
        return

    if data == "st_btn_default":
        save_settings({"start_buttons": [], "use_default_start_buttons": True})
        updated = get_settings()
        await cq.answer("Default buttons set!")
        await safe_edit(cq.message, start_buttons_text(updated), start_buttons_kb(updated))
        return

    if data.startswith("st_btn_del:"):
        idx = as_int(data.split(":", 1)[1], -1)
        btns = list(cfg.get("start_buttons", []))
        if 0 <= idx < len(btns):
            btns.pop(idx)
            save_settings({"start_buttons": btns, "use_default_start_buttons": not btns})
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, start_buttons_text(updated), start_buttons_kb(updated))
        return

    # ---- Delivered file extra buttons ----
    if data == "st_file_buttons":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, file_buttons_text(cfg), file_buttons_kb(cfg))
        return

    if data == "st_file_btn_add":
        ADMIN_STATES[uid] = {"step": "add_file_btn", "data": {}}
        await safe_edit(
            cq.message,
            "➕ **Delivered File-ന്റെ അടിയിൽ Button ചേർക്കുക**\n\n"
            "ഇങ്ങനെ അയക്കൂ: `Button Name | https://example.com`\n"
            "ഉദാ: `Join Channel | https://t.me/mychannel`\n\n"
            "റദ്ദാക്കാൻ `/cancel`:",
        )
        return

    if data.startswith("st_file_btn_edit:"):
        idx = as_int(data.split(":", 1)[1], -1)
        buttons = list(cfg.get("file_buttons", []) or [])
        if not (0 <= idx < len(buttons)):
            await cq.answer("Button ലഭിച്ചില്ല.", show_alert=True)
            return
        ADMIN_STATES[uid] = {"step": "edit_file_btn", "index": idx, "data": {}}
        current = buttons[idx]
        await safe_edit(
            cq.message,
            f"✏️ **Extra Button Edit ചെയ്യുക**\n\nനിലവിൽ: **{current.get('text')}**\n`{current.get('url')}`\n\n"
            "പുതിയത് ഇങ്ങനെ അയക്കൂ: `Button Name | https://example.com`\n"
            "റദ്ദാക്കാൻ `/cancel`:",
        )
        return

    if data.startswith("st_file_btn_del:"):
        idx = as_int(data.split(":", 1)[1], -1)
        buttons = list(cfg.get("file_buttons", []) or [])
        if 0 <= idx < len(buttons):
            buttons.pop(idx)
            save_settings({"file_buttons": buttons})
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, file_buttons_text(updated), file_buttons_kb(updated))
        return

    # ---- Request ----
    if data == "st_req_toggle":
        save_settings({"request_enabled": not bool(cfg.get("request_enabled"))})
        updated = get_settings()
        await cq.answer(f"Request {'ON' if updated.get('request_enabled') else 'OFF'}")
        await safe_edit(cq.message, req_text(updated), req_kb(updated))
        return

    if data == "st_req_add":
        ADMIN_STATES[uid] = {"step": "req_link", "data": {}}
        await safe_edit(cq.message, "🔗 പ്രൈവറ്റ് ചാനലിന്റെ **Request Link** (`https://t.me/+...`) അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):")
        return

    if data.startswith("st_req_del:"):
        idx = as_int(data.split(":", 1)[1], -1)
        chs = list(cfg.get("request_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"request_channels": chs})
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, req_text(updated), req_kb(updated))
        return

    # ---- Join ----
    if data == "st_join_toggle":
        save_settings({"join_enabled": not bool(cfg.get("join_enabled"))})
        updated = get_settings()
        await cq.answer(f"Join {'ON' if updated.get('join_enabled') else 'OFF'}")
        await safe_edit(cq.message, join_text(updated), join_kb(updated))
        return

    if data == "st_join_add":
        ADMIN_STATES[uid] = {"step": "join_link", "data": {}}
        await safe_edit(cq.message, "🔗 Join ചാനലിന്റെ **Link** (`https://t.me/...`) അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):")
        return

    if data.startswith("st_join_del:"):
        idx = as_int(data.split(":", 1)[1], -1)
        chs = list(cfg.get("join_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"join_channels": chs})
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, join_text(updated), join_kb(updated))
        return

    # ---- File bot ----
    if data == "st_fb_change":
        ADMIN_STATES[uid] = {"step": "set_file_bot_token", "data": {}}
        await safe_edit(
            cq.message,
            "🤖 പുതിയ File Bot-ന്റെ **Token** (BotFather-ൽ നിന്ന്) അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):\n\n"
            "⚠️ ആദ്യം പുതിയ bot-നെ **DB Channel-ൽ Admin** ആക്കുക.",
        )
        return

    if data == "st_fb_reset":
        await cq.answer("Switching...")
        try:
            uname, db_ok = await start_file_bot(FILE_BOT_TOKEN)
            save_settings({"file_bot_token": None})
            note = "" if db_ok else "\n⚠️ ഈ bot-ന് DB Channel access ഇല്ല, Admin ആക്കുക!"
            updated = get_settings()
            await safe_edit(cq.message, f"✅ ENV File Bot @{uname} ആക്ടീവ്!{note}\n\n" + fb_text(updated), fb_kb(updated))
        except Exception as e:
            await safe_edit(cq.message, f"❌ ENV bot start ആയില്ല: `{e}`\n\n" + fb_text(cfg), fb_kb(cfg))
        return

    # ---- Batch link ----
    if data == "st_batch":
        ADMIN_STATES[uid] = {"step": "batch_collect", "data": {"items": []}}
        await safe_edit(
            cq.message,
            "🔗 **Batch Link ഉണ്ടാക്കുക**\n\n"
            "ഇനി ഫയലുകൾ ഇവിടെ അയക്കൂ (**Document / Video / Audio മാത്രം**).\n"
            "എല്ലാം അയച്ചിട്ട് **💾 Save** ഞെക്കുക.",
            batch_kb(),
        )
        return

    if data == "st_batch_cancel":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, "❌ Batch റദ്ദാക്കി.\n\n" + main_text(cfg), main_kb(cfg))
        return

    if data == "st_batch_save":
        state = ADMIN_STATES.get(uid)
        items = (state or {}).get("data", {}).get("items", []) if state and state.get("step") == "batch_collect" else []
        if not items:
            await cq.answer("⚠️ ഒരു ഫയൽ പോലും ആഡ് ചെയ്തിട്ടില്ല!", show_alert=True)
            return
        code = secrets.token_urlsafe(6)
        batch_col.insert_one({
            "_id": code,
            "items": items,
            "title": f"📦 {len(items)} Files",
            "created_at": datetime.now(timezone.utc),
        })
        ADMIN_STATES.pop(uid, None)
        main_user = await get_main_bot_username()
        link = f"https://t.me/{main_user}?start=batch_{code}"
        await cq.answer("Saved!")
        await cq.message.reply_text(
            f"✅ **Batch Link Ready!** ({len(items)} files)\n\n`{link}`\n\n(ലിങ്കിൽ ടാപ്പ് ചെയ്താൽ കോപ്പി ആകും)",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔗 Open Link", url=link)]]),
        )
        return

    await cq.answer()


# ---------------- TRY AGAIN (main bot DM) ----------------
@main_bot.on_callback_query(filters.regex(r"^page:"))
async def page_navigation_cb(client, cq):
    if not cq.from_user:
        return
    try:
        _, token, raw_page = cq.data.split(":", 2)
        page = int(raw_page)
    except (ValueError, TypeError):
        await cq.answer("ഈ പേജ് ലഭ്യമല്ല.", show_alert=True)
        return
    session = search_pages_col.find_one({"_id": token})
    if not session or session.get("owner_id") != cq.from_user.id:
        await cq.answer("ഈ പേജ് കാലാവധി കഴിഞ്ഞു. വീണ്ടും Search ചെയ്യൂ.", show_alert=True)
        return
    main_user = await get_main_bot_username()
    page_text, markup, total = await render_listing_page(token, page, main_user)
    if not page_text or not markup:
        cfg = get_settings()
        not_found = cfg.get("movie_not_found_msg") or DEFAULT_SETTINGS["movie_not_found_msg"]
        await safe_edit(cq.message, not_found, not_found_markup(cfg))
        await cq.answer()
        return
    await safe_edit(cq.message, page_text, markup)
    await cq.answer()


@main_bot.on_callback_query(filters.regex(r"^retry:"))
async def retry_cb(client, cq):
    if not cq.from_user:
        return
    parts = cq.data.split(":", 2)
    if len(parts) == 3:
        kind, key = parts[1], parts[2]
    else:  # pazhaya buttons (retry:key)
        kind, key = "f", parts[1]

    status, text, markup = await gate_view(cq.from_user.id, kind, key)
    if status == "missing":
        await cq.answer(text, show_alert=True)
        return
    if status == "blocked":
        await cq.answer("⚠️ ഇതുവരെ Request/Join ചെയ്തിട്ടില്ല! ചെയ്തിട്ട് വീണ്ടും Try Again ഞെക്കൂ.", show_alert=True)
        await safe_edit(cq.message, text, markup)
        return

    await cq.answer("✅ Verified!")
    await safe_edit(cq.message, text, markup)
    cfg = get_settings()
    schedule_delete("main", cq.message.chat.id, [cq.message.id], cfg.get("get_del_min"))


# ---------------- SEARCH & ADMIN STEP INPUT ----------------
@main_bot.on_message(filters.text & ~filters.command(["start", "help", "settings"]))
async def group_or_admin_text(client, message):
    if not message.from_user or not message.text:
        return

    uid = message.from_user.id
    if message.chat.type == ChatType.PRIVATE:
        record_user(message.from_user)
    text = message.text.strip()

    # Broadcast content is handled by the dedicated lower-priority handler.
    if message.chat.type == ChatType.PRIVATE and uid in ADMIN_IDS:
        active_state = ADMIN_STATES.get(uid) or {}
        if active_state.get("step") == "broadcast_wait":
            return

    # ---------- Admin step handling (private) ----------
    if message.chat.type == ChatType.PRIVATE and uid in ADMIN_IDS and uid in ADMIN_STATES:
        if text == "/cancel":
            ADMIN_STATES.pop(uid, None)
            cfg = get_settings()
            await message.reply_text("❌ റദ്ദാക്കി.", reply_markup=main_kb(cfg))
            return

        state = ADMIN_STATES[uid]
        step = state["step"]
        payload = state["data"]
        cfg = get_settings()

        if step == "edit_text":
            field = state["field"]
            save_settings({field: message.text})
            ADMIN_STATES.pop(uid, None)
            m_text, m_kb = menu_view(state.get("back", "main"), get_settings())
            await message.reply_text(f"✅ **{TEXT_FIELDS[field][0]}** അപ്ഡേറ്റ് ചെയ്തു!\n\n{m_text}", reply_markup=m_kb)
            return

        if step == "edit_num":
            field = state["field"]
            label, back, lo, hi, is_min = NUM_FIELDS[field]
            if not text.isdigit() or not (lo <= int(text) <= hi):
                await message.reply_text(f"⚠️ `{lo}` മുതൽ `{hi}` വരെയുള്ള നമ്പർ അയക്കൂ.")
                return
            save_settings({field: int(text)})
            ADMIN_STATES.pop(uid, None)
            m_text, m_kb = menu_view(back, get_settings())
            shown = mins(int(text)) if is_min else text
            await message.reply_text(f"✅ **{label}** = `{shown}`\n\n{m_text}", reply_markup=m_kb)
            return

        if step == "set_start_photo":
            if text.lower() == "none":
                save_settings({"start_photo": None})
                ADMIN_STATES.pop(uid, None)
                await message.reply_text("✅ Start Photo നീക്കി!", reply_markup=main_kb(get_settings()))
            else:
                await message.reply_text("⚠️ ഫോട്ടോ അയക്കൂ അല്ലെങ്കിൽ `none` എന്ന് അയക്കൂ.")
            return

        if step == "edit_file_btn":
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = [x.strip() for x in text.split("|", 1)]
            if not b_text or not b_url.startswith(("http://", "https://", "tg://")):
                await message.reply_text("⚠️ പേരും ശരിയായ ലിങ്കും (`https://...`) നൽകുക.")
                return
            buttons = list(cfg.get("file_buttons", []) or [])
            idx = state.get("index", -1)
            if not (0 <= idx < len(buttons)):
                await message.reply_text("⚠️ ആ Button ഇപ്പോൾ ലഭ്യമല്ല. വീണ്ടും Settings തുറക്കൂ.")
                ADMIN_STATES.pop(uid, None)
                return
            buttons[idx] = {"text": b_text[:64], "url": b_url}
            save_settings({"file_buttons": buttons})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text(
                "✅ **File Button അപ്ഡേറ്റ് ചെയ്തു!**\n\n" + file_buttons_text(updated),
                reply_markup=file_buttons_kb(updated),
            )
            return

        if step == "add_file_btn":
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = [x.strip() for x in text.split("|", 1)]
            if not b_text or not b_url.startswith(("http://", "https://", "tg://")):
                await message.reply_text("⚠️ പേരും ശരിയായ ലിങ്കും (`https://...`) നൽകുക.")
                return
            buttons = list(cfg.get("file_buttons", []) or [])
            if len(buttons) >= 20:
                await message.reply_text("⚠️ പരമാവധി 20 Extra Buttons മാത്രമേ ചേർക്കാൻ കഴിയൂ.")
                return
            buttons.append({"text": b_text[:64], "url": b_url})
            save_settings({"file_buttons": buttons})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text(
                f"✅ **File Button added!** ({b_text})\n\n" + file_buttons_text(updated),
                reply_markup=file_buttons_kb(updated),
            )
            return

        if step in ("add_nf_btn", "edit_nf_btn"):
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = [x.strip() for x in text.split("|", 1)]
            if not b_text or not b_url.startswith(("http://", "https://", "tg://")):
                await message.reply_text("⚠️ ശരിയായ button name, URL നൽകുക.")
                return
            buttons = list(cfg.get("movie_not_found_buttons", []) or [])
            if step == "edit_nf_btn":
                idx = state.get("index", -1)
                if not (0 <= idx < len(buttons)):
                    ADMIN_STATES.pop(uid, None)
                    await message.reply_text("⚠️ Button കണ്ടെത്താനായില്ല. വീണ്ടും Settings തുറക്കൂ.")
                    return
                buttons[idx] = {"text": b_text[:64], "url": b_url}
            else:
                # Telegram inline keyboard allows up to 100 buttons in one markup.
                if len(buttons) >= 100:
                    await message.reply_text("⚠️ Telegram limit കാരണം പരമാവധി 100 buttons മാത്രമേ ചേർക്കാൻ കഴിയൂ.")
                    return
                buttons.append({"text": b_text[:64], "url": b_url})
            save_settings({"movie_not_found_buttons": buttons})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Movie Not Found Button അപ്ഡേറ്റ് ചെയ്തു!\n\n" + not_found_buttons_text(updated), reply_markup=not_found_buttons_kb(updated))
            return

        if step == "add_start_btn":
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = [x.strip() for x in text.split("|", 1)]
            if not b_text or not b_url.startswith(("http://", "https://", "tg://")):
                await message.reply_text("⚠️ പേരും ശരിയായ ലിങ്കും (`https://...`) നൽകുക.")
                return
            btns = list(cfg.get("start_buttons", []))
            btns.append({"text": b_text, "url": b_url})
            save_settings({"start_buttons": btns, "use_default_start_buttons": False})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text(
                f"✅ **Button added!** ({b_text})\n\n" + start_buttons_text(updated),
                reply_markup=start_buttons_kb(updated),
            )
            return

        if step in ("req_link", "join_link"):
            if not text.startswith("https://t.me/"):
                await message.reply_text("⚠️ `https://t.me/...` എന്ന ലിങ്ക് അയക്കൂ.")
                return
            payload["link"] = text
            state["step"] = "req_id" if step == "req_link" else "join_id"
            await message.reply_text("🆔 ഇനി ആ ചാനലിന്റെ **Channel ID** (`-100...`) അയക്കൂ:")
            return

        if step in ("req_id", "join_id"):
            try:
                cid = int(text)
            except ValueError:
                await message.reply_text("⚠️ ശരിയായ Channel ID (`-100...`) നമ്പർ ആയി അയക്കൂ.")
                return
            is_req = step == "req_id"
            list_key = "request_channels" if is_req else "join_channels"
            chs = list(cfg.get(list_key, []))
            chs.append({"link": payload["link"], "chat_id": cid})
            save_settings({list_key: chs, ("request_enabled" if is_req else "join_enabled"): True})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            note = ""
            try:
                chat = await main_bot.get_chat(cid)
                if not await main_bot_is_channel_admin(cid):
                    note = (
                        "\n⚠️ Main bot-ന് channel access ഉണ്ടെങ്കിലും **Admin അല്ല**. "
                        "Already-joined users-ന്റെ membership ശരിയായി verify ചെയ്യാൻ "
                        "Main bot-നെ ആ channel-ൽ Admin ആക്കുക."
                    )
            except Exception as e:
                print(f"[CHANNEL SETUP ERROR] {cid}: {e}", flush=True)
                note = "\n⚠️ Main bot-ന് ഈ channel access ഇല്ല. Main bot-നെ channel-ൽ Admin ആക്കുക!"
            if is_req:
                await message.reply_text(f"✅ Request Channel ആഡ് ചെയ്തു!{note}\n\n" + req_text(updated), reply_markup=req_kb(updated))
            else:
                await message.reply_text(f"✅ Join Channel ആഡ് ചെയ്തു!{note}\n\n" + join_text(updated), reply_markup=join_kb(updated))
            return

        if step == "set_file_bot_token":
            token = text
            try:
                await message.delete()  # token chat-il kidakkaathirikkan
            except Exception:
                pass
            if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", token):
                await message.reply_text("⚠️ ഇത് ശരിയായ Bot Token അല്ല. വീണ്ടും അയക്കൂ അല്ലെങ്കിൽ `/cancel`.")
                return
            if token == MAIN_BOT_TOKEN:
                await message.reply_text("⚠️ ഇത് Main Bot-ന്റെ token ആണ്. വേറെ bot-ന്റെ token അയക്കൂ.")
                return
            wait = await message.reply_text("⏳ പുതിയ File Bot start ചെയ്യുന്നു...")
            try:
                uname, db_ok = await start_file_bot(token)
            except Exception as e:
                await safe_edit(wait, f"❌ ഈ token വെച്ച് bot start ആയില്ല: `{e}`\nപഴയ bot തന്നെ തുടരുന്നു.")
                return
            save_settings({"file_bot_token": token})
            ADMIN_STATES.pop(uid, None)
            note = "" if db_ok else "\n⚠️ ഈ bot-ന് DB Channel access ഇല്ല! DB Channel-ൽ **Admin** ആക്കുക, അല്ലെങ്കിൽ ഫയൽ അയക്കില്ല."
            updated = get_settings()
            await safe_edit(wait, f"✅ പുതിയ File Bot @{uname} ആക്ടീവ്!{note}\n\n" + fb_text(updated), fb_kb(updated))
            return

        if step == "batch_collect":
            await message.reply_text("⚠️ ഫയൽ മാത്രം അയക്കൂ (Document / Video / Audio). കഴിഞ്ഞാൽ **💾 Save**.", reply_markup=batch_kb())
            return

        return

    # ---------- File search (group + private) ----------
    if len(text) < 2 or text.startswith("/"):
        return

    cfg = get_settings()
    words = [re.escape(w) for w in text.split() if w]
    pattern = ".*".join(words)
    query_filter = {"title": {"$regex": pattern, "$options": "i"}}
    total = files_col.count_documents(query_filter)

    if not total:
        not_found = cfg.get("movie_not_found_msg") or DEFAULT_SETTINGS["movie_not_found_msg"]
        sent = await message.reply_text(not_found, reply_markup=not_found_markup(cfg))
        schedule_delete("main", sent.chat.id, [sent.id], cfg.get("search_del_min"))
        return

    token = await create_listing_session(uid, message.chat.id, "search", query=text)
    main_user = await get_main_bot_username()
    page_text, markup, _ = await render_listing_page(token, 0, main_user)
    if not page_text or not markup:
        return
    sent = await message.reply_text(page_text, reply_markup=markup, quote=True)
    schedule_delete("main", sent.chat.id, [sent.id], cfg.get("search_del_min"))


# ---------------- ADMIN PHOTO / BATCH FILE INPUT ----------------
@main_bot.on_message(filters.private & filters.photo)
async def admin_photo_input(client, message):
    uid = message.from_user.id if message.from_user else 0
    state = ADMIN_STATES.get(uid)
    if uid not in ADMIN_IDS or not state:
        return
    if state.get("step") == "batch_collect":
        await message.reply_text("⚠️ ഫോട്ടോ പറ്റില്ല. Document / Video / Audio മാത്രം.", reply_markup=batch_kb())
        return
    if state.get("step") != "set_start_photo":
        return
    save_settings({"start_photo": message.photo.file_id})
    ADMIN_STATES.pop(uid, None)
    await message.reply_text("✅ Start Photo അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_kb(get_settings()))


@main_bot.on_message(filters.private & (filters.document | filters.video | filters.audio))
async def admin_batch_file(client, message):
    uid = message.from_user.id if message.from_user else 0
    state = ADMIN_STATES.get(uid)
    if uid not in ADMIN_IDS or not state or state.get("step") != "batch_collect":
        return

    media = message.document or message.video or message.audio
    file_name = getattr(media, "file_name", None) or message.caption or "Untitled_File"

    # DB channel-ilekku copy (Main bot DB channel-il admin aayirikkanam)
    try:
        copied = await message.copy(DB_CHANNEL_ID)
    except Exception as e:
        await message.reply_text(f"❌ DB Channel-ലേക്ക് കോപ്പി ആയില്ല: `{e}`\nMain bot-നെ DB Channel-ൽ **Admin** ആക്കുക.")
        return

    item = {"chat_id": DB_CHANNEL_ID, "msg_id": copied.id, "file_name": file_name, "file_unique_id": media.file_unique_id}
    state["data"].setdefault("items", []).append(item)

    # Search-ilum kittaan index cheyyunnu; avoid stale index for replaced message.
    files_col.delete_many({"chat_id": DB_CHANNEL_ID, "msg_id": copied.id, "file_unique_id": {"$ne": media.file_unique_id}})
    files_col.update_one(
        {"file_unique_id": media.file_unique_id},
        {"$set": {
            "file_unique_id": media.file_unique_id,
            "file_name": file_name,
            "title": re.sub(r"[._-]+", " ", file_name).strip(),
            "file_size": media.file_size,
            "msg_id": copied.id,
            "chat_id": DB_CHANNEL_ID,
        }},
        upsert=True,
    )

    count = len(state["data"]["items"])
    await message.reply_text(f"✅ **{count}** ഫയൽ ആഡ് ചെയ്തു. ഇനിയും അയക്കാം, അല്ലെങ്കിൽ **💾 Save**.", reply_markup=batch_kb())


# ---------------- MAIN BOT /START ----------------
def default_start_rows(bot_username: str):
    return [
        [InlineKeyboardButton("➕ Add Me To Your Group", url=f"https://t.me/{bot_username}?startgroup=true")],
        [
            InlineKeyboardButton("📢 Main Channel", url=MAIN_CHANNEL_URL),
            InlineKeyboardButton("🔔 Updates", url=UPDATE_CHANNEL_URL),
        ],
    ]


async def send_start_message(message):
    cfg = get_settings()
    name = message.from_user.first_name if message.from_user else "there"
    text = (cfg.get("start_text") or DEFAULT_SETTINGS["start_text"]).replace("{user_name}", name)

    username = await get_main_bot_username()
    rows = []
    if cfg.get("use_default_start_buttons", True):
        rows.extend(default_start_rows(username))
    for b in cfg.get("start_buttons", []):
        rows.append([InlineKeyboardButton(b.get("text", "Link"), url=b.get("url"))])
    markup = InlineKeyboardMarkup(rows) if rows else None

    photo = cfg.get("start_photo")
    if photo:
        try:
            await message.reply_photo(photo, caption=text, reply_markup=markup)
            return
        except Exception as e:
            print(f"Start photo error: {e}", flush=True)
    await message.reply_text(text, reply_markup=markup)


@main_bot.on_message(filters.command(["start", "help"]))
async def start_cmd(client, message):
    if message.from_user:
        record_user(message.from_user)
    arg = message.command[1] if len(message.command) > 1 else ""

    if message.chat.type == ChatType.PRIVATE and message.from_user and arg.startswith("batch_"):
        batch_key = arg.split("_", 1)[1]
        batch = batch_col.find_one({"_id": batch_key})
        if not batch or not batch.get("items"):
            cfg = get_settings()
            await message.reply_text(cfg.get("movie_not_found_msg") or DEFAULT_SETTINGS["movie_not_found_msg"], reply_markup=not_found_markup(cfg))
            return
        token = await create_listing_session(message.from_user.id, message.chat.id, "batch", batch_key=batch_key)
        main_user = await get_main_bot_username()
        page_text, markup, total = await render_listing_page(token, 0, main_user)
        if not page_text or not markup:
            cfg = get_settings()
            await message.reply_text(cfg.get("movie_not_found_msg") or DEFAULT_SETTINGS["movie_not_found_msg"], reply_markup=not_found_markup(cfg))
            return
        sent = await message.reply_text(page_text, reply_markup=markup)
        schedule_delete("main", sent.chat.id, [sent.id], get_settings().get("search_del_min"))
        return

    if message.chat.type == ChatType.PRIVATE and message.from_user and arg.startswith("file_"):
        key = arg.split("_", 1)[1]
        status, text, markup = await gate_view(message.from_user.id, "f", key)
        sent = await message.reply_text(text, reply_markup=markup)
        if status == "ok":
            schedule_delete("main", sent.chat.id, [sent.id], get_settings().get("get_del_min"))
        return

    await send_start_message(message)


# ---------------- FILE BOT HANDLERS ----------------
async def index_channel_file(client, message):
    media = message.document or message.video or message.audio
    if not media:
        return
    file_name = getattr(media, "file_name", None) or message.caption or "Untitled_File"
    # Same channel post edit/replacement: remove obsolete unique_id entry for this message.
    files_col.delete_many({"chat_id": message.chat.id, "msg_id": message.id, "file_unique_id": {"$ne": media.file_unique_id}})
    files_col.update_one(
        {"file_unique_id": media.file_unique_id},
        {"$set": {
            "file_unique_id": media.file_unique_id,
            "file_name": file_name,
            "title": re.sub(r"[._-]+", " ", file_name).strip(),
            "file_size": media.file_size,
            "msg_id": message.id,
            "chat_id": message.chat.id,
        }},
        upsert=True,
    )


def delivered_file_markup(cfg: dict):
    buttons = cfg.get("file_buttons", []) or []
    rows = []
    row = []
    for button in buttons:
        label = str(button.get("text") or "Link")[:64]
        url = str(button.get("url") or "")
        if not label or not url.startswith(("http://", "https://", "tg://")):
            continue
        row.append(InlineKeyboardButton(label, url=url))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(rows) if rows else None


async def deliver_items(client, chat_id: int, items: list, user) -> list:
    sent_ids = []
    cfg = get_settings()
    caption_template = cfg.get("file_caption") or DEFAULT_SETTINGS["file_caption"]
    user_name = (getattr(user, "first_name", None) or "User").strip()
    username = getattr(user, "username", None)
    username = f"@{username}" if username else user_name
    extra_markup = delivered_file_markup(cfg)

    for it in items:
        file_name = it.get("file_name") or "File"
        cap = (
            caption_template
            .replace("{file_name}", str(file_name))
            .replace("{user_name}", user_name)
            .replace("{username}", username)
        )[:1024]
        last_error = None
        for attempt in range(3):
            try:
                m = await client.copy_message(
                    chat_id, it["chat_id"], it["msg_id"],
                    caption=cap, reply_markup=extra_markup,
                )
                sent_ids.append(m.id)
                last_error = None
                break
            except FloodWait as e:
                await asyncio.sleep(e.value + 1)
            except Exception as e:
                last_error = e
                print(
                    f"[SEND FILE ERROR] attempt={attempt + 1}/3 "
                    f"user={chat_id} source={it.get('chat_id')}/{it.get('msg_id')} "
                    f"type={type(e).__name__}: {e}",
                    flush=True,
                )
                if attempt < 2:
                    await asyncio.sleep(attempt + 1)
        if last_error is not None:
            # Only remove an index when Telegram confirms the source message is gone.
            # Permission, channel-private, flood and transient API errors must NOT delete it.
            err_name = type(last_error).__name__.lower()
            err_text = str(last_error).lower()
            confirmed_missing = any(x in err_name for x in (
                "messageidinvalid", "messagenotfound", "messageempty"
            )) or any(x in err_text for x in (
                "message_id_invalid", "message not found", "message to copy not found",
                "message_id_invalid"
            ))
            try:
                source = await client.get_messages(it.get("chat_id"), it.get("msg_id"))
                source_missing = (
                    source is None
                    or bool(getattr(source, "empty", False))
                    or str(getattr(source, "service", "")).lower() == "messageempty"
                )
                if confirmed_missing or source_missing:
                    files_col.delete_many({"chat_id": it.get("chat_id"), "msg_id": it.get("msg_id")})
                    print(
                        f"[STALE INDEX REMOVED] confirmed missing source "
                        f"chat={it.get('chat_id')} msg={it.get('msg_id')}",
                        flush=True,
                    )
                else:
                    print(
                        f"[SOURCE KEPT] chat={it.get('chat_id')} msg={it.get('msg_id')}; "
                        f"send failed due to {type(last_error).__name__}: {last_error}",
                        flush=True,
                    )
            except Exception as check_error:
                if confirmed_missing:
                    files_col.delete_many({"chat_id": it.get("chat_id"), "msg_id": it.get("msg_id")})
                    print(f"[STALE INDEX REMOVED] {check_error}", flush=True)
                else:
                    print(f"[SOURCE CHECK FAILED; INDEX KEPT] {check_error}", flush=True)
        if len(items) > 1:
            await asyncio.sleep(0.5)
    return sent_ids

async def file_bot_start(client, message):
    arg = message.command[1] if len(message.command) > 1 else ""
    main_user = await get_main_bot_username()

    if not arg.startswith("dl_"):
        await message.reply_text(f"👋 ഫയൽ കിട്ടാൻ @{main_user} ൽ അല്ലെങ്കിൽ ഗ്രൂപ്പിൽ ഫയലിന്റെ പേര് സെർച്ച് ചെയ്യൂ.")
        return

    tok = tokens_col.find_one({"_id": arg[len("dl_"):]})
    if not tok or not message.from_user or tok.get("user_id") != message.from_user.id:
        await message.reply_text(f"⚠️ ഈ ലിങ്ക് കാലാവധി കഴിഞ്ഞു / നിങ്ങളുടേതല്ല. @{main_user} ൽ നിന്ന് വീണ്ടും എടുക്കൂ.")
        return

    target = resolve_target(tok.get("kind", "f"), tok.get("key") or tok.get("file_key"))
    if not target:
        await message.reply_text("❌ ഈ ഫയൽ ഇപ്പോൾ ലഭ്യമല്ല.")
        return

    sent_ids = await deliver_items(client, message.chat.id, target[1], message.from_user)
    if not sent_ids:
        await message.reply_text(
            "⚠️ ഫയൽ ഇപ്പോൾ അയക്കാൻ കഴിഞ്ഞില്ല.\\n\\n"
            "DB Channel-ൽ ഈ പഴയ പോസ്റ്റ് delete ചെയ്തിട്ടുണ്ടോ, File Bot-ന് channel access ഉണ്ടോ എന്ന് പരിശോധിക്കണം. "
            "Admin-നെയും അറിയിച്ചിട്ടുണ്ട്. കുറച്ച് കഴിഞ്ഞ് വീണ്ടും ശ്രമിക്കൂ."
        )
        return

    cfg = get_settings()
    del_min = as_int(cfg.get("file_del_min"))
    if del_min > 0:
        warn_text = (cfg.get("file_warn_msg") or DEFAULT_SETTINGS["file_warn_msg"]).replace("{time}", str(del_min))
        deleted_text = cfg.get("file_deleted_msg") or DEFAULT_SETTINGS["file_deleted_msg"]
        warn_id = None
        try:
            warn = await client.send_message(message.chat.id, warn_text)
            warn_id = warn.id
        except Exception as e:
            print(f"Warn msg error: {e}", flush=True)
        schedule_delete("file", message.chat.id, sent_ids, del_min, notice={"msg_id": warn_id, "text": deleted_text})


async def start_file_bot(token: str):
    """Puthiya file bot start cheythu pazhayathu stop cheyyunnu. Returns (username, db_access_ok)."""
    global file_bot, file_bot_username
    bot_id = token.split(":", 1)[0]
    new = Client(
        f"FileBot_{bot_id}",
        api_id=API_ID,
        api_hash=API_HASH,
        bot_token=token,
        in_memory=True,
    )
    new.add_handler(MessageHandler(
        index_channel_file,
        filters.chat(DB_CHANNEL_ID) & (filters.document | filters.video | filters.audio),
    ))
    new.add_handler(EditedMessageHandler(
        index_channel_file,
        filters.chat(DB_CHANNEL_ID) & (filters.document | filters.video | filters.audio),
    ))
    new.add_handler(MessageHandler(file_bot_start, filters.private & filters.command("start")))

    await new.start()  # fail aayaal exception, pazhaya bot thudarum
    me = await new.get_me()

    old = file_bot
    file_bot, file_bot_username = new, me.username
    if old is not None:
        try:
            await old.stop()
        except Exception as e:
            print(f"Old file bot stop error: {e}", flush=True)

    db_ok = True
    try:
        chat = await new.get_chat(DB_CHANNEL_ID)
        member = await new.get_chat_member(DB_CHANNEL_ID, me.id)
        status = getattr(member, "status", None)
        status = getattr(status, "value", status)
        status = str(status).lower() if status is not None else ""
        if status not in {"owner", "creator", "administrator", "admin"}:
            db_ok = False
            print(
                f"[FILE BOT WARNING] @{me.username} is not admin in DB channel "
                f"({chat.title}); make File Bot an admin so new/edited posts are indexed.",
                flush=True,
            )
        else:
            print(f"[FILE BOT] @{me.username} DB channel OK -> {chat.title} (admin)", flush=True)
    except Exception as e:
        db_ok = False
        print(
            f"[FILE BOT] @{me.username} DB channel ERROR: {type(e).__name__}: {e}. "
            "Add File Bot to DB channel and make it admin.",
            flush=True,
        )
    return me.username, db_ok


# ---------------- ADMIN USER BROADCAST ----------------
@main_bot.on_message(filters.private, group=1)
async def admin_broadcast_receiver(client, message):
    """Copies one admin-supplied post to every recorded bot user."""
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        return
    uid = int(message.from_user.id)
    state = ADMIN_STATES.get(uid) or {}
    if state.get("step") != "broadcast_wait":
        return

    if message.text and message.text.strip().split()[0].split("@")[0] == "/cancel":
        ADMIN_STATES.pop(uid, None)
        await message.reply_text("❌ Broadcast റദ്ദാക്കി.", reply_markup=main_kb(get_settings()))
        return
    if message.text and message.text.strip().startswith("/"):
        await message.reply_text("⚠️ Command അല്ല, അയക്കേണ്ട post അയക്കുക. നിർത്താൻ `/cancel`.")
        return

    ADMIN_STATES.pop(uid, None)
    try:
        total = users_col.count_documents({})
        await message.reply_text(
            f"⏳ Broadcast ആരംഭിക്കുന്നു...\\n👥 Registered users: `{total}`"
        )
    except Exception as e:
        print(f"[BROADCAST COUNT ERROR] {e}", flush=True)
        total = 0

    sent = failed = blocked = 0
    cursor = users_col.find({}, {"_id": 1})
    for row in cursor:
        target_id = row.get("_id")
        if not target_id:
            continue
        try:
            await client.copy_message(
                chat_id=int(target_id),
                from_chat_id=message.chat.id,
                message_id=message.id,
            )
            sent += 1
        except FloodWait as e:
            await asyncio.sleep(e.value + 1)
            try:
                await client.copy_message(
                    chat_id=int(target_id),
                    from_chat_id=message.chat.id,
                    message_id=message.id,
                )
                sent += 1
            except Exception as retry_error:
                failed += 1
                if "blocked" in str(retry_error).lower():
                    blocked += 1
        except Exception as e:
            failed += 1
            if "blocked" in str(e).lower() or "deactivated" in str(e).lower():
                blocked += 1
            print(f"[BROADCAST ERROR] user={target_id}: {type(e).__name__}: {e}", flush=True)
        if (sent + failed) % 20 == 0:
            await asyncio.sleep(1)

    await message.reply_text(
        "✅ **Broadcast പൂർത്തിയായി!**\\n\\n"
        f"📨 Sent: `{sent}`\\n"
        f"❌ Failed: `{failed}`\\n"
        f"🚫 Blocked / Deactivated (approx): `{blocked}`",
        reply_markup=main_kb(get_settings()),
    )


# ---------------- STARTUP CHANNEL CHECK ----------------
async def warmup_channels():
    cfg = get_settings()
    chs = (cfg.get("request_channels") or []) + (cfg.get("join_channels") or [])
    for ch in chs:
        cid = ch.get("chat_id")
        if cid is None:
            continue
        try:
            chat = await main_bot.get_chat(int(cid))
            is_admin = await main_bot_is_channel_admin(int(cid))
            if is_admin:
                print(f"[CHANNEL OK] {cid} -> {chat.title} (main bot is admin)", flush=True)
            else:
                print(
                    f"[CHANNEL WARNING] {cid} -> {chat.title}: MAIN BOT IS NOT ADMIN. "
                    "Membership checks may be UNKNOWN; add main bot as channel admin.",
                    flush=True,
                )
        except Exception as e:
            print(f"[CHANNEL ERROR] {cid}: {e} (Main bot-ne ee channel-il ADMIN aakkuka)", flush=True)
    try:
        await main_bot.get_chat(DB_CHANNEL_ID)
        print("[MAIN BOT] DB channel OK", flush=True)
    except Exception as e:
        print(f"[MAIN BOT] DB channel ERROR: {e} (Batch link-nu main bot DB channel-il admin venam)", flush=True)


# ---------------- RUN ----------------
async def main():
    global _worker_task
    start_health_server()
    await main_bot.start()
    await get_main_bot_username()

    cfg = get_settings()
    token = cfg.get("file_bot_token") or FILE_BOT_TOKEN
    try:
        await start_file_bot(token)
    except Exception as e:
        print(f"[FILE BOT] Saved token fail: {e}", flush=True)
        if token != FILE_BOT_TOKEN:
            await start_file_bot(FILE_BOT_TOKEN)
            save_settings({"file_bot_token": None})
        else:
            raise

    await warmup_channels()
    _worker_task = asyncio.create_task(auto_delete_worker())
    print("Both bots started!", flush=True)
    await idle()
    _worker_task.cancel()
    await main_bot.stop()
    if file_bot:
        await file_bot.stop()


if __name__ == "__main__":
    loop.run_until_complete(main())
