import asyncio
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

from pymongo import MongoClient

# Python 3.12+ / 3.14: Pyrogram import cheyyunnathinu munpe oru event loop undaakkanam.
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

from pyrogram import Client, filters, idle
from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.errors import UserNotParticipant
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

try:
    mongo_client.admin.command("ping")
    print("MongoDB connected successfully!", flush=True)
except Exception as e:
    print("MongoDB connection error:", e, flush=True)

try:
    # Download token 1 manikkoor kazhinjaal thaniye delete aakum
    tokens_col.create_index("created_at", expireAfterSeconds=3600)
except Exception as e:
    print("Token index error:", e, flush=True)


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
    "request_enabled": bool(DEFAULT_REQ_CHANNEL_ID),
    "request_channels": (
        [{"link": UPDATE_CHANNEL_URL, "chat_id": DEFAULT_REQ_CHANNEL_ID}]
        if DEFAULT_REQ_CHANNEL_ID
        else []
    ),
    "request_msg": "⚠️ Movie/File ലഭിക്കാൻ താഴെ കാണുന്ന ചാനലിൽ **Request** അയക്കുക, എന്നിട്ട് **Try Again** ക്ലിക്ക് ചെയ്യുക.",
    "join_enabled": False,
    "join_channels": [],
    "join_msg": "⚠️ Movie/File ലഭിക്കാൻ താഴെ കാണുന്ന ചാനലിൽ **Join** ചെയ്യുക (Join ചെയ്താൽ മാത്രമേ മൂവി കിട്ടൂ), എന്നിട്ട് **Try Again** ക്ലിക്ക് ചെയ്യുക.",
    "get_file_msg": "✅ Verification പൂർത്തിയായി! ഫയൽ എടുക്കാൻ താഴെയുള്ള ബട്ടൺ ക്ലിക്ക് ചെയ്യുക:\n\n**{file_name}**",
    "get_file_btn": "⬇️ Get The File",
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
ADMIN_STATES = {}


async def get_main_bot_username() -> str:
    global _cached_main_username
    if not _cached_main_username:
        me = await main_bot.get_me()
        _cached_main_username = me.username
    return _cached_main_username


# ---------------- SETTINGS UI ----------------
def settings_summary_text(cfg: dict) -> str:
    st_msg = cfg.get("start_text") or ""
    st_preview = st_msg if len(st_msg) <= 120 else st_msg[:120] + "..."
    photo_lbl = "Set ✅" if cfg.get("start_photo") else "None ❌"
    btns = cfg.get("start_buttons", [])
    btn_lbl = f"{len(btns)} Extra" if btns else ("Default" if cfg.get("use_default_start_buttons", True) else "None")

    return (
        "⚙️ **Bot Settings Panel**\n\n"
        f"📝 **Start Msg:** {st_preview}\n"
        f"🖼️ **Start Photo:** `{photo_lbl}`\n"
        f"🔘 **Start Buttons:** `{btn_lbl}`\n"
        f"📦 **MB Style:** `{cfg.get('mb_style', 'bracket_mb')}`\n"
        f"📩 **Request:** `{'ON ✅' if cfg.get('request_enabled') else 'OFF ❌'}` ({len(cfg.get('request_channels', []))} ch)\n"
        f"💬 **Request Msg:** {cfg.get('request_msg')}\n"
        f"➕ **Join:** `{'ON ✅' if cfg.get('join_enabled') else 'OFF ❌'}` ({len(cfg.get('join_channels', []))} ch)\n"
        f"💬 **Join Msg:** {cfg.get('join_msg')}\n"
        f"🎟️ **Get File Btn:** `{cfg.get('get_file_btn')}`\n"
        f"📄 **Get File Msg:** {cfg.get('get_file_msg')}"
    )


def main_settings_kb(cfg: dict) -> InlineKeyboardMarkup:
    req_st = "ON ✅" if cfg.get("request_enabled") else "OFF ❌"
    join_st = "ON ✅" if cfg.get("join_enabled") else "OFF ❌"
    mb_st = cfg.get("mb_style", "bracket_mb")

    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("✏️ Start Msg", callback_data="st_msg"),
            InlineKeyboardButton("🖼️ Start Photo", callback_data="st_photo"),
        ],
        [
            InlineKeyboardButton("🔘 Start Buttons", callback_data="st_btns_menu"),
            InlineKeyboardButton(f"📦 MB: {mb_st}", callback_data="st_mb"),
        ],
        [
            InlineKeyboardButton(f"📩 Request ({req_st})", callback_data="st_req_menu"),
            InlineKeyboardButton("✏️ Request Msg", callback_data="st_req_msg"),
        ],
        [
            InlineKeyboardButton(f"➕ Join ({join_st})", callback_data="st_join_menu"),
            InlineKeyboardButton("✏️ Join Msg", callback_data="st_join_msg"),
        ],
        [
            InlineKeyboardButton("✏️ Get File Msg", callback_data="st_get_msg"),
            InlineKeyboardButton("🔘 Get File Btn", callback_data="st_get_btn"),
        ],
        [
            InlineKeyboardButton("❌ Close", callback_data="st_close"),
        ],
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
    btns = cfg.get("start_buttons", [])
    rows = [
        [
            InlineKeyboardButton("➕ Add Button", callback_data="st_btn_add"),
            InlineKeyboardButton("📋 View Buttons", callback_data="st_btn_view"),
        ],
        [
            InlineKeyboardButton("🔄 Reset Default", callback_data="st_btn_default"),
        ],
    ]
    for i, b in enumerate(btns):
        rows.append([
            InlineKeyboardButton(f"🗑️ Remove: {b.get('text', 'Button')[:25]}", callback_data=f"st_btn_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def req_menu_kb(cfg: dict) -> InlineKeyboardMarkup:
    enabled = bool(cfg.get("request_enabled"))
    rows = [
        [
            InlineKeyboardButton(f"Request: {'ON ✅' if enabled else 'OFF ❌'}", callback_data="st_req_toggle"),
            InlineKeyboardButton("➕ Add Req Ch", callback_data="st_req_add"),
        ],
        [
            InlineKeyboardButton("✏️ Edit Request Msg", callback_data="st_req_msg"),
        ],
    ]
    for i, ch in enumerate(cfg.get("request_channels", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Del Req #{i + 1} ({ch.get('chat_id')})", callback_data=f"st_req_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


def join_menu_kb(cfg: dict) -> InlineKeyboardMarkup:
    enabled = bool(cfg.get("join_enabled"))
    rows = [
        [
            InlineKeyboardButton(f"Join: {'ON ✅' if enabled else 'OFF ❌'}", callback_data="st_join_toggle"),
            InlineKeyboardButton("➕ Add Join Ch", callback_data="st_join_add"),
        ],
        [
            InlineKeyboardButton("✏️ Edit Join Msg", callback_data="st_join_msg"),
        ],
    ]
    for i, ch in enumerate(cfg.get("join_channels", [])):
        rows.append([
            InlineKeyboardButton(f"🗑️ Del Join #{i + 1} ({ch.get('chat_id')})", callback_data=f"st_join_del:{i}")
        ])
    rows.append([InlineKeyboardButton("⬅️ Back", callback_data="st_back")])
    return InlineKeyboardMarkup(rows)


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
    """Main bot vazhi user channel-il member aano ennu nokkunnu."""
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
    """
    Request-ഉം Join-ഉം വെവ്വേറെ ചെക്ക് ചെയ്യുന്നു (main bot vazhi).
    Returns: (is_allowed, prompt_message, buttons_rows)
    """
    cfg = get_settings()
    uid = int(user_id)
    buttons = []
    messages = []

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
                # Request DB-il illenkilum (approve aayi) member aanenkil OK
                ok = await is_channel_member(cid, uid)
            if not ok:
                need_req = True
                buttons.append([InlineKeyboardButton("📩 Request Channel", url=link)])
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
                buttons.append([InlineKeyboardButton("➕ Join Channel", url=link)])
        if need_join:
            messages.append((cfg.get("join_msg") or "").strip() or DEFAULT_SETTINGS["join_msg"])

    if not buttons:
        return True, "", []

    buttons.append([InlineKeyboardButton("🔄 Try Again", callback_data=f"retry:{file_key}")])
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
    """Verification kazhinjaal kaanikkunna Get File msg + button."""
    cfg = get_settings()
    file_title = doc.get("file_name") or doc.get("title") or "File"
    raw_msg = cfg.get("get_file_msg") or DEFAULT_SETTINGS["get_file_msg"]
    if "{file_name}" in raw_msg:
        text = raw_msg.replace("{file_name}", file_title)
    else:
        text = f"{raw_msg}\n\n**{file_title}**"

    token = create_dl_token(user_id, doc["file_unique_id"])
    btn_label = cfg.get("get_file_btn") or DEFAULT_SETTINGS["get_file_btn"]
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
    await message.reply_text(settings_summary_text(cfg), reply_markup=main_settings_kb(cfg))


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
        await cq.message.edit_text(settings_summary_text(cfg), reply_markup=main_settings_kb(cfg))
        return

    if data == "st_msg":
        ADMIN_STATES[uid] = {"step": "set_start_msg", "data": {}}
        await cq.message.edit_text(
            f"✏️ **നിലവിലുള്ള Start Msg:**\n{cfg.get('start_text')}\n\nപുതിയ Start Msg അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):"
        )
        return

    if data == "st_photo":
        ADMIN_STATES[uid] = {"step": "set_start_photo", "data": {}}
        await cq.message.edit_text(
            f"🖼️ **നിലവിലുള്ള Start Photo:** `{cfg.get('start_photo') or 'None'}`\n\nപുതിയ ഫോട്ടോ അയക്കൂ, `none` എന്ന് അയക്കൂ, അല്ലെങ്കിൽ `/cancel`:"
        )
        return

    if data == "st_btns_menu":
        ADMIN_STATES.pop(uid, None)
        await cq.message.edit_text(start_buttons_text(cfg), reply_markup=start_buttons_kb(cfg))
        return

    if data == "st_btn_add":
        ADMIN_STATES[uid] = {"step": "add_start_btn", "data": {}}
        await cq.message.edit_text(
            "➕ **പുതിയ Button ചേർക്കുക**\n\nഇങ്ങനെ അയക്കൂ:\n`Button Name | https://example.com`\n\nറദ്ദാക്കാൻ `/cancel`:"
        )
        return

    if data == "st_btn_view":
        await cq.answer("നിലവിലുള്ള ബട്ടണുകൾ")
        try:
            await cq.message.edit_text(start_buttons_text(cfg), reply_markup=start_buttons_kb(cfg))
        except Exception:
            pass
        return

    if data == "st_btn_default":
        save_settings({"start_buttons": [], "use_default_start_buttons": True})
        updated = get_settings()
        await cq.answer("Default buttons set!")
        await cq.message.edit_text(start_buttons_text(updated), reply_markup=start_buttons_kb(updated))
        return

    if data.startswith("st_btn_del:"):
        idx = int(data.split(":", 1)[1])
        btns = list(cfg.get("start_buttons", []))
        if 0 <= idx < len(btns):
            btns.pop(idx)
            save_settings({
                "start_buttons": btns,
                "use_default_start_buttons": False if btns else cfg.get("use_default_start_buttons", True),
            })
        updated = get_settings()
        await cq.answer("Removed")
        await cq.message.edit_text(start_buttons_text(updated), reply_markup=start_buttons_kb(updated))
        return

    if data == "st_mb":
        styles = ["bracket_mb", "compact_mb", "bracket_gb", "two_dec_gb"]
        cur = cfg.get("mb_style", "bracket_mb")
        nxt = styles[(styles.index(cur) + 1) % len(styles)] if cur in styles else styles[0]
        save_settings({"mb_style": nxt})
        updated = get_settings()
        await cq.answer(f"MB: {nxt}")
        await cq.message.edit_text(settings_summary_text(updated), reply_markup=main_settings_kb(updated))
        return

    # Request section
    if data == "st_req_menu":
        await cq.message.edit_text(
            f"📩 **Request Settings**\n💬 **Msg:** {cfg.get('request_msg')}",
            reply_markup=req_menu_kb(cfg),
        )
        return

    if data == "st_req_msg":
        ADMIN_STATES[uid] = {"step": "set_req_msg", "data": {}}
        await cq.message.edit_text(
            f"✏️ **നിലവിലുള്ള Request Msg:**\n{cfg.get('request_msg')}\n\nപുതിയ Request മെസ്സേജ് അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):"
        )
        return

    if data == "st_req_toggle":
        nxt = not bool(cfg.get("request_enabled"))
        save_settings({"request_enabled": nxt})
        updated = get_settings()
        await cq.answer(f"Request {'ON' if nxt else 'OFF'}")
        await cq.message.edit_text(
            f"📩 **Request Settings**\n💬 **Msg:** {updated.get('request_msg')}",
            reply_markup=req_menu_kb(updated),
        )
        return

    if data == "st_req_add":
        ADMIN_STATES[uid] = {"step": "req_link", "data": {}}
        await cq.message.edit_text("🔗 പ്രൈവറ്റ് ചാനലിന്റെ **Request Link** (`https://t.me/+...`) അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):")
        return

    if data.startswith("st_req_del:"):
        idx = int(data.split(":", 1)[1])
        chs = list(cfg.get("request_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"request_channels": chs})
        updated = get_settings()
        await cq.answer("Removed")
        await cq.message.edit_text(
            f"📩 **Request Settings**\n💬 **Msg:** {updated.get('request_msg')}",
            reply_markup=req_menu_kb(updated),
        )
        return

    # Join section
    if data == "st_join_menu":
        await cq.message.edit_text(
            f"➕ **Join Settings**\n💬 **Msg:** {cfg.get('join_msg')}",
            reply_markup=join_menu_kb(cfg),
        )
        return

    if data == "st_join_msg":
        ADMIN_STATES[uid] = {"step": "set_join_msg", "data": {}}
        await cq.message.edit_text(
            f"✏️ **നിലവിലുള്ള Join Msg:**\n{cfg.get('join_msg')}\n\nപുതിയ Join മെസ്സേജ് അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):"
        )
        return

    if data == "st_join_toggle":
        nxt = not bool(cfg.get("join_enabled"))
        save_settings({"join_enabled": nxt})
        updated = get_settings()
        await cq.answer(f"Join {'ON' if nxt else 'OFF'}")
        await cq.message.edit_text(
            f"➕ **Join Settings**\n💬 **Msg:** {updated.get('join_msg')}",
            reply_markup=join_menu_kb(updated),
        )
        return

    if data == "st_join_add":
        ADMIN_STATES[uid] = {"step": "join_link", "data": {}}
        await cq.message.edit_text("🔗 Join ചാനലിന്റെ **Link** (`https://t.me/...`) അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):")
        return

    if data.startswith("st_join_del:"):
        idx = int(data.split(":", 1)[1])
        chs = list(cfg.get("join_channels", []))
        if 0 <= idx < len(chs):
            chs.pop(idx)
            save_settings({"join_channels": chs})
        updated = get_settings()
        await cq.answer("Removed")
        await cq.message.edit_text(
            f"➕ **Join Settings**\n💬 **Msg:** {updated.get('join_msg')}",
            reply_markup=join_menu_kb(updated),
        )
        return

    # Get File Message & Button edit
    if data == "st_get_msg":
        ADMIN_STATES[uid] = {"step": "set_get_msg", "data": {}}
        await cq.message.edit_text(
            f"✏️ **നിലവിലുള്ള Get File Msg:**\n{cfg.get('get_file_msg')}\n\nപുതിയ Get File മെസ്സേജ് അയക്കൂ (`{{file_name}}` ഉപയോഗിക്കാം, അല്ലെങ്കിൽ `/cancel`):"
        )
        return

    if data == "st_get_btn":
        ADMIN_STATES[uid] = {"step": "set_get_btn", "data": {}}
        await cq.message.edit_text(
            f"🔘 **നിലവിലുള്ള Get File Button:** `{cfg.get('get_file_btn')}`\n\nപുതിയ ബട്ടൺ പേര് അയക്കൂ (അല്ലെങ്കിൽ `/cancel`):"
        )
        return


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
        try:
            await cq.message.edit_text(msg, reply_markup=InlineKeyboardMarkup(btns))
        except Exception:
            pass
        return

    text, markup = get_file_screen(cq.from_user.id, doc)
    await cq.answer("✅ Verified!")
    try:
        await cq.message.edit_text(text, reply_markup=markup)
    except Exception:
        await cq.message.reply_text(text, reply_markup=markup)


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

    # Admin step handling in private chat
    if message.chat.type == ChatType.PRIVATE and uid in ADMIN_IDS and uid in ADMIN_STATES:
        if text == "/cancel":
            ADMIN_STATES.pop(uid, None)
            cfg = get_settings()
            await message.reply_text("❌ റദ്ദാക്കി.", reply_markup=main_settings_kb(cfg))
            return

        state = ADMIN_STATES[uid]
        step = state["step"]
        payload = state["data"]
        cfg = get_settings()

        if step == "set_start_msg":
            save_settings({"start_text": message.text})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Start Msg അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_settings_kb(updated))
            return

        if step == "set_start_photo":
            if text.lower() == "none":
                save_settings({"start_photo": None})
                ADMIN_STATES.pop(uid, None)
                updated = get_settings()
                await message.reply_text("✅ Start Photo നീക്കി!", reply_markup=main_settings_kb(updated))
            else:
                await message.reply_text("⚠️ ഫോട്ടോ അയക്കൂ അല്ലെങ്കിൽ `none` എന്ന് അയക്കൂ.")
            return

        if step == "add_start_btn":
            if "|" not in text:
                await message.reply_text("⚠️ `Button Name | https://example.com` എന്ന ഫോർമാറ്റിൽ അയക്കൂ.")
                return
            b_text, b_url = text.split("|", 1)
            b_text, b_url = b_text.strip(), b_url.strip()
            if not b_text or not b_url:
                await message.reply_text("⚠️ പേരും ലിങ്കും കൃത്യമായി നൽകുക.")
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

        if step == "set_req_msg":
            save_settings({"request_msg": text})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Request Msg അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=req_menu_kb(updated))
            return

        if step == "set_join_msg":
            save_settings({"join_msg": text})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Join Msg അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=join_menu_kb(updated))
            return

        if step == "set_get_msg":
            save_settings({"get_file_msg": text})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Get File Msg അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_settings_kb(updated))
            return

        if step == "set_get_btn":
            save_settings({"get_file_btn": text})
            ADMIN_STATES.pop(uid, None)
            updated = get_settings()
            await message.reply_text("✅ Get File Button അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_settings_kb(updated))
            return

        if step == "req_link":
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
            await message.reply_text("✅ Request Channel ആഡ് ചെയ്തു!", reply_markup=req_menu_kb(updated))
            return

        if step == "join_link":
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
            await message.reply_text("✅ Join Channel ആഡ് ചെയ്തു!", reply_markup=join_menu_kb(updated))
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
            await message.reply_text("😕 ഫയൽ കിട്ടിയില്ല. സ്പെല്ലിംഗ് ഒന്ന് ചെക്ക് ചെയ്യൂ.")
        return

    main_user = await get_main_bot_username()
    style = cfg.get("mb_style", "bracket_mb")
    buttons = []
    for f in results:
        size = format_file_size(f.get("file_size"), style)
        label = f"{size} {f.get('title', 'File')}"[:60]
        # Result click cheythaal MAIN BOT DM-ilekku pokum
        buttons.append([
            InlineKeyboardButton(
                label,
                url=f"https://t.me/{main_user}?start=file_{f['file_unique_id']}",
            )
        ])

    await message.reply_text(
        f"🔎 **{text}** — {len(results)} result(s)",
        reply_markup=InlineKeyboardMarkup(buttons),
        quote=True,
    )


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
    await message.reply_text("✅ Start Photo അപ്ഡേറ്റ് ചെയ്തു!", reply_markup=main_settings_kb(updated))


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

    # Search result click -> main bot DM-il Request/Join check + Get File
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
        await message.reply_text(text, reply_markup=markup)
        return

    await send_start_message(message)


# ---------------- FILE BOT /START (file mathram ayakkunnu) ----------------
@file_bot.on_message(filters.private & filters.command("start"))
async def file_bot_start(client, message):
    arg = message.command[1] if len(message.command) > 1 else ""
    main_user = await get_main_bot_username()

    # Normal /start (link illathe)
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

    try:
        await client.send_cached_media(
            chat_id=message.chat.id,
            file_id=doc["file_id"],
            caption=f"**{doc.get('file_name', '')}**",
        )
    except Exception as e:
        print(f"Send file error: {e}", flush=True)
        try:
            await client.copy_message(message.chat.id, doc["chat_id"], doc["msg_id"])
        except Exception as e2:
            print(f"Copy file error: {e2}", flush=True)
            await message.reply_text("⚠️ ഫയൽ അയക്കാൻ പറ്റിയില്ല. കുറച്ച് കഴിഞ്ഞ് ശ്രമിക്കൂ.")


# ---------------- STARTUP CHANNEL CHECK ----------------
async def warmup_channels():
    """Main bot-nu ella Request/Join channel-um access undo ennu log-il kaanikkum."""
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
    start_health_server()
    await main_bot.start()
    await file_bot.start()
    await get_main_bot_username()
    await warmup_channels()
    print("Both bots started!", flush=True)
    await idle()
    await main_bot.stop()
    await file_bot.stop()


if __name__ == "__main__":
    loop.run_until_complete(main())
