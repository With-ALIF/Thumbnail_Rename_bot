import html
import os
from typing import Any

import httpx
from telegram import InputFile, Message, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.config import DOWNLOAD_DIR
from bot.progress import ProgressReporter


async def _download_telegram_file(
    telegram_file: Any,
    dest_path: str,
    reporter: ProgressReporter,
) -> None:
    file_path = getattr(telegram_file, "file_path", None) or ""
    if reporter.is_big_file and file_path.startswith(("http://", "https://")):
        downloaded = 0
        async with httpx.AsyncClient(follow_redirects=True, timeout=60.0) as client:
            async with client.stream("GET", file_path) as response:
                response.raise_for_status()
                with open(dest_path, "wb") as fp:
                    async for chunk in response.aiter_bytes(chunk_size=65536):
                        fp.write(chunk)
                        downloaded += len(chunk)
                        await reporter.update(downloaded)
        return

    await telegram_file.download_to_drive(dest_path)


async def send_pdf_file(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    pdf_path: str,
    filename: str,
    user_id: int,
    thumbnail_file_id: str | None = None,
) -> Message:
    thumbnail_path = None
    if thumbnail_file_id:
        thumb_file = await context.bot.get_file(thumbnail_file_id)
        thumbnail_path = os.path.join(DOWNLOAD_DIR, f"{user_id}_thumb.jpg")
        await thumb_file.download_to_drive(thumbnail_path)

    caption = f"<b>{html.escape(os.path.splitext(filename)[0])}</b>"
    with open(pdf_path, "rb") as pdf_fp:
        kwargs: dict[str, Any] = {
            "chat_id": chat_id,
            "document": InputFile(pdf_fp, filename=filename),
            "caption": caption,
            "parse_mode": "HTML",
        }
        if thumbnail_path:
            with open(thumbnail_path, "rb") as thumb_fp:
                kwargs["thumbnail"] = InputFile(thumb_fp)
                return await context.bot.send_document(**kwargs)
        return await context.bot.send_document(**kwargs)


async def send_updated_pdf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    rec: dict[str, Any],
) -> None:
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not rec.get("last_pdf_id") or not message or not user or not chat:
        return

    status_msg = await message.reply_text("⏳ প্রসেসিং হচ্ছে...")
    try:
        user_id = user.id
        filename = rec.get("custom_name") or "Updated.pdf"
        orig_ext = os.path.splitext(filename)[1] or ".pdf"
        pdf_file = await context.bot.get_file(rec["last_pdf_id"])
        pdf_path = os.path.join(DOWNLOAD_DIR, f"{user_id}_original{orig_ext}")

        reporter = ProgressReporter(status_msg, getattr(pdf_file, "file_size", None))
        await _download_telegram_file(pdf_file, pdf_path, reporter)

        await send_pdf_file(
            update.effective_chat.id,
            context,
            pdf_path,
            filename,
            user_id,
            rec.get("thumbnail_file_id"),
        )
    finally:
        try:
            await status_msg.delete()
        except TelegramError:
            pass
