import asyncio
import html
import os
import re

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Message, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.config import DOWNLOAD_DIR
from bot.downloader import download_pdf_from_url
from bot.gdrive import (
    MAX_FOLDER_FILES,
    DriveFileNotDownloadableError,
    DriveFileTooLargeError,
    DriveFolderError,
    download_drive_entry,
    list_folder_entries,
)
from bot.progress import ProgressReporter
from bot.services import send_pdf_file
from bot.storage import get_user_record, set_last_pdf
from bot.video_downloader import download_video_from_url, is_video_url

URL_PATTERN = re.compile(r"^https?://\S+$", re.IGNORECASE)
FIRST_URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


def extract_first_url(text: str) -> str | None:
    match = FIRST_URL_PATTERN.search(text or "")
    if not match:
        return None
    return match.group(0).rstrip(".,);!\"'")


async def _safe_edit(message: Message, text: str, **kwargs: object) -> None:
    try:
        await message.edit_text(text, **kwargs)
    except TelegramError:
        pass


async def _send_folder_file(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    user_id: int,
    file_path: str,
    filename: str,
    thumbnail_path: str | None = None,
) -> None:
    await send_pdf_file(
        chat_id,
        context,
        file_path,
        filename,
        user_id,
        thumbnail_path=thumbnail_path,
    )


async def handle_gdrive_folder_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    user_id: int,
) -> None:
    message = update.effective_message
    if not message:
        return

    status_msg = await message.reply_text(
        "📂 Google Drive ফোল্ডার থেকে ফাইলের তালিকা আনা হচ্ছে..."
    )
    try:
        folder_name, entries = await list_folder_entries(url)
    except (httpx.HTTPError, DriveFolderError) as exc:
        await _safe_edit(
            status_msg, f"❌ {html.escape(str(exc))}", parse_mode="HTML"
        )
        return
    except Exception as exc:
        print(f"⚠️ Drive folder listing failed: {exc}")
        await _safe_edit(
            status_msg,
            "❌ ফোল্ডারের ফাইল তালিকা আনা যায়নি। লিংকটি পাবলিক ও সচল কিনা নিশ্চিত করুন।",
        )
        return

    if not entries:
        await _safe_edit(
            status_msg,
            "❌ এই ফোল্ডারে কোনো ফাইল পাওয়া যায়নি। ফোল্ডারটি পাবলিক কিনা নিশ্চিত করুন।",
        )
        return

    stop_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("বন্ধ করুন ⏹️", callback_data="cancel_drive_folder")]]
    )
    prev_cancel = context.user_data.get("drive_folder_cancel")
    if isinstance(prev_cancel, asyncio.Event):
        prev_cancel.set()
    cancel_event = asyncio.Event()
    context.user_data["drive_folder_cancel"] = cancel_event

    async def _run_folder_task() -> None:
        total = len(entries)
        reporter = ProgressReporter(status_msg, reply_markup=stop_kb)
        sent = 0
        skipped: list[str] = []
        failed: list[str] = []

        rec = get_user_record(user_id)
        thumbnail_file_id = rec.get("thumbnail_file_id")
        thumbnail_path: str | None = None
        if thumbnail_file_id:
            try:
                thumb_file = await context.bot.get_file(thumbnail_file_id)
                thumbnail_path = os.path.join(DOWNLOAD_DIR, f"{user_id}_folder_thumb.jpg")
                await thumb_file.download_to_drive(thumbnail_path)
            except TelegramError:
                thumbnail_path = None

        try:
            for index, entry in enumerate(entries, 1):
                if cancel_event.is_set():
                    break
                display_name = f"{entry.folder}/{entry.name}" if entry.folder else entry.name
                short_name = (
                    display_name if len(display_name) <= 60 else display_name[:57] + "..."
                )
                await _safe_edit(
                    status_msg,
                    f"⏳ <b>{html.escape(folder_name)}</b>\n"
                    f"📥 ডাউনলোড হচ্ছে ({index}/{total}): "
                    f"<code>{html.escape(short_name)}</code>",
                    reply_markup=stop_kb,
                    parse_mode="HTML",
                )
                reporter.reset(
                    label=f"ডাউনলোড হচ্ছে ({index}/{total}): {short_name[:40]}",
                    reply_markup=stop_kb,
                )

                file_path = None
                try:
                    file_path, filename = await download_drive_entry(
                        entry, user_id, index, reporter
                    )
                    if cancel_event.is_set():
                        break
                    await _safe_edit(
                        status_msg,
                        f"📤 পাঠানো হচ্ছে ({index}/{total}): "
                        f"<code>{html.escape(filename)}</code>",
                        reply_markup=stop_kb,
                        parse_mode="HTML",
                    )
                    await _send_folder_file(
                        context, message.chat_id, user_id, file_path, filename, thumbnail_path
                    )
                    sent += 1
                    await asyncio.sleep(0.3)
                except DriveFileTooLargeError:
                    skipped.append(f"{display_name} — ৫০ MB-এর বেশি")
                except DriveFileNotDownloadableError as exc:
                    skipped.append(f"{display_name} — {exc}")
                except (httpx.HTTPError, DriveFolderError, OSError) as exc:
                    failed.append(display_name)
                    print(f"⚠️ Drive folder file failed ({display_name}): {exc}")
                except TelegramError as exc:
                    failed.append(display_name)
                    print(f"⚠️ Drive folder send failed ({display_name}): {exc}")
                except Exception as exc:
                    failed.append(display_name)
                    print(f"⚠️ Drive folder unexpected error ({display_name}): {exc}")
                finally:
                    if file_path and os.path.exists(file_path):
                        try:
                            os.remove(file_path)
                        except OSError:
                            pass
        finally:
            if thumbnail_path and os.path.exists(thumbnail_path):
                try:
                    os.remove(thumbnail_path)
                except OSError:
                    pass
            if context.user_data.get("drive_folder_cancel") is cancel_event:
                context.user_data.pop("drive_folder_cancel", None)

        header = (
            f"⏹️ <b>প্রসেস বন্ধ করা হয়েছে:</b> {html.escape(folder_name)}"
            if cancel_event.is_set()
            else f"✅ <b>Drive ফোল্ডার:</b> {html.escape(folder_name)}"
        )
        summary = [
            header,
            f"📤 পাঠানো হয়েছে: <b>{sent}</b>/{total}টি ফাইল",
        ]
        if skipped:
            summary.append("")
            summary.append("⏭️ <b>বাদ দেওয়া হয়েছে:</b>")
            summary.extend(f"• {html.escape(item)}" for item in skipped[:10])
            if len(skipped) > 10:
                summary.append(f"• ...আরও {len(skipped) - 10}টি")
        if failed:
            summary.append("")
            summary.append("❌ <b>ব্যর্থ হয়েছে:</b>")
            summary.extend(f"• {html.escape(item)}" for item in failed[:10])
            if len(failed) > 10:
                summary.append(f"• ...আরও {len(failed) - 10}টি")
        if total >= MAX_FOLDER_FILES and not cancel_event.is_set():
            summary.append("")
            summary.append(f"ℹ️ একবারে সর্বোচ্চ {MAX_FOLDER_FILES}টি ফাইল ডাউনলোড করা হয়।")

        await _safe_edit(status_msg, "\n".join(summary), parse_mode="HTML")

    context.application.create_task(_run_folder_task(), update=update)


async def handle_url_message(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    url: str,
    user_id: int,
    rec: dict,
    on_pdf_options: object,
) -> None:
    status_msg = await update.effective_message.reply_text("⏳ প্রসেসিং হচ্ছে...")
    reporter = ProgressReporter(status_msg)
    file_path = None
    try:
        if is_video_url(url):
            file_path, title = await download_video_from_url(url, user_id, reporter=reporter)
            ext = os.path.splitext(file_path)[1] or ".mp4"
            with open(file_path, "rb") as fp:
                await context.bot.send_video(
                    chat_id=update.effective_chat.id,
                    video=InputFile(fp, filename=f"{title}{ext}"),
                    caption=f"<b>{html.escape(title)}</b>",
                    parse_mode="HTML",
                    supports_streaming=True,
                    read_timeout=180,
                    write_timeout=180,
                )
            await status_msg.delete()
            return

        file_path, filename = await download_pdf_from_url(url, user_id, reporter=reporter)
        sent_msg = await send_pdf_file(
            update.effective_chat.id, context, file_path, filename, user_id, rec.get("thumbnail_file_id")
        )
        if sent_msg.document:
            rec = set_last_pdf(user_id, sent_msg.document.file_id, filename)
        await status_msg.delete()
        await on_pdf_options(update, filename, has_thumb=bool(rec.get("thumbnail_file_id")))
    except ValueError as exc:
        await status_msg.edit_text(f"❌ {exc}")
    except httpx.HTTPError:
        await status_msg.edit_text("❌ লিংকটি থেকে ফাইল ডাউনলোড করা যায়নি। নিশ্চিত করুন লিংকটি পাবলিক ও সচল।")
    except TelegramError as exc:
        print(f"⚠️ send_video failed: {exc}")
        await status_msg.edit_text("❌ ভিডিওটি টেলিগ্রামে পাঠানো যায়নি।")
    finally:
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
