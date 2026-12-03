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
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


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
REQ_CHANNEL_ID = int(required("REQ_CHANNEL_ID"))

START_IMAGE = os.getenv("START_IMAGE", "img/startingimg.jpg")
MAIN_CHANNEL_URL = os.getenv("MAIN_CHANNEL_URL", "https://t.me/")
UPDATE_CHANNEL_URL = os.getenv("UPDATE_CHANNEL_URL", "https://t.me/")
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

try:
    mongo_client.admin.command("ping")
    print("MongoDB connected successfully!", flush=True)
except Exception as e:
    print("MongoDB connection error:", e, flush=True)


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


async def get_main_bot_username(client) -> str:
    global _cached_main_username
    if not _cached_main_username:
        me = await client.get_me()
        _cached_main_username = me.username
    return _cached_main_username


# 1. Request channel join requests track cheyyaan (Main Bot)
@main_bot.on_chat_join_request(filters.chat(REQ_CHANNEL_ID))
async def handle_join_request(client, join_request):
    if not join_request.from_user:
        return
    user_id = join_request.from_user.id
    print("Join request from:", user_id, flush=True)
    req_col.update_one(
        {"user_id": user_id},
        {"$set": {"user_id": user_id, "status": "requested"}},
        upsert=True,
    )


async def has_requested_or_joined(client, user_id: int) -> bool:
    if req_col.find_one({"user_id": user_id}) is not None:
        return True

    try:
        member = await client.get_chat_member(REQ_CHANNEL_ID, user_id)
        if member.status in {
            ChatMemberStatus.OWNER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.MEMBER,
        }:
            return True
    except UserNotParticipant:
        return False
    except Exception as e:
        print("get_chat_member error:", e, flush=True)

    return False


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
@main_bot.on_message(filters.text & ~filters.command(["start", "help"]))
async def group_search(client, message):
    if not message.text:
        return

    text = message.text.strip()
    if text.startswith("/") or len(text) < 2:
        return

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
        size_mb = round((item.get("file_size") or 0) / (1024 * 1024), 1)
        title_text = (item.get("title") or item.get("file_name") or "File")[:35]
        label = f"📁 {title_text} [{size_mb} MB]"
        deep_link = f"https://t.me/{main_username}?start=get_{item['file_unique_id']}"
        buttons.append([InlineKeyboardButton(label, url=deep_link)])

    await message.reply_text(
        f"**Search Results for:** `{text}`",
        reply_markup=InlineKeyboardMarkup(buttons),
    )


# 4. Main Bot /start: photo + caption + inline buttons
@main_bot.on_message(filters.private & filters.command("start"))
async def main_start_handler(client, message):
    if not message.from_user:
        return

    user_id = message.from_user.id
    args = message.command[1] if len(message.command) > 1 else None
    print("Main bot DM /start from:", user_id, message.command, flush=True)

    if args and args.startswith("get_"):
        unique_id = args.replace("get_", "", 1)

        if not await has_requested_or_joined(client, user_id):
            try:
                invite = await client.create_chat_invite_link(
                    REQ_CHANNEL_ID, creates_join_request=True
                )
                req_url = invite.invite_link
            except Exception:
                req_url = UPDATE_CHANNEL_URL

            main_username = await get_main_bot_username(client)
            retry_url = f"https://t.me/{main_username}?start={args}"
            keyboard = InlineKeyboardMarkup(
                [
                    [InlineKeyboardButton("📢 Join Request Channel", url=req_url)],
                    [InlineKeyboardButton("🔄 Try Again", url=retry_url)],
                ]
            )
            await message.reply_text(
                "⚠️ File kittaan munpu Request Channel-il join request ayakkuka, ennit **Try Again** click cheyyuka.",
                reply_markup=keyboard,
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

    main_username = await get_main_bot_username(client)
    user_name = message.from_user.first_name or "there"

    caption_text = (
        f"👋 **Hey {user_name}!** 💙 **A SUPER-FAST FILE SEARCH BOT**\n"
        "**FILE-INTE PERU TYPE CHEYYUKA, FILE KITTUM**\n"
        "**ADD ME TO YOUR GROUP TO SEE MY FEATURES** ✨"
    )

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

    if START_IMAGE and os.path.exists(START_IMAGE):
        try:
            await message.reply_photo(
                photo=START_IMAGE,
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
        try:
            await client.get_chat(file_doc["chat_id"])
        except Exception:
            pass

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
