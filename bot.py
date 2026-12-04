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
from pyrogram.errors import MessageNotModified, UserNotParticipant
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
FILE_BOT_TOKEN = required("FILE_BOT_TOKEN")
FILE_BOT_USERNAME = required("FILE_BOT_USERNAME").lstrip("@")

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

try:
    mongo_client.admin.command("ping")
    print("MongoDB connected successfully!", flush=True)
except Exception as e:
    print("MongoDB connection error:", e, flush=True)

try:
    tokens_col.create_index("created_at", expireAfterSeconds=3600)
    del_col.create_index("delete_at")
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
    "mb_style": "bracket_mb",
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
    # Auto delete (minutes, 0 = OFF)
    "file_del_min": 10,
    "search_del_min": 5,
    "get_del_min": 5,
    "file_warn_msg": "⚠️ ഈ ഫയൽ **{time} മിനിറ്റിനുള്ളിൽ** ഡിലീറ്റ് ആകും (Copyright കാരണം). വേഗം Save / Forward ചെയ്യൂ!",
    "file_deleted_msg": "🗑️ Copyright കാരണം ഫയൽ ഡിലീറ്റ് ചെയ്തു. വീണ്ടും വേണമെങ്കിൽ സെർച്ച് ചെയ്യൂ.",
}

# Edit cheyyaavunna text fields: field -> (label, back menu, hint)
TEXT_FIELDS = {
    "start_text": ("Start Msg", "main", "`{user_name}` = user-inte peru.\n"),
    "request_msg": ("Request Msg", "req", ""),
    "req_btn_text": ("Request Button", "req", ""),
    "join_msg": ("Join Msg", "join", ""),
    "join_btn_text": ("Join Button", "join", ""),
    "retry_btn_text": ("Try Again Button", "join", ""),
    "get_file_msg": ("Get File Msg", "get", "`{file_name}` = file-inte peru.\n"),
    "get_file_btn": ("Get File Button", "get", ""),
    "file_warn_msg": ("File Warning Msg", "ad", "`{time}` = minute.\n"),
    "file_deleted_msg": ("File Deleted Msg", "ad", ""),
}

# Number fields (minutes)
NUM_FIELDS = {
    "file_del_min": ("File Auto Delete (min)", "ad"),
    "search_del_min": ("Search Result Auto Delete (min)", "ad"),
    "get_del_min": ("Get File Msg Auto Delete (min)", "ad"),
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


def format_file_size(size_bytes: int, style: str) -> str:
    size_bytes = size_bytes or 0
    mb = size_bytes / (1024 * 1024)
    gb = size_bytes / (1024 * 1024 * 1024)

    if style == "compact_mb":
        return f"{round(mb, 1)}MB"
    if style == "bracket_gb":
        return f"[{round(gb, 2)} GB]"
    if style == "two_dec_gb":
        return f"[{gb:.2f} GB]"
    return f"[{round(mb, 1)} MB]"


# ---------------- CLIENTS ----------------
main_bot = Client(
    "MainSearchBot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=MAIN_BOT_TOKEN,
)

file_bot = Client(
    "FileSenderBot",
    api_id=API_ID,
    api_hash=API_HASH,
    bot_token=FILE_BOT_TOKEN,
)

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
def schedule_delete(bot: str, chat_id: int, msg_ids, minutes: int, notice: dict = None):
    """bot = 'main' / 'file'. minutes 0 aanenkil onnum cheyyilla."""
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
        f"📦 **MB Style:** `{cfg.get('mb_style', 'bracket_mb')}`\n"
        f"📩 **Request:** `{onoff(cfg.get('request_enabled'))}` ({len(cfg.get('request_channels', []))} ch)\n"
        f"➕ **Join:** `{onoff(cfg.get('join_enabled'))}` ({len(cfg.get('join_channels', []))} ch)\n"
        f"⏱️ **Auto Delete:** File `{mins(cfg.get('file_del_min'))}` | "
        f"Search `{mins(cfg.get('search_del_min'))}` | Get File `{mins(cfg.get('get_del_min'))}`"
    )


def main_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Start Msg", callback_data="st_edit:start_text"),
            InlineKeyboardButton("🖼️ Start Photo", callback_data="st_photo"),
        ],
        [
            InlineKeyboardButton("🔘 Start Buttons", callback_data="st_btns_menu"),
            InlineKeyboardButton(f"📦 MB: {cfg.get('mb_style', 'bracket_mb')}", callback_data="st_mb"),
        ],
        [
            InlineKeyboardButton(f"📩 Request ({onoff(cfg.get('request_enabled'))})", callback_data="st_menu:req"),
            InlineKeyboardButton(f"➕ Join ({onoff(cfg.get('join_enabled'))})", callback_data="st_menu:join"),
        ],
        [
            InlineKeyboardButton("🎟️ Get File", callback_data="st_menu:get"),
            InlineKeyboardButton("⏱️ Auto Delete", callback_data="st_menu:ad"),
        ],
        [InlineKeyboardButton("❌ Close", callback_data="st_close")],
    ])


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
        [
            InlineKeyboardButton("🔄 Try Again Button", callback_data="st_edit:retry_btn_text"),
        ],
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
        f"🔘 **Button:** `{cfg.get('get_file_btn')}`\n"
        f"⏱️ **Auto Delete:** `{mins(cfg.get('get_del_min'))}`\n"
        f"💬 **Msg:** {cfg.get('get_file_msg')}"
    )


def get_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Get File Msg", callback_data="st_edit:get_file_msg"),
            InlineKeyboardButton("🔘 Get File Button", callback_data="st_edit:get_file_btn"),
        ],
        [InlineKeyboardButton("⏱️ Auto Delete Time", callback_data="st_num:get_del_min")],
        [InlineKeyboardButton("⬅️ Back", callback_data="st_back")],
    ])


def ad_text(cfg: dict) -> str:
    return (
        "⏱️ **Auto Delete Settings**\n"
        "(`0` = OFF)\n\n"
        f"📁 **File:** `{mins(cfg.get('file_del_min'))}`\n"
        f"🔎 **Search Result:** `{mins(cfg.get('search_del_min'))}`\n"
        f"🎟️ **Get File Msg:** `{mins(cfg.get('get_del_min'))}`\n\n"
        f"⚠️ **Warning Msg:** {cfg.get('file_warn_msg')}\n\n"
        f"🗑️ **Deleted Msg:** {cfg.get('file_deleted_msg')}"
    )


def ad_kb(cfg: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"📁 File: {mins(cfg.get('file_del_min'))}", callback_data="st_num:file_del_min"),
            InlineKeyboardButton(f"🔎 Search: {mins(cfg.get('search_del_min'))}", callback_data="st_num:search_del_min"),
        ],
        [
            InlineKeyboardButton(f"🎟️ Get File: {mins(cfg.get('get_del_min'))}", callback_data="st_num:get_del_min"),
        ],
        [
            InlineKeyboardButton("✏️ Warning Msg", callback_data="st_edit:file_warn_msg"),
            InlineKeyboardButton("✏️ Deleted Msg", callback_data="st_edit:file_deleted_msg"),
        ],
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
    rows = [
        [
            InlineKeyboardButton("➕ Add Button", callback_data="st_btn_add"),
            InlineKeyboardButton("🔄 Reset Default", callback_data="st_btn_default"),
        ],
    ]
    for i, b in enumerate(cfg.get("start_buttons", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Remove: {b.get('text', 'Button')[:25]}", callback_data=f"st_btn_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def menu_view(name: str, cfg: dict):
    if name == "req":
        return req_text(cfg), req_kb(cfg)
    if name == "join":
        return join_text(cfg), join_kb(cfg)
    if name == "get":
        return get_text(cfg), get_kb(cfg)
    if name == "ad":
        return ad_text(cfg), ad_kb(cfg)
    if name == "btns":
        return start_buttons_text(cfg), start_buttons_kb(cfg)
    return main_text(cfg), main_kb(cfg)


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


async def is_channel_member(cid: int, uid: int) -> bool:
    try:
        member = await main_bot.get_chat_member(cid, uid)
    except UserNotParticipant:
        return False
    except Exception as e:
        print(f"[MEMBER CHECK ERROR] chat={cid}, user={uid}: {e}", flush=True)
        return False

    if member.status in {
        ChatMemberStatus.OWNER,
        ChatMemberStatus.ADMINISTRATOR,
        ChatMemberStatus.MEMBER,
    }:
        return True
    if member.status == ChatMemberStatus.RESTRICTED:
        return bool(getattr(member, "is_member", False))
    return False


async def check_request_and_join_access(user_id: int, file_key: str):
    """Returns: (is_allowed, prompt_message, buttons_rows)"""
    cfg = get_settings()
    uid = int(user_id)
    buttons = []
    messages = []

    req_btn = (cfg.get("req_btn_text") or "").strip() or DEFAULT_SETTINGS["req_btn_text"]
    join_btn = (cfg.get("join_btn_text") or "").strip() or DEFAULT_SETTINGS["join_btn_text"]
    retry_btn = (cfg.get("retry_btn_text") or "").strip() or DEFAULT_SETTINGS["retry_btn_text"]

    # 1. JOIN REQUEST CHECK
    if cfg.get("request_enabled"):
        need_req = False
        for ch in cfg.get("request_channels") or []:
            raw_cid = ch.get("chat_id")
            link = (ch.get("link") or "").strip()
            if raw_cid is None or not link:
                continue
            cid = int(raw_cid)
            ok = req_col.find_one({"user_id": uid, "chat_id": cid}) is not None
            if not ok:
                ok = await is_channel_member(cid, uid)
            if not ok:
                need_req = True
                buttons.append([InlineKeyboardButton(req_btn, url=link)])
        if need_req:
            messages.append((cfg.get("request_msg") or "").strip() or DEFAULT_SETTINGS["request_msg"])

    # 2. JOIN CHECK
    if cfg.get("join_enabled"):
        need_join = False
        for ch in cfg.get("join_channels") or []:
            raw_cid = ch.get("chat_id")
            link = (ch.get("link") or "").strip()
            if raw_cid is None or not link:
                continue
            cid = int(raw_cid)
            if not await is_channel_member(cid, uid):
                need_join = True
                buttons.append([InlineKeyboardButton(join_btn, url=link)])
        if need_join:
            messages.append((cfg.get("join_msg") or "").strip() or DEFAULT_SETTINGS["join_msg"])

    if not buttons:
        return True, "", []

    buttons.append([InlineKeyboardButton(retry_btn, callback_data=f"retry:{file_key}")])
    return False, "\n\n".join(messages), buttons


def create_dl_token(user_id: int, file_key: str) -> str:
    token = secrets.token_urlsafe(9)
    tokens_col.insert_one({
        "_id": token,
        "user_id": int(user_id),
        "file_key": file_key,
        "created_at": datetime.now(timezone.utc),
    })
    return token


def get_file_screen(user_id: int, doc: dict):
    cfg = get_settings()
    file_title = doc.get("file_name") or doc.get("title") or "File"
    raw_msg = cfg.get("get_file_msg") or DEFAULT_SETTINGS["get_file_msg"]
    if "{file_name}" in raw_msg:
        text = raw_msg.replace("{file_name}", file_title)
    else:
        text = f"{raw_msg}\n\n**{file_title}**"

    token = create_dl_token(user_id, doc["file_unique_id"])
    btn_label = (cfg.get("get_file_btn") or "").strip() or DEFAULT_SETTINGS["get_file_btn"]
    dl_url = f"https://t.me/{FILE_BOT_USERNAME}?start=dl_{token}"
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(btn_label, url=dl_url)]])
    return text, markup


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

    # ---- Generic text edit ----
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

    # ---- Generic number edit ----
    if data.startswith("st_num:"):
        field = data.split(":", 1)[1]
        if field not in NUM_FIELDS:
            await cq.answer("Unknown field")
            return
        label, back = NUM_FIELDS[field]
        ADMIN_STATES[uid] = {"step": "edit_num", "field": field, "back": back, "data": {}}
        await safe_edit(
            cq.message,
            f"⏱️ **{label}**\n\n**നിലവിൽ:** `{mins(cfg.get(field))}`\n\n"
            "എത്ര മിനിറ്റ് എന്ന് നമ്പർ അയക്കൂ (`0` = OFF, max `1440`), അല്ലെങ്കിൽ `/cancel`:",
        )
        return

    if data == "st_photo":
        ADMIN_STATES[uid] = {"step": "set_start_photo", "data": {}}
        await safe_edit(
            cq.message,
            f"🖼️ **നിലവിലുള്ള Start Photo:** `{cfg.get('start_photo') or 'None'}`\n\nപുതിയ ഫോട്ടോ അയക്കൂ, `none` എന്ന് അയക്കൂ, അല്ലെങ്കിൽ `/cancel`:",
        )
        return

    if data == "st_btns_menu":
        ADMIN_STATES.pop(uid, None)
        await safe_edit(cq.message, start_buttons_text(cfg), start_buttons_kb(cfg))
        return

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
            save_settings({
                "start_buttons": btns,
                "use_default_start_buttons": False if btns else True,
            })
        updated = get_settings()
        await cq.answer("Removed")
        await safe_edit(cq.message, start_buttons_text(updated), start_buttons_kb(updated))
        return

    if data == "st_mb":
        styles = ["bracket_mb", "compact_mb", "bracket_gb", "two_dec_gb"]
        cur = cfg.get("mb_style", "bracket_mb")
        nxt = styles[(styles.index(cur) + 1) % len(styles)] if cur in styles else styles[0]
        save_settings({"mb_style": nxt})
        updated = get_settings()
        await cq.answer(f"MB: {nxt}")
        await safe_edit(cq.message, main_text(updated), main_kb(updated))
        return

    # ---- Request ----
    if data == "st_req_toggle":
        nxt = not bool(cfg.get("request_enabled"))
        save_settings({"request_enabled": nxt})
        updated = get_settings()
        await cq.answer(f"Request {'ON' if nxt else 'OFF'}")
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
        nxt = not bool(cfg.get("join_enabled"))
        save_settings({"join_enabled": nxt})
        updated = get_settings()
        await cq.answer(f"Join {'ON' if nxt else 'OFF'}")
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

    await cq.answer()


# ---------------- TRY AGAIN (main bot DM) ----------------
@main_bot.on_callback_query(filters.regex(r"^retry:"))
async def retry_cb(client, cq):
    if not cq.from_user:
        return
    file_key = cq.data.split(":", 1)[1]
    doc = files_col.find_one({"file_unique_id": file_key})
    if not doc:
        await cq.answer("❌ ഈ ഫയൽ ഇപ്പോൾ ലഭ്യമല്ല.", show_alert=True)
        return

    ok, msg, btns = await check_request_and_join_access(cq.from_user.id, file_key)
    if not ok:
        await cq.answer("⚠️ ഇതുവരെ Request/Join ചെയ്തിട്ടില്ല! ചെയ്തിട്ട് വീണ്ടും Try Again ഞെക്കൂ.", show_alert=True)
        await safe_edit(cq.message, msg, InlineKeyboardMarkup(btns))
        return

    text, markup = get_file_screen(cq.from_user.id, doc)
    await cq.answer("✅ Verified!")
    try:
        await safe_edit(cq.message, text, markup)
        target = cq.message
    except Exception:
        target = await cq.message.reply_text(text, reply_markup=markup)

    cfg = get_settings()
    schedule_delete("main", target.chat.id, [target.id], cfg.get("get_del_min"))


# ---------------- DB FILE INDEXER ----------------
@file_bot.on_message(filters.chat(DB_CHANNEL_ID) & (filters.document | filters.video | filters.audio))
async def index_channel_file(client, message):
    media = message.document or message.video or message.audio
    if not media:
        return

    file_name = getattr(media, "file_name", None) or message.caption or "Untitled_File"
    clean_title = re.sub(r"[._-]+", " ", file_name).strip()

    doc = {
        "file_id": media.file_id,
        "file_unique_id": media.file_unique_id,
        "file_name": file_name,
        "title": clean_title,
        "file_size": media.file_size,
        "msg_id": message.id,
        "chat_id": message.chat.id,
    }
    files_col.update_one({"file_unique_id": media.file_unique_id}, {"$set": doc}, upsert=True)


# ---------------- SEARCH & ADMIN STEP INPUT ----------------
@main_bot.on_message(filters.text & ~filters.command(["start", "help", "settings"]))
async def group_or_admin_text(client, message):
    if not message.from_user or not message.text:
        return

    uid = message.from_user.id
    text = message.text.strip()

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
            updated = get_settings()
            m_text, m_kb = menu_view(state.get("back", "main"), updated)
            await message.reply_text(f"✅ **{TEXT_FIELDS[field][0]}** അപ്ഡേറ്റ് ചെയ്തു!\n\n{m_text}", reply_markup=m_kb)
            return

        if step == "edit_num":
            if not text.isdigit() or not (0 <= int(text) <= 1440):
                await message.reply_text("⚠️ `0` മുതൽ `1440` വരെയുള്ള നമ്പർ അയക്കൂ.")
                return
            field = state["field"]
            save_settings({field: int(text)})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            m_text, m_kb = menu_view(state.get("back", "main"), updated)
            await message.reply_text(f"✅ **{NUM_FIELDS[field][0]}** = `{mins(int(text))}`\n\n{m_text}", reply_markup=m_kb)
            return

        if step == "set_start_photo":
            if text.lower() == "none":
                save_settings({"start_photo": None})
                ADMIN_STATES.pop(uid, None)
                updated = get_settings()
                await message.reply_text("✅ Start Photo നീക്കി!", reply_markup=main_kb(updated))
            else:
                await message.reply_text("⚠️ ഫോട്ടോ അയക്കൂ അല്ലെങ്കിൽ `none` എന്ന് അയക്കൂ.")
            return

        if step == "add_start_btn":
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = text.split("|", 1)
            b_text, b_url = b_text.strip(), b_url.strip()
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

        if step == "req_link":
            if not text.startswith("https://t.me/"):
                await message.reply_text("⚠️ `https://t.me/+...` എന്ന ലിങ്ക് അയക്കൂ.")
                return
            payload["link"] = text
            state["step"] = "req_id"
            await message.reply_text("🆔 ഇനി Request Channel-ന്റെ **Channel ID** (`-100...`) അയക്കൂ:")
            return

        if step == "req_id":
            try:
                cid = int(text)
            except ValueError:
                await message.reply_text("⚠️ ശരിയായ Channel ID (`-100...`) നമ്പർ ആയി അയക്കൂ.")
                return
            chs = list(cfg.get("request_channels", []))
            chs.append({"link": payload["link"], "chat_id": cid})
            save_settings({"request_channels": chs, "request_enabled": True})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Request Channel ആഡ് ചെയ്തു!\n\n" + req_text(updated), reply_markup=req_kb(updated))
            return

        if step == "join_link":
            if not text.startswith("https://t.me/"):
                await message.reply_text("⚠️ `https://t.me/...` എന്ന ലിങ്ക് അയക്കൂ.")
                return
            payload["link"] = text
            state["step"] = "join_id"
            await message.reply_text("🆔 ഇനി Join Channel-ന്റെ **Channel ID** (`-100...`) അയക്കൂ:")
            return

        if step == "join_id":
            try:
                cid = int(text)
            except ValueError:
                await message.reply_text("⚠️ ശരിയായ Channel ID (`-100...`) നമ്പർ ആയി അയക്കൂ.")
                return
            chs = list(cfg.get("join_channels", []))
            chs.append({"link": payload["link"], "chat_id": cid})
            save_settings({"join_channels": chs, "join_enabled": True})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Join Channel ആഡ് ചെയ്തു!\n\n" + join_text(updated), reply_markup=join_kb(updated))
            return

        return

    # ---------- File search (group + private) ----------
    if len(text) < 2 or text.startswith("/"):
        return

    cfg = get_settings()
    words = [re.escape(w) for w in text.split() if w]
    pattern = ".*".join(words)
    results = list(
        files_col.find({"title": {"$regex": pattern, "$options": "i"}}).limit(10)
    )

    if not results:
        if message.chat.type == ChatType.PRIVATE:
            sent = await message.reply_text("😕 ഫയൽ കിട്ടിയില്ല. സ്പെല്ലിംഗ് ഒന്ന് ചെക്ക് ചെയ്യൂ.")
            schedule_delete("main", sent.chat.id, [sent.id], cfg.get("search_del_min"))
        return

    main_user = await get_main_bot_username()
    style = cfg.get("mb_style", "bracket_mb")
    buttons = []
    for f in results:
        size = format_file_size(f.get("file_size"), style)
        label = f"{size} {f.get('title', 'File')}"[:60]
        buttons.append([
            InlineKeyboardButton(
                label,
                url=f"https://t.me/{main_user}?start=file_{f['file_unique_id']}",
            )
        ])

    sent = await message.reply_text(
        f"🔎 **{text}** — {len(results)} result(s)",
        reply_markup=InlineKeyboardMarkup(buttons),
        quote=True,
    )
    schedule_delete("main", sent.chat.id, [sent.id], cfg.get("search_del_min"))


# ---------------- ADMIN START PHOTO INPUT ----------------
@main_bot.on_message(filters.private & filters.photo)
async def admin_photo_input(client, message):
    uid = message.from_user.id if message.from_user else 0
    state = ADMIN_STATES.get(uid)
    if uid not in ADMIN_IDS or not state or state.get("step") != "set_start_photo":
        return
    save_settings({"start_photo": message.photo.file_id})
    ADMIN_STATES.pop(uid, None)
    updated = get_settings()
    await message.reply_text("✅ Start Photo അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_kb(updated))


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
    arg = message.command[1] if len(message.command) > 1 else ""

    if arg.startswith("file_") and message.chat.type == ChatType.PRIVATE and message.from_user:
        file_key = arg[len("file_"):]
        doc = files_col.find_one({"file_unique_id": file_key})
        if not doc:
            await message.reply_text("❌ ഈ ഫയൽ ഇപ്പോൾ ലഭ്യമല്ല.")
            return

        ok, msg, btns = await check_request_and_join_access(message.from_user.id, file_key)
        if not ok:
            await message.reply_text(msg, reply_markup=InlineKeyboardMarkup(btns))
            return

        text, markup = get_file_screen(message.from_user.id, doc)
        sent = await message.reply_text(text, reply_markup=markup)
        cfg = get_settings()
        schedule_delete("main", sent.chat.id, [sent.id], cfg.get("get_del_min"))
        return

    await send_start_message(message)


# ---------------- FILE BOT /START (file mathram) ----------------
@file_bot.on_message(filters.private & filters.command("start"))
async def file_bot_start(client, message):
    arg = message.command[1] if len(message.command) > 1 else ""
    main_user = await get_main_bot_username()

    if not arg.startswith("dl_"):
        await message.reply_text(
            f"👋 ഫയൽ കിട്ടാൻ @{main_user} ൽ അല്ലെങ്കിൽ ഗ്രൂപ്പിൽ ഫയലിന്റെ പേര് സെർച്ച് ചെയ്യൂ."
        )
        return

    token = arg[len("dl_"):]
    tok = tokens_col.find_one({"_id": token})
    if not tok or not message.from_user or tok.get("user_id") != message.from_user.id:
        await message.reply_text(
            f"⚠️ ഈ ലിങ്ക് കാലാവധി കഴിഞ്ഞു / നിങ്ങളുടേതല്ല. @{main_user} ൽ നിന്ന് വീണ്ടും എടുക്കൂ."
        )
        return

    doc = files_col.find_one({"file_unique_id": tok["file_key"]})
    if not doc:
        await message.reply_text("❌ ഈ ഫയൽ ഇപ്പോൾ ലഭ്യമല്ല.")
        return

    sent = None
    try:
        sent = await client.send_cached_media(
            chat_id=message.chat.id,
            file_id=doc["file_id"],
            caption=f"**{doc.get('file_name', '')}**",
        )
    except Exception as e:
        print(f"Send file error: {e}", flush=True)
        try:
            sent = await client.copy_message(message.chat.id, doc["chat_id"], doc["msg_id"])
        except Exception as e2:
            print(f"Copy file error: {e2}", flush=True)
            await message.reply_text("⚠️ ഫയൽ അയക്കാൻ പറ്റിയില്ല. കുറച്ച് കഴിഞ്ഞ് ശ്രമിക്കൂ.")
            return

    # ---- File auto delete ----
    cfg = get_settings()
    del_min = as_int(cfg.get("file_del_min"))
    if sent and del_min > 0:
        warn_raw = cfg.get("file_warn_msg") or DEFAULT_SETTINGS["file_warn_msg"]
        warn_text = warn_raw.replace("{time}", str(del_min))
        deleted_text = cfg.get("file_deleted_msg") or DEFAULT_SETTINGS["file_deleted_msg"]
        warn_id = None
        try:
            warn = await sent.reply_text(warn_text, quote=True)
            warn_id = warn.id
        except Exception as e:
            print(f"Warn msg error: {e}", flush=True)
        schedule_delete(
            "file",
            message.chat.id,
            [sent.id],
            del_min,
            notice={"msg_id": warn_id, "text": deleted_text},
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
            print(f"[CHANNEL OK] {cid} -> {chat.title}", flush=True)
        except Exception as e:
            print(f"[CHANNEL ERROR] {cid}: {e}  (Main bot-ne ee channel-il ADMIN aakkuka)", flush=True)


# ---------------- RUN ----------------
async def main():
    global _worker_task
    start_health_server()
    await main_bot.start()
    await file_bot.start()
    await get_main_bot_username()
    await warmup_channels()
    _worker_task = asyncio.create_task(auto_delete_worker())
    print("Both bots started!", flush=True)
    await idle()
    _worker_task.cancel()
    await main_bot.stop()
    await file_bot.stop()


if __name__ == "__main__":
    loop.run_until_complete(main())
