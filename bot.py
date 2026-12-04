import asyncio
import os
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from pymongo import MongoClient

# Python 3.12+ / 3.14: Pyrogram import cheyyunnathinu munpe oru event loop undaakkanam.
# Aa athe loop thanne avasanam run_until_complete-il use cheyyanam (asyncio.run alla).
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import UserNotParticipant
from pyrogram.types import (
    ChatJoinRequest,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


# ---------------- CONFIG (ellam Koyeb Environment Variables-il idanam) ----------------
def required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"Environment variable '{name}' set cheythittilla.")
    return value


API_ID = int(required("API_ID"))
API_HASH = required("API_HASH")

MAIN_BOT_TOKEN = required("MAIN_BOT_TOKEN")
FILE_BOT_TOKEN = required("FILE_BOT_TOKEN")
FILE_BOT_USERNAME = required("FILE_BOT_USERNAME")  # @ illathe

MONGO_URI = required("MONGO_URI")
DB_NAME = os.getenv("DB_NAME", "FcsonicBotDB")

DB_CHANNEL_ID = int(required("DB_CHANNEL_ID"))
REQ_CHANNEL_ID_ENV = os.getenv("REQ_CHANNEL_ID")
DEFAULT_REQ_CHANNEL_ID = int(REQ_CHANNEL_ID_ENV) if REQ_CHANNEL_ID_ENV else None

START_IMAGE = os.getenv("START_IMAGE", "img/startingimg.jpg")
MAIN_CHANNEL_URL = os.getenv("MAIN_CHANNEL_URL", "https://t.me/")
UPDATE_CHANNEL_URL = os.getenv("UPDATE_CHANNEL_URL", "https://t.me/")

# Admin User ID (only this user can use /settings)
ADMIN_IDS = {1841239906}
# ---------------------------------------------------------------------------------------


# ---------------- HEALTH SERVER (Koyeb port 8000) ----------------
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

try:
    mongo_client.admin.command("ping")
    print("MongoDB connected successfully!", flush=True)
except Exception as e:
    print("MongoDB connection error:", e, flush=True)


DEFAULT_SETTINGS = {
    "_id": "main_config",
    "start_text": (
        "👋 **Hey {user_name}!** 💙 **A SUPER-FAST FILE SEARCH BOT**\n"
        "**FILE-INTE PERU TYPE CHEYYUKA, FILE KITTUM**\n"
        "**ADD ME TO YOUR GROUP TO SEE MY FEATURES** ✨"
    ),
    "start_photo": START_IMAGE,  # local path or Telegram file_id or None
    "start_buttons": [],  # [{"text": "...", "url": "..."}]
    "use_default_start_buttons": True,
    "mb_style": "bracket_mb",  # "bracket_mb" -> [120.5 MB], "compact_mb" -> 120.5MB, "bracket_gb" -> [1.2 GB], "two_dec_gb" -> 1.20 GB
    # Request section (separate from Join)
    "request_enabled": bool(DEFAULT_REQ_CHANNEL_ID),
    "request_channels": (
        [{"link": UPDATE_CHANNEL_URL, "chat_id": DEFAULT_REQ_CHANNEL_ID}]
        if DEFAULT_REQ_CHANNEL_ID
        else []
    ),
    # Join section (separate from Request)
    "join_enabled": False,
    "join_channels": [],  # [{"link": "https://t.me/...", "chat_id": -100...}]
}


def get_settings() -> dict:
    doc = settings_col.find_one({"_id": "main_config"})
    if not doc:
        settings_col.insert_one(DEFAULT_SETTINGS.copy())
        return DEFAULT_SETTINGS.copy()
    merged = DEFAULT_SETTINGS.copy()
    merged.update(doc)
    return merged


def save_settings(updates: dict):
    settings_col.update_one({"_id": "main_config"}, {"$set": updates}, upsert=True)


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
ADMIN_STATES = {}  # {admin_id: {"step": "...", "data": {}}}


async def get_main_bot_username(client) -> str:
    global _cached_main_username
    if not _cached_main_username:
        me = await client.get_me()
        _cached_main_username = me.username
    return _cached_main_username


# ---------------- SETTINGS KEYBOARDS ----------------
def settings_main_keyboard(cfg: dict) -> InlineKeyboardMarkup:
    req_badge = "ON ✅" if cfg.get("request_enabled") else "OFF ❌"
    join_badge = "ON ✅" if cfg.get("join_enabled") else "OFF ❌"
    mb_style = cfg.get("mb_style", "bracket_mb")

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Start Msg", callback_data="st_msg"),
            InlineKeyboardButton("🖼️ Start Photo", callback_data="st_photo"),
        ],
        [
            InlineKeyboardButton("🔘 Start Buttons", callback_data="st_btns"),
            InlineKeyboardButton(f"📦 MB Style: {mb_style}", callback_data="st_mb"),
        ],
        [
            InlineKeyboardButton(f"📩 Request ({req_badge})", callback_data="st_req_menu"),
            InlineKeyboardButton(f"➕ Join ({join_badge})", callback_data="st_join_menu"),
        ],
        [
            InlineKeyboardButton("📋 View Config", callback_data="st_view"),
            InlineKeyboardButton("❌ Close", callback_data="st_close"),
        ],
    ])


def request_channel_keyboard(cfg: dict) -> InlineKeyboardMarkup:
    enabled = bool(cfg.get("request_enabled"))
    rows = [
        [
            InlineKeyboardButton(
                f"Request Mode: {'ON ✅' if enabled else 'OFF ❌'}",
                callback_data="st_req_toggle",
            ),
            InlineKeyboardButton("➕ Add Request Ch", callback_data="st_req_add"),
        ]
    ]
    for idx, ch in enumerate(cfg.get("request_channels", [])):
        rows.append([
            InlineKeyboardButton(
                f"🗑️ Del Req #{idx + 1} ({ch.get('chat_id')})",
                callback_data=f"st_req_del:{idx}",
            )
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def join_channel_keyboard(cfg: dict) -> InlineKeyboardMarkup:
    enabled = bool(cfg.get("join_enabled"))
    rows = [
        [
            InlineKeyboardButton(
                f"Join Mode: {'ON ✅' if enabled else 'OFF ❌'}",
                callback_data="st_join_toggle",
            ),
            InlineKeyboardButton("➕ Add Join Ch", callback_data="st_join_add"),
        ]
    ]
    for idx, ch in enumerate(cfg.get("join_channels", [])):
        rows.append([
            InlineKeyboardButton(
                f"🗑️ Del Join #{idx + 1} ({ch.get('chat_id')})",
                callback_data=f"st_join_del:{idx}",
            )
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


# ---------------- JOIN REQUEST TRACKING & ACCESS CHECK ----------------
@main_bot.on_chat_join_request()
async def handle_join_request(client, join_request: ChatJoinRequest):
    if not join_request.from_user:
        return
    user_id = join_request.from_user.id
    chat_id = join_request.chat.id
    print(f"Join request from: {user_id} in chat: {chat_id}", flush=True)
    req_col.update_one(
        {"user_id": user_id, "chat_id": chat_id},
        {"$set": {"user_id": user_id, "chat_id": chat_id, "status": "requested"}},
        upsert=True,
    )


async def check_request_and_join_access(
    client, user_id: int, retry_url: str
) -> tuple[bool, list[list[InlineKeyboardButton]]]:
    """
    Returns (is_allowed, buttons_rows).
    Request and Join are completely separate and can each be toggled ON/OFF.
    """
    cfg = get_settings()
    buttons: list[list[InlineKeyboardButton]] = []

    # 1. Request check (only if enabled)
    if cfg.get("request_enabled"):
        for ch in cfg.get("request_channels", []):
            cid = ch.get("chat_id")
            link = ch.get("link") or UPDATE_CHANNEL_URL
            already_req = req_col.find_one({"user_id": user_id, "chat_id": cid}) is not None
            if not already_req:
                buttons.append([InlineKeyboardButton("📩 Request Channel", url=link)])

    # 2. Join check (only if enabled; user must actually be a member)
    if cfg.get("join_enabled"):
        for ch in cfg.get("join_channels", []):
            cid = ch.get("chat_id")
            link = ch.get("link") or MAIN_CHANNEL_URL
            is_member = False
            try:
                member = await client.get_chat_member(cid, user_id)
                if member.status in {
                    ChatMemberStatus.OWNER,
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.MEMBER,
                }:
                    is_member = True
            except UserNotParticipant:
                is_member = False
            except Exception as e:
                print(f"Join get_chat_member error ({cid}): {e}", flush=True)
                is_member = False

            if not is_member:
                buttons.append([InlineKeyboardButton("➕ Join Channel", url=link)])

    if not buttons:
        return True, []

    buttons.append([InlineKeyboardButton("🔄 Try Again", url=retry_url)])
    return False, buttons


# ---------------- ADMIN /SETTINGS COMMAND & HANDLERS ----------------
@main_bot.on_message(filters.private & filters.command("settings"))
async def open_settings_panel(client, message):
    if not message.from_user or message.from_user.id not in ADMIN_IDS:
        await message.reply_text("⛔ ഈ സെറ്റിംഗ്സ് ആക്സസ് ചെയ്യാൻ നിങ്ങൾക്ക് അനുമതിയില്ല.")
        return

    ADMIN_STATES.pop(message.from_user.id, None)
    cfg = get_settings()
    await message.reply_text(
        "⚙️ **Bot Settings Panel**\nതാഴെയുള്ള ബട്ടണുകൾ വഴി live ആയി മാറ്റാം:",
        reply_markup=settings_main_keyboard(cfg),
    )


@main_bot.on_callback_query(filters.regex(r"^st_"))
async def settings_callback_handler(client, callback_query):
    uid = callback_query.from_user.id if callback_query.from_user else 0
    if uid not in ADMIN_IDS:
        await callback_query.answer("Admin മാത്രം!", show_alert=True)
        return

    data = callback_query.data
    cfg = get_settings()

    if data == "st_close":
        ADMIN_STATES.pop(uid, None)
        await callback_query.message.delete()
        return

    if data == "st_back":
        ADMIN_STATES.pop(uid, None)
        await callback_query.message.edit_text(
            "⚙️ **Bot Settings Panel**\nതാഴെയുള്ള ബട്ടണുകൾ വഴി live ആയി മാറ്റാം:",
            reply_markup=settings_main_keyboard(cfg),
        )
        return

    if data == "st_view":
        req_chs = cfg.get("request_channels", [])
        join_chs = cfg.get("join_channels", [])
        text = (
            "📋 **Current Bot Settings**\n\n"
            f"• **Request Mode:** {'ON ✅' if cfg.get('request_enabled') else 'OFF ❌'} ({len(req_chs)} ch)\n"
            f"• **Join Mode:** {'ON ✅' if cfg.get('join_enabled') else 'OFF ❌'} ({len(join_chs)} ch)\n"
            f"• **MB Style:** `{cfg.get('mb_style')}`\n"
            f"• **Start Photo:** `{'Set' if cfg.get('start_photo') else 'None'}`\n"
            f"• **Custom Start Buttons:** `{len(cfg.get('start_buttons', []))}`"
        )
        await callback_query.message.edit_text(text, reply_markup=settings_main_keyboard(cfg))
        return

    if data == "st_msg":
        ADMIN_STATES[uid] = {"step": "set_start_msg", "data": {}}
        await callback_query.message.edit_text(
            "✏️ പുതിയ **Start Message** അയക്കൂ (`{user_name}` എന്ന് ഉപയോഗിക്കാം).\n"
            "റദ്ദാക്കാൻ `/cancel` അയക്കുക."
        )
        return

    if data == "st_photo":
        ADMIN_STATES[uid] = {"step": "set_start_photo", "data": {}}
        await callback_query.message.edit_text(
            "🖼️ പുതിയ **Start Photo** അയക്കൂ.\n"
            "ഫോട്ടോ ഒഴിവാക്കാൻ `none` എന്ന് അയക്കുക അല്ലെങ്കിൽ `/cancel` അയക്കുക."
        )
        return

    if data == "st_btns":
        ADMIN_STATES[uid] = {"step": "set_start_btns", "data": {}}
        await callback_query.message.edit_text(
            "🔘 ഓരോ വരിയിലും `Button Text | https://link` എന്ന രീതിയിൽ Start Buttons അയക്കൂ.\n"
            "Default buttons-ലേക്ക് മാറാൻ `default` എന്ന് അയക്കുക; എല്ലാം നീക്കാൻ `clear` എന്ന് അയക്കുക."
        )
        return

    if data == "st_mb":
        styles = ["bracket_mb", "compact_mb", "bracket_gb", "two_dec_gb"]
        cur = cfg.get("mb_style", "bracket_mb")
        nxt = styles[(styles.index(cur) + 1) % len(styles)] if cur in styles else styles[0]
        save_settings({"mb_style": nxt})
        await callback_query.answer(f"MB Style: {nxt}")
        await callback_query.message.edit_text(
            "⚙️ **Bot Settings Panel**",
            reply_markup=settings_main_keyboard(get_settings()),
        )
        return

    # ---- Request Menu ----
    if data == "st_req_menu":
        await callback_query.message.edit_text(
            "📩 **Request Channel Settings**\nയൂസർ join request അയച്ചാൽ മതി (approve ആയില്ലെങ്കിലും).",
            reply_markup=request_channel_keyboard(cfg),
        )
        return

    if data == "st_req_toggle":
        new_state = not bool(cfg.get("request_enabled"))
        save_settings({"request_enabled": new_state})
        await callback_query.answer(f"Request {'ON' if new_state else 'OFF'}")
        await callback_query.message.edit_text(
            "📩 **Request Channel Settings**",
            reply_markup=request_channel_keyboard(get_settings()),
        )
        return

    if data == "st_req_add":
        ADMIN_STATES[uid] = {"step": "req_add_link", "data": {}}
        await callback_query.message.edit_text(
            "🔗 പ്രൈവറ്റ് ചാനലിന്റെ **Request Link** (`https://t.me/+...`) അയക്കൂ\n"
            "(റദ്ദാക്കാൻ `/cancel` അയക്കുക):"
        )
        return

    if data.startswith("st_req_del:"):
        idx = int(data.split(":", 1)[1])
        chs = list(cfg.get("request_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"request_channels": chs})
        await callback_query.answer("Removed")
        await callback_query.message.edit_text(
            "📩 **Request Channel Settings**",
            reply_markup=request_channel_keyboard(get_settings()),
        )
        return

    # ---- Join Menu ----
    if data == "st_join_menu":
        await callback_query.message.edit_text(
            "➕ **Join Channel Settings**\nയൂസർ ചാനലിൽ join ചെയ്തിരിക്കണം.",
            reply_markup=join_channel_keyboard(cfg),
        )
        return

    if data == "st_join_toggle":
        new_state = not bool(cfg.get("join_enabled"))
        save_settings({"join_enabled": new_state})
        await callback_query.answer(f"Join {'ON' if new_state else 'OFF'}")
        await callback_query.message.edit_text(
            "➕ **Join Channel Settings**",
            reply_markup=join_channel_keyboard(get_settings()),
        )
        return

    if data == "st_join_add":
        ADMIN_STATES[uid] = {"step": "join_add_link", "data": {}}
        await callback_query.message.edit_text(
            "🔗 Join ചെയ്യേണ്ട ചാനലിന്റെ **Link** (`https://t.me/...`) അയക്കൂ\n"
            "(റദ്ദാക്കാൻ `/cancel` അയക്കുക):"
        )
        return

    if data.startswith("st_join_del:"):
        idx = int(data.split(":", 1)[1])
        chs = list(cfg.get("join_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"join_channels": chs})
        await callback_query.answer("Removed")
        await callback_query.message.edit_text(
            "➕ **Join Channel Settings**",
            reply_markup=join_channel_keyboard(get_settings()),
        )
        return


@main_bot.on_message(
    filters.private & ~filters.command(["start", "help", "settings"]),
    group=-1,
)
async def admin_step_listener(client, message):
    if not message.from_user:
        return
    uid = message.from_user.id
    if uid not in ADMIN_IDS or uid not in ADMIN_STATES:
        return

    if message.text and message.text.strip() == "/cancel":
        ADMIN_STATES.pop(uid, None)
        await message.reply_text("❌ റദ്ദാക്കി.", reply_markup=settings_main_keyboard(get_settings()))
        message.stop_propagation()
        return

    state = ADMIN_STATES[uid]
    step = state["step"]
    payload = state["data"]
    cfg = get_settings()

    if step == "set_start_msg" and message.text:
        save_settings({"start_text": message.text})
        ADMIN_STATES.pop(uid, None)
        await message.reply_text("✅ Start Message അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=settings_main_keyboard(get_settings()))
        message.stop_propagation()

    elif step == "set_start_photo":
        if message.photo:
            save_settings({"start_photo": message.photo.file_id})
            ADMIN_STATES.pop(uid, None)
            await message.reply_text("✅ Start Photo അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=settings_main_keyboard(get_settings()))
        elif message.text and message.text.strip().lower() == "none":
            save_settings({"start_photo": None})
            ADMIN_STATES.pop(uid, None)
            await message.reply_text("✅ Start Photo നീക്കി!", reply_markup=settings_main_keyboard(get_settings()))
        else:
            await message.reply_text("⚠️ ഒരു Photo അയക്കൂ അല്ലെങ്കിൽ `none` എന്ന് അയക്കൂ.")
        message.stop_propagation()

    elif step == "set_start_btns" and message.text:
        raw = message.text.strip()
        if raw.lower() == "default":
            save_settings({"start_buttons": [], "use_default_start_buttons": True})
            ADMIN_STATES.pop(uid, None)
            await message.reply_text("✅ Default Start Buttons സെറ്റ് ചെയ്തു!", reply_markup=settings_main_keyboard(get_settings()))
        elif raw.lower() == "clear":
            save_settings({"start_buttons": [], "use_default_start_buttons": False})
            ADMIN_STATES.pop(uid, None)
            await message.reply_text("✅ എല്ലാ Start Buttons-ഉം നീക്കി!", reply_markup=settings_main_keyboard(get_settings()))
        else:
            btns = []
            for line in raw.splitlines():
                if "|" in line:
                    b_text, b_url = line.split("|", 1)
                    btns.append({"text": b_text.strip(), "url": b_url.strip()})
            save_settings({"start_buttons": btns, "use_default_start_buttons": False})
            ADMIN_STATES.pop(uid, None)
            await message.reply_text(f"✅ {len(btns)} Start Buttons സേവ് ചെയ്തു!", reply_markup=settings_main_keyboard(get_settings()))
        message.stop_propagation()

    elif step == "req_add_link" and message.text:
        payload["link"] = message.text.strip()
        state["step"] = "req_add_id"
        await message.reply_text("🆔 ഇനി ആ Request Channel-ന്റെ **Channel ID** (`-100...`) അയക്കൂ:")
        message.stop_propagation()

    elif step == "req_add_id" and message.text:
        try:
            cid = int(message.text.strip())
        except ValueError:
            await message.reply_text("⚠️ ശരിയായ Channel ID (`-100...`) നമ്പർ ആയി അയക്കൂ.")
            message.stop_propagation()
            return

        chs = list(cfg.get("request_channels", []))
        chs.append({"link": payload["link"], "chat_id": cid})
        save_settings({"request_channels": chs, "request_enabled": True})
        ADMIN_STATES.pop(uid, None)
        await message.reply_text(
            "✅ Request Channel ആഡ് ചെയ്തു (Request Mode ON)!",
            reply_markup=request_channel_keyboard(get_settings()),
        )
        message.stop_propagation()

    elif step == "join_add_link" and message.text:
        payload["link"] = message.text.strip()
        state["step"] = "join_add_id"
        await message.reply_text("🆔 ഇനി ആ Join Channel-ന്റെ **Channel ID** (`-100...`) അയക്കൂ:")
        message.stop_propagation()

    elif step == "join_add_id" and message.text:
        try:
            cid = int(message.text.strip())
        except ValueError:
            await message.reply_text("⚠️ ശരിയായ Channel ID (`-100...`) നമ്പർ ആയി അയക്കൂ.")
            message.stop_propagation()
            return

        chs = list(cfg.get("join_channels", []))
        chs.append({"link": payload["link"], "chat_id": cid})
        save_settings({"join_channels": chs, "join_enabled": True})
        ADMIN_STATES.pop(uid, None)
        await message.reply_text(
            "✅ Join Channel ആഡ് ചെയ്തു (Join Mode ON)!",
            reply_markup=join_channel_keyboard(get_settings()),
        )
        message.stop_propagation()


# 2. DB channel-il varunna files auto-save cheyyaan (File Bot)
@file_bot.on_message(
    filters.chat(DB_CHANNEL_ID) & (filters.document | filters.video | filters.audio)
)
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

    files_col.update_one(
        {"file_unique_id": media.file_unique_id},
        {"$set": doc},
        upsert=True,
    )
    print(f"Indexed: {file_name}", flush=True)


# 3. Group & DM-il file search cheyyumbol buttons kaanikkaan (Main Bot)
@main_bot.on_message(filters.text & ~filters.command(["start", "help", "settings"]))
async def group_search(client, message):
    if not message.text:
        return

    text = message.text.strip()
    if text.startswith("/") or len(text) < 2:
        return

    cfg = get_settings()
    mb_style = cfg.get("mb_style", "bracket_mb")

    regex = {"$regex": re.escape(text), "$options": "i"}
    results = list(
        files_col.find({"$or": [{"title": regex}, {"file_name": regex}]}).limit(8)
    )

    if not results:
        if message.chat.type.name == "PRIVATE":
            await message.reply_text(f"❌ `{text}` enna perilulla file kandilla.")
        return

    main_username = await get_main_bot_username(client)
    buttons = []
    for item in results:
        size_label = format_file_size(item.get("file_size") or 0, mb_style)
        title_text = (item.get("title") or item.get("file_name") or "File")[:35]
        label = f"📁 {title_text} {size_label}"
        deep_link = f"https://t.me/{main_username}?start=get_{item['file_unique_id']}"
        buttons.append([InlineKeyboardButton(label, url=deep_link)])

    await message.reply_text(
        f"**Search Results for:** `{text}`",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


# 4. Main Bot /start: photo + caption + inline buttons + request/join checks
@main_bot.on_message(filters.private & filters.command("start"))
async def main_start_handler(client, message):
    if not message.from_user:
        return

    user_id = message.from_user.id
    args = message.command[1] if len(message.command) > 1 else None
    print("Main bot DM /start from:", user_id, message.command, flush=True)

    if args and args.startswith("get_"):
        unique_id = args.replace("get_", "", 1)
        main_username = await get_main_bot_username(client)
        retry_url = f"https://t.me/{main_username}?start={args}"

        allowed, req_join_rows = await check_request_and_join_access(client, user_id, retry_url)
        if not allowed:
            await message.reply_text(
                "⚠️ File kittaan munpu താഴെ കാണുന്ന channel-കളിൽ ആവശ്യമായ Request / Join പൂർത്തിയാക്കി **Try Again** ക്ലിക്ക് ചെയ്യുക.",
                reply_markup=InlineKeyboardMarkup(req_join_rows),
            )
            return

        file_doc = files_col.find_one({"file_unique_id": unique_id})
        if not file_doc:
            await message.reply_text("❌ File database-il kandilla.")
            return

        download_url = f"https://t.me/{FILE_BOT_USERNAME}?start=dl_{unique_id}"
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("⬇️ Download File", url=download_url)]]
        )
        await message.reply_text(
            f"✅ Verification complete!\nFile download cheyyaan thazhe ulla **Download** button click cheyyuka:\n\n**{file_doc.get('title', 'File')}**",
            reply_markup=keyboard,
        )
        return

    cfg = get_settings()
    main_username = await get_main_bot_username(client)
    user_name = message.from_user.first_name or "there"

    raw_caption = cfg.get("start_text") or DEFAULT_SETTINGS["start_text"]
    try:
        caption_text = raw_caption.format(user_name=user_name)
    except Exception:
        caption_text = raw_caption

    custom_btns = cfg.get("start_buttons", [])
    if custom_btns:
        btn_rows = [
            [InlineKeyboardButton(b["text"], url=b["url"])]
            for b in custom_btns
            if b.get("text") and b.get("url")
        ]
        buttons = InlineKeyboardMarkup(btn_rows) if btn_rows else None
    elif cfg.get("use_default_start_buttons", True):
        buttons = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "➕ ADD ME TO YOUR GROUP ➕",
                        url=f"https://t.me/{main_username}?startgroup=true",
                    )
                ],
                [
                    InlineKeyboardButton("📁 MAIN CHANNEL 📁", url=MAIN_CHANNEL_URL),
                    InlineKeyboardButton("📢 UPDATE CHANNEL 📢", url=UPDATE_CHANNEL_URL),
                ],
                [
                    InlineKeyboardButton("⚙️ COMMANDS ⚙️", callback_data="show_commands"),
                    InlineKeyboardButton("🔍 SEARCH 🔍", callback_data="show_search"),
                ],
            ]
        )
    else:
        buttons = None

    start_photo = cfg.get("start_photo")
    if start_photo:
        is_local_path = isinstance(start_photo, str) and os.path.exists(start_photo)
        is_telegram_id = isinstance(start_photo, str) and not os.path.sep in start_photo and not start_photo.startswith("http")
        if is_local_path or is_telegram_id or (isinstance(start_photo, str) and start_photo.startswith("http")):
            try:
                await message.reply_photo(
                    photo=start_photo,
                    caption=caption_text,
                    reply_markup=buttons,
                )
                return
            except Exception as e:
                print("Start photo error:", e, flush=True)

    await message.reply_text(caption_text, reply_markup=buttons)


@main_bot.on_callback_query(filters.regex("^(show_commands|show_search)$"))
async def start_buttons_callback(client, callback_query):
    if callback_query.data == "show_commands":
        await callback_query.answer(
            "/start - Bot start cheyyaan\nFile-inte peru type cheythaal file kittum!",
            show_alert=True,
        )
    elif callback_query.data == "show_search":
        await callback_query.answer(
            "Group-il or ee DM-il file-inte peru type cheythu search cheyyuka!",
            show_alert=True,
        )


# 5. Second Bot /start: direct file delivery
@file_bot.on_message(filters.private & filters.command("start"))
async def file_bot_start_handler(client, message):
    if not message.from_user:
        return

    user_id = message.from_user.id
    args = message.command[1] if len(message.command) > 1 else None
    print("File bot DM /start from:", user_id, message.command, flush=True)

    if not args or not args.startswith("dl_"):
        await message.reply_text(
            "👋 File download cheyyaan group-il ninnu file search cheythu Download button click cheyyuka."
        )
        return

    unique_id = args.replace("dl_", "", 1)
    file_doc = files_col.find_one({"file_unique_id": unique_id})
    if not file_doc:
        await message.reply_text("❌ File database-il kandilla.")
        return

    try:
        await client.copy_message(
            chat_id=user_id,
            from_chat_id=file_doc["chat_id"],
            message_id=file_doc["msg_id"],
            caption=f"**{file_doc.get('title', 'File')}**",
        )
    except Exception as e:
        print("File send error:", e, flush=True)
        await message.reply_text(f"❌ File send cheyyaan pattiyilla: `{e}`")


async def main():
    start_health_server()
    await main_bot.start()
    try:
        await file_bot.start()
    except Exception:
        if main_bot.is_initialized:
            await main_bot.stop()
        raise

    print("Both Main Bot and File Sender Bot are running...", flush=True)
    try:
        await idle()
    finally:
        if main_bot.is_initialized:
            await main_bot.stop()
        if file_bot.is_initialized:
            await file_bot.stop()


if __name__ == "__main__":
    # asyncio.run() alla, nammal ettavum mukalil undaakkiya athe loop thanne use cheyyanam
    loop.run_until_complete(main())
