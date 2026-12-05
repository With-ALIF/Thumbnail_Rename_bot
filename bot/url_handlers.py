import html
import os
import re

import httpx
from telegram import InputFile, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.downloader import download_pdf_from_url
from bot.progress import ProgressReporter
from bot.services import send_pdf_file
from bot.storage import set_last_pdf
from bot.video_downloader import download_video_from_url, is_video_url

URL_PATTERN = re.compile(r"^https?://\S+$", re.IGNORECASE)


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
