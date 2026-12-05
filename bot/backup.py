import asyncio
import io
import json

from telegram import Bot, InputFile, InputMediaDocument
from telegram.error import BadRequest, TelegramError

from bot.access import load_access, save_access
from bot.config import BACKUP_CHANNEL_ID, BACKUP_MESSAGE_ID
from bot.stats import load_stats, save_stats
from bot.storage import load_data, reload_data, save_data

_backup_lock = asyncio.Lock()
_backup_pending = False


async def _get_backup_file_id(bot: Bot) -> str | None:
    if BACKUP_CHANNEL_ID is None:
        return None

    if BACKUP_MESSAGE_ID is not None:
        fwd = await bot.forward_message(
            chat_id=BACKUP_CHANNEL_ID,
            from_chat_id=BACKUP_CHANNEL_ID,
            message_id=BACKUP_MESSAGE_ID,
            disable_notification=True,
        )
        try:
            return fwd.document.file_id if fwd.document else None
        finally:
            try:
                await bot.delete_message(chat_id=BACKUP_CHANNEL_ID, message_id=fwd.message_id)
            except TelegramError:
                pass

    chat = await bot.get_chat(BACKUP_CHANNEL_ID)
    pinned = chat.pinned_message
    return pinned.document.file_id if pinned and pinned.document else None


async def restore_from_channel(bot: Bot) -> None:
    if BACKUP_CHANNEL_ID is None:
        return
    try:
        file_id = await _get_backup_file_id(bot)
        if not file_id:
            return

        tg_file = await bot.get_file(file_id)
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

        access_data = payload.get("access")
        if isinstance(access_data, dict):
            save_access(access_data)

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
            "access": load_access(),
        }
        raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        buf = io.BytesIO(raw)

        if BACKUP_MESSAGE_ID is not None:
            try:
                await bot.edit_message_media(
                    chat_id=BACKUP_CHANNEL_ID,
                    message_id=BACKUP_MESSAGE_ID,
                    media=InputMediaDocument(media=buf, filename="bot_backup.json"),
                )
            except BadRequest as exc:
                if "message is not modified" not in str(exc).lower():
                    raise
            return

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
