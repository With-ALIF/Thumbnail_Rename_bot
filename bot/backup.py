import asyncio
import io
import json

from telegram import Bot, InputFile
from telegram.error import TelegramError

from bot.config import BACKUP_CHANNEL_ID
from bot.stats import load_stats, save_stats
from bot.storage import load_data, reload_data, save_data

_backup_lock = asyncio.Lock()
_backup_pending = False


async def restore_from_channel(bot: Bot) -> None:
    if BACKUP_CHANNEL_ID is None:
        return
    try:
        chat = await bot.get_chat(BACKUP_CHANNEL_ID)
        pinned = chat.pinned_message
        if not pinned or not pinned.document:
            return

        tg_file = await bot.get_file(pinned.document.file_id)
        raw_bytes = await tg_file.download_as_bytearray()
        payload = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(payload, dict):
            return

        user_data = payload.get("user_data")
        if isinstance(user_data, dict):
            save_data(user_data)
            reload_data()

        stats = payload.get("stats")
        if isinstance(stats, dict):
            save_stats(stats)

        print("☁️ Restored JSON backup from Telegram channel.")
    except (TelegramError, json.JSONDecodeError, OSError) as exc:
        print(f"⚠️ Backup restore skipped: {exc}")


async def backup_to_channel(bot: Bot) -> None:
    if BACKUP_CHANNEL_ID is None:
        return
    try:
        payload = {
            "user_data": load_data(),
            "stats": load_stats(),
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        buf = io.BytesIO(raw)
        sent = await bot.send_document(
            chat_id=BACKUP_CHANNEL_ID,
            document=InputFile(buf, filename="bot_backup.json"),
            disable_notification=True,
        )
        await bot.pin_chat_message(
            chat_id=BACKUP_CHANNEL_ID,
            message_id=sent.message_id,
            disable_notification=True,
        )
    except TelegramError as exc:
        print(f"⚠️ Backup upload failed: {exc}")


async def _backup_worker(bot: Bot) -> None:
    global _backup_pending
    if _backup_lock.locked():
        _backup_pending = True
        return

    async with _backup_lock:
        while True:
            _backup_pending = False
            await backup_to_channel(bot)
            if not _backup_pending:
                break


def schedule_backup(bot: Bot) -> None:
    if BACKUP_CHANNEL_ID is None:
        return
    asyncio.create_task(_backup_worker(bot))
