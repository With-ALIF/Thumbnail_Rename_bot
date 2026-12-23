import html
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.access import is_admin
from bot.access_guard import ensure_access
from bot.admin_handlers import (
    ADMIN_BTN_HEALTH,
    ADMIN_BTN_POST,
    ADMIN_BTN_USERS,
    health_handler,
    users_handler,
)
from bot.backup import schedule_backup
from bot.broadcast_handlers import broadcast_to_users
from bot.gdrive import is_gdrive_folder_url
from bot.report_handlers import submit_report_feedback, submit_user_report
from bot.services import send_updated_pdf
from bot.storage import get_user_record, set_last_pdf, set_user_custom_name, set_user_thumbnail
from bot.url_handlers import (
    extract_first_url,
    handle_gdrive_folder_message,
    handle_url_message,
)


async def send_pdf_options(update: Update, raw_filename: str, has_thumb: bool = False) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message:
        return
    rec = get_user_record(user.id) if user else {}
    name_rows = [[InlineKeyboardButton("আসল নাম 📄", callback_data="name_original")]]
    if rec.get("saved_custom_name"):
        name_rows.append([InlineKeyboardButton("আগের নাম 🔁", callback_data="name_existing")])
    name_rows.append([InlineKeyboardButton("নাম পরিবর্তন ✏️", callback_data="rename")])

    file_name = html.escape(raw_filename or "document.pdf")
    await message.reply_text(
        f"📄 <b>ফাইলের নাম:</b> <code>{file_name}</code>\n(কপি করতে নামের ওপর ক্লিক করুন)\n\n"
        "<b>ধাপ ১:</b> ফাইলের নাম নির্বাচন করুন 👇",
        reply_markup=InlineKeyboardMarkup(name_rows),
        parse_mode="HTML",
    )


async def send_thumb_options(message: object, chosen_name: str, has_thumb: bool) -> None:
    thumb_rows = [[InlineKeyboardButton("থাম্বনেইল পরিবর্তন 🖼️", callback_data="thumbnail")]]
    if has_thumb:
        thumb_rows.append([InlineKeyboardButton("সেভ করা থাম্বনেইল ✅", callback_data="apply_thumb")])
    else:
        thumb_rows.append([InlineKeyboardButton("থাম্বনেইল ছাড়াই পাঠাও 📤", callback_data="send_no_thumb")])

    safe_name = html.escape(chosen_name or "document")
    await message.reply_text(
        f"✅ <b>নির্বাচিত নাম:</b> <code>{safe_name}</code>\n\n"
        "<b>ধাপ ২:</b> এখন থাম্বনেইল অপশন বেছে নিন 👇",
        reply_markup=InlineKeyboardMarkup(thumb_rows),
        parse_mode="HTML",
    )


async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user or not message.document or not await ensure_access(update, context):
        return
    if is_admin(user.id) and context.user_data.pop("awaiting_admin_post", False):
        await broadcast_to_users(context, message, source_chat_id=message.chat_id, source_message_id=message.message_id)
        return
    if is_admin(user.id) and await submit_report_feedback(update, context):
        return
    if await submit_user_report(update, context):
        return
    doc = message.document
    filename = doc.file_name or "document"
    rec = set_last_pdf(user.id, doc.file_id, filename, message.message_id)
    await send_pdf_options(update, filename, has_thumb=bool(rec.get("thumbnail_file_id")))


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user or not message.text or not await ensure_access(update, context):
        return
    user_id, text = user.id, message.text.strip()
    if is_admin(user_id):
        if text == ADMIN_BTN_HEALTH:
            context.user_data.pop("awaiting_admin_post", None)
            context.user_data.pop("awaiting_report_reply", None)
            await health_handler(update, context)
            return
        if text == ADMIN_BTN_USERS:
            context.user_data.pop("awaiting_admin_post", None)
            context.user_data.pop("awaiting_report_reply", None)
            await users_handler(update, context)
            return
        if text == ADMIN_BTN_POST:
            context.user_data.pop("awaiting_report_reply", None)
            context.user_data["awaiting_admin_post"] = True
            cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("বাতিল করুন ❌", callback_data="cancel_post")]])
            await message.reply_text(
                "📢 প্রোডাক্ট পোস্ট (ছবি, ভিডিও, ডকুমেন্ট বা টেক্সট) পাঠান।",
                reply_markup=cancel_kb,
            )
            return
        if context.user_data.pop("awaiting_admin_post", False):
            if text.lower() in {"cancel", "/cancel"}:
                await message.reply_text("❌ ব্রডকাস্ট পোস্ট বাতিল করা হয়েছে।")
                return
            await broadcast_to_users(context, message, source_chat_id=message.chat_id, source_message_id=message.message_id)
            return
        if await submit_report_feedback(update, context):
            return
    if await submit_user_report(update, context):
        return
    rec = get_user_record(user_id)
    if rec.get("awaiting_name"):
        orig_ext = os.path.splitext(rec.get("custom_name") or "")[1] or ".pdf"
        name = text if "." in os.path.basename(text) else f"{text}{orig_ext}"
        rec = set_user_custom_name(user_id, name)
        schedule_backup(context.bot)
        await send_thumb_options(message, name, has_thumb=bool(rec.get("thumbnail_file_id")))
        return
    first_url = extract_first_url(text)
    if first_url:
        if is_gdrive_folder_url(first_url):
            await handle_gdrive_folder_message(update, context, first_url, user_id)
            return
        await handle_url_message(update, context, first_url, user_id, rec, send_pdf_options)
        return
    hint = "❌ সঠিক লিংক চেনা যায়নি।\nঅনুগ্রহ করে <code>http://</code> বা <code>https://</code> দিয়ে শুরু হওয়া সঠিক লিংক পাঠান।" if ("://" in text or "http" in text.lower() or "." in text) else "দয়া করে একটি PDF ফাইল অথবা পাবলিক PDF/ভিডিও লিংক পাঠান। সাহায্যের জন্য /help দেখুন।"
    await message.reply_text(hint, parse_mode="HTML")


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message or not user or not await ensure_access(update, context):
        return
    if is_admin(user.id) and context.user_data.pop("awaiting_admin_post", False):
        await broadcast_to_users(context, message, source_chat_id=message.chat_id, source_message_id=message.message_id)
        return
    if is_admin(user.id) and await submit_report_feedback(update, context):
        return
    if await submit_user_report(update, context):
        return
    rec = get_user_record(user.id)
    if rec.get("awaiting_thumb") and message.photo:
        thumb = next((p for p in reversed(message.photo) if max(p.width, p.height) <= 320), message.photo[0])
        rec = set_user_thumbnail(user.id, thumb.file_id)
        schedule_backup(context.bot)
        await message.reply_text("থাম্বনেইল সংরক্ষিত হয়েছে।")
        if await send_updated_pdf(update, context, rec):
            await message.reply_text("আপডেটকৃত PDF আপনার থাম্বনেইল সহ পাঠানো হয়েছে।")
