import asyncio
import html
import os
from types import SimpleNamespace
from typing import Any
import unicodedata

import httpx
from telegram import InputFile, Message, Update
from telegram.error import BadRequest, RetryAfter, TelegramError
from telegram.ext import ContextTypes

from bot.config import API_HASH, API_ID, make_work_dir, remove_work_dir
from bot.progress import ProgressReporter

MAX_SEND_SIZE_BYTES = 50 * 1024 * 1024

_mtproto: Any = None
_mtproto_lock = asyncio.Lock()


async def _get_mtproto(bot_token: str) -> Any:
    global _mtproto
    if not API_ID or not API_HASH:
        return None
    try:
        from telethon import TelegramClient
        from telethon.sessions import StringSession
    except ImportError:
        return None

    async with _mtproto_lock:
        if _mtproto is None:
            client = TelegramClient(
                StringSession(),
                API_ID,
                API_HASH,
                receive_updates=False,
            )
            await client.start(bot_token=bot_token)
            _mtproto = client
        elif not _mtproto.is_connected():
            await _mtproto.connect()
        return _mtproto


async def close_mtproto() -> None:
    global _mtproto
    async with _mtproto_lock:
        if _mtproto is not None:
            try:
                await _mtproto.disconnect()
            except Exception:
                pass
            _mtproto = None


def _has_combining_marks(text: str) -> bool:
    return any(unicodedata.category(ch).startswith("M") for ch in text)


async def _send_via_telethon(
    bot_token: str,
    chat_id: int,
    file_path: str,
    filename: str,
    caption: str,
    thumbnail_path: str | None,
) -> Any:
    client = await _get_mtproto(bot_token)
    if client is None:
        return None
    from telethon.tl.types import DocumentAttributeFilename
    from telethon.utils import pack_bot_file_id

    sent = await client.send_file(
        chat_id,
        file_path,
        caption=caption,
        parse_mode="html",
        thumb=thumbnail_path if (thumbnail_path and os.path.exists(thumbnail_path)) else None,
        force_document=True,
        attributes=[DocumentAttributeFilename(filename)],
    )
    bot_file_id = pack_bot_file_id(sent.document) if getattr(sent, "document", None) else None
    doc_ns = SimpleNamespace(file_id=bot_file_id) if bot_file_id else None
    return SimpleNamespace(document=doc_ns, message_id=getattr(sent, "id", None))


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


async def _download_via_mtproto(
    bot_token: str,
    message_id: int | None,
    dest_path: str,
    reporter: ProgressReporter,
) -> None:
    """Bot API cannot download files over 20 MB, so fetch the message over MTProto."""
    client = await _get_mtproto(bot_token)
    if client is None:
        raise ValueError("২০ MB-এর বেশি ফাইল প্রসেস করতে সার্ভারে API_ID ও API_HASH সেট থাকা দরকার।")
    if not message_id:
        raise ValueError("ফাইলটি আর পাওয়া যাচ্ছে না। অনুগ্রহ করে আবার পাঠান।")

    message = await client.get_messages(None, ids=message_id)
    if message is None or message.document is None:
        raise ValueError("ফাইলটি আর পাওয়া যাচ্ছে না। অনুগ্রহ করে আবার পাঠান।")
    size = message.document.size
    if size > MAX_SEND_SIZE_BYTES:
        raise ValueError("ফাইলের সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")
    reporter.set_total(size)

    async def _progress(received: int, total: int) -> None:
        await reporter.update(received)

    await client.download_media(message, file=dest_path, progress_callback=_progress)


async def send_pdf_file(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    pdf_path: str,
    filename: str,
    user_id: int,
    thumbnail_file_id: str | None = None,
    *,
    thumbnail_path: str | None = None,
) -> Message | Any:
    thumb_dir: str | None = None
    resolved_thumb = thumbnail_path
    if not resolved_thumb and thumbnail_file_id:
        thumb_file = await context.bot.get_file(thumbnail_file_id)
        thumb_dir = make_work_dir(user_id)
        resolved_thumb = os.path.join(thumb_dir, f"{user_id}_thumb.jpg")
        await thumb_file.download_to_drive(resolved_thumb)

    caption = f"<b>{html.escape(os.path.splitext(filename)[0][:200] or filename)}</b>"

    try:
        if _has_combining_marks(filename):
            mtproto_sent = await _send_via_telethon(
                context.bot.token,
                chat_id,
                pdf_path,
                filename,
                caption,
                resolved_thumb,
            )
            if mtproto_sent is not None:
                return mtproto_sent

        for attempt in range(2):
            try:
                with open(pdf_path, "rb") as pdf_fp:
                    kwargs: dict[str, Any] = {
                        "chat_id": chat_id,
                        "document": InputFile(pdf_fp, filename=filename),
                        "caption": caption,
                        "parse_mode": "HTML",
                        "read_timeout": 180,
                        "write_timeout": 180,
                    }
                    if resolved_thumb and os.path.exists(resolved_thumb):
                        with open(resolved_thumb, "rb") as thumb_fp:
                            kwargs["thumbnail"] = InputFile(thumb_fp)
                            return await context.bot.send_document(**kwargs)
                    return await context.bot.send_document(**kwargs)
            except RetryAfter as exc:
                if attempt == 1:
                    raise
                await asyncio.sleep(float(exc.retry_after) + 1.0)
    finally:
        remove_work_dir(thumb_dir)


async def send_updated_pdf(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    rec: dict[str, Any],
) -> bool:
    """Send the user's last file again with the new name/thumbnail. True on success."""
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat
    if not message or not user or not chat:
        return False

    # read everything before the first await: another update may change the record
    file_id = rec.get("last_pdf_id")
    message_id = rec.get("last_pdf_message_id")
    filename = rec.get("custom_name") or "Updated.pdf"
    thumbnail_file_id = rec.get("thumbnail_file_id")
    if not file_id:
        await message.reply_text("প্রথমে একটি ফাইল পাঠান।")
        return False

    status_msg = await message.reply_text("⏳ প্রসেসিং হচ্ছে...")
    work_dir: str | None = None
    error: str | None = None
    try:
        work_dir = make_work_dir(user.id)
        orig_ext = os.path.splitext(filename)[1] or ".pdf"
        pdf_path = os.path.join(work_dir, f"{user.id}_original{orig_ext}")

        try:
            pdf_file = await context.bot.get_file(file_id)
        except BadRequest as exc:
            if "too big" not in str(exc).lower():
                raise
            await _download_via_mtproto(
                context.bot.token, message_id, pdf_path, ProgressReporter(status_msg)
            )
        else:
            reporter = ProgressReporter(status_msg, getattr(pdf_file, "file_size", None))
            await _download_telegram_file(pdf_file, pdf_path, reporter)

        await send_pdf_file(chat.id, context, pdf_path, filename, user.id, thumbnail_file_id)
    except ValueError as exc:
        error = f"❌ {exc}"
    except Exception as exc:
        print(f"⚠️ Sending updated file failed: {type(exc).__name__}: {exc}")
        error = "❌ ফাইলটি পাঠানো যায়নি। একটু পরে আবার চেষ্টা করুন।"
    finally:
        remove_work_dir(work_dir)

    try:
        if error:
            await status_msg.edit_text(error)
        else:
            await status_msg.delete()
    except TelegramError:
        pass
    return error is None
