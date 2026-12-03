import html
import os
import re

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from bot.backup import schedule_backup
from bot.config import ADMIN_ID
from bot.downloader import download_pdf_from_url
from bot.progress import ProgressReporter
from bot.services import send_pdf_file, send_updated_pdf
from bot.stats import get_health_stats, record_start
from bot.storage import (
    get_user_record,
    set_awaiting_state,
    set_last_pdf,
    set_user_custom_name,
    set_user_thumbnail,
)


URL_PATTERN = re.compile(r"^https?://\S+$", re.IGNORECASE)


async def _send_pdf_options(update: Update, raw_filename: str, has_thumb: bool = False) -> None:
    message = update.effective_message
    if not message:
        return
    keyboard = [
        [InlineKeyboardButton("নাম পরিবর্তন করো ✏️", callback_data="rename")],
        [InlineKeyboardButton("থাম্বনেইল পরিবর্তন করো 🖼️", callback_data="thumbnail")],
    ]
    if has_thumb:
        keyboard.append([InlineKeyboardButton("সেভ করা থাম্বনেইলে পাঠাও ✅", callback_data="apply_thumb")])
    reply_markup = InlineKeyboardMarkup(keyboard)
    file_name = html.escape(raw_filename or "document.pdf")
    await message.reply_text(
        f"📄 <b>ফাইলের নাম:</b> <code>{file_name}</code>\n"
        "(কপি করতে নামের ওপর ক্লিক করুন)\n\n"
        f"আপনি কি <code>{file_name}</code>-এর নাম বা থাম্বনেইল পরিবর্তন করতে চান?",
        reply_markup=reply_markup,
        parse_mode="HTML",
    )


HELP_TEXT = (
    "<b>❓ সাহায্য / ব্যবহারবিধি</b>\n\n"
    "<b>১. PDF রিনেম ও থাম্বনেইল পরিবর্তন:</b>\n"
    "• সরাসরি একটি PDF ফাইল পাঠান।\n"
    "• এরপর <b>নাম পরিবর্তন করো ✏️</b> বা <b>থাম্বনেইল পরিবর্তন করো 🖼️</b> বাটনে ক্লিক করুন।\n"
    "• একবার থাম্বনেইল সেট করলে পরবর্তীতে লিংক থেকে ডাউনলোড করা PDF-এও সেটি অটো যুক্ত হবে।\n\n"
    "<b>২. পাবলিক লিংক থেকে PDF ডাউনলোড:</b>\n"
    "• যেকোনো ডাইরেক্ট <code>.pdf</code> লিংক, Google Drive, Dropbox বা GitHub পাবলিক লিংক পাঠান।\n"
    "• বট PDF ডাউনলোড করে আপনার থাম্বনেইলসহ পাঠিয়ে দেবে।\n\n"
    "<b>📌 সীমাবদ্ধতা:</b> সর্বোচ্চ ৫০ MB পর্যন্ত PDF প্রসেস করা যায়।\n"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    if update.effective_user:
        record_start(update.effective_user.id)
        schedule_backup(context.bot)
    welcome_text = (
        "<b>👋 স্বাগতম!</b>\n\n"
        "PDF Thumbnail Rename Bot এর মাধ্যমে আপনি সহজেই আপনার PDF ফাইলের <b>নাম</b> এবং <b>থাম্বনেইল</b> পরিবর্তন করতে পারবেন এবং যেকোনো পাবলিক লিংক থেকে PDF ডাউনলোড করতে পারবেন।\n\n"
        "<b>📌 ব্যবহারের নিয়ম:</b>\n"
        "১. প্রথমে একটি <b>PDF ফাইল</b> অথবা <b>পাবলিক PDF লিংক</b> পাঠান।\n"
        "২. এরপর বাটন থেকে <b>নাম পরিবর্তন</b> অথবা <b>থাম্বনেইল পরিবর্তন</b> বেছে নিন।\n"
        "৩. বট সাথে সাথে আপডেটকৃত PDF পাঠিয়ে দেবে।\n\n"
        "শুরু করতে এখনই একটি PDF অথবা লিংক পাঠান। 📄"
    )
    reply_markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton("সাহায্য / Help ❓", callback_data="help")]]
    )
    await message.reply_text(welcome_text, reply_markup=reply_markup, parse_mode="HTML")


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message:
        return
    await message.reply_text(HELP_TEXT, parse_mode="HTML")


async def health_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message:
        return
    if ADMIN_ID is None or not user or user.id != ADMIN_ID:
        await message.reply_text("⛔ Access Denied")
        return

    stats = get_health_stats()
    report = (
        "<b>🩺 Bot Health Report</b>\n\n"
        f"• <b>Bot Status:</b> {stats['bot_status']}\n"
        f"• <b>Total Users:</b> {stats['total_users']}\n"
        f"• <b>Today's New Users:</b> {stats['today_new_users']}"
    )
    await message.reply_text(report, parse_mode="HTML")


async def document_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not message.document:
        return

    doc = message.document
    is_pdf = "pdf" in (doc.mime_type or "").lower() or (
        bool(doc.file_name) and doc.file_name.lower().endswith(".pdf")
    )
    if not is_pdf:
        await message.reply_text("দয়া করে একটি PDF ফাইল আপলোড করুন।")
        return

    rec = set_last_pdf(user.id, doc.file_id, doc.file_name)
    await _send_pdf_options(update, doc.file_name or "document.pdf", has_thumb=bool(rec.get("thumbnail_file_id")))


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    user_id = query.from_user.id

    if query.data == "rename":
        set_awaiting_state(user_id, name=True)
        await query.message.reply_text("নতুন PDF নাম পাঠান:")
    elif query.data == "thumbnail":
        set_awaiting_state(user_id, thumb=True)
        await query.message.reply_text("নতুন থাম্বনেইল ছবি পাঠান:")
    elif query.data == "help":
        await query.message.reply_text(HELP_TEXT, parse_mode="HTML")
    elif query.data == "apply_thumb":
        rec = get_user_record(user_id)
        if not rec.get("thumbnail_file_id"):
            await query.message.reply_text("কোনো থাম্বনেইল সেভ করা নেই। আগে একটি থাম্বনেইল সেট করুন।")
            return
        await send_updated_pdf(update, context, rec)
        await query.message.reply_text("আপডেটকৃত PDF আপনার সেভ করা থাম্বনেইল সহ পাঠানো হয়েছে।")


async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user or not message.text:
        return

    user_id = user.id
    rec = get_user_record(user_id)
    text = message.text.strip()

    if rec.get("awaiting_name"):
        if not text.lower().endswith(".pdf"):
            text += ".pdf"
        rec = set_user_custom_name(user_id, text)
        schedule_backup(context.bot)
        await message.reply_text(f"PDF এর নতুন নাম সংরক্ষিত হলো: {text}")

        await send_updated_pdf(update, context, rec)
        await message.reply_text("আপডেটকৃত PDF পাঠানো হয়েছে।")
        return

    if URL_PATTERN.match(text):
        status_msg = await message.reply_text("⏳ প্রসেসিং হচ্ছে...")
        reporter = ProgressReporter(status_msg)
        pdf_path = None
        try:
            pdf_path, filename = await download_pdf_from_url(text, user_id, reporter=reporter)
            sent_msg = await send_pdf_file(
                update.effective_chat.id,
                context,
                pdf_path,
                filename,
                user_id,
                rec.get("thumbnail_file_id"),
            )
            if sent_msg.document:
                rec = set_last_pdf(user_id, sent_msg.document.file_id, filename)
            await status_msg.delete()
            await _send_pdf_options(update, filename, has_thumb=bool(rec.get("thumbnail_file_id")))
        except ValueError as exc:
            await status_msg.edit_text(f"❌ {exc}")
        except httpx.HTTPError:
            await status_msg.edit_text("❌ লিংকটি থেকে PDF ডাউনলোড করা যায়নি। নিশ্চিত করুন লিংকটি পাবলিক ও সচল।")
        finally:
            if pdf_path and os.path.exists(pdf_path):
                os.remove(pdf_path)
        return

    if "://" in text or "http" in text.lower() or "." in text:
        await message.reply_text(
            "❌ সঠিক লিংক চেনা যায়নি।\n"
            "অনুগ্রহ করে <code>http://</code> বা <code>https://</code> দিয়ে শুরু হওয়া একটি সঠিক পাবলিক PDF লিংক পাঠান।",
            parse_mode="HTML",
        )
    else:
        await message.reply_text(
            "দয়া করে একটি PDF ফাইল অথবা <code>https://</code> দিয়ে শুরু হওয়া একটি পাবলিক PDF লিংক পাঠান।\n"
            "সাহায্যের জন্য /help দেখুন।",
            parse_mode="HTML",
        )


async def photo_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return

    user_id = user.id
    rec = get_user_record(user_id)

    if rec.get("awaiting_thumb"):
        photo_sizes = message.photo
        if photo_sizes:
            file_id = photo_sizes[-1].file_id
            rec = set_user_thumbnail(user_id, file_id)
            schedule_backup(context.bot)
            await message.reply_text("থাম্বনেইল সংরক্ষিত হয়েছে।")

            await send_updated_pdf(update, context, rec)
            await message.reply_text("আপডেটকৃত PDF আপনার থাম্বনেইল সহ পাঠানো হয়েছে।")
