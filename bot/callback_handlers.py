import html

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.access import allow_user, is_admin, is_user_allowed, remove_user
from bot.access_guard import ensure_access
from bot.admin_handlers import ADMIN_REPLY_KEYBOARD
from bot.backup import schedule_backup
from bot.config import ADMIN_USERNAME
from bot.media_handlers import send_thumb_options
from bot.report_handlers import cancel_report_feedback, prompt_report_feedback, prompt_user_report
from bot.services import send_updated_pdf
from bot.stats import record_start
from bot.storage import get_user_record, select_name_mode, set_awaiting_state

HELP_TEXT = (
    "<b>❓ সাহায্য / ব্যবহারবিধি</b>\n\n"
    "<b>১. PDF রিনেম ও থাম্বনেইল পরিবর্তন:</b>\n"
    "• সরাসরি একটি PDF ফাইল পাঠান।\n"
    "• এরপর <b>নাম পরিবর্তন করো ✏️</b> বা <b>থাম্বনেইল পরিবর্তন করো 🖼️</b> বাটনে ক্লিক করুন।\n"
    "• একবার থাম্বনেইল সেট করলে পরবর্তীতে লিংক থেকে ডাউনলোড করা PDF-এও সেটি অটো যুক্ত হবে।\n\n"
    "<b>২. পাবলিক লিংক থেকে PDF ডাউনলোড:</b>\n"
    "• যেকোনো ডাইরেক্ট <code>.pdf</code> লিংক, Google Drive, Dropbox বা GitHub পাবলিক লিংক পাঠান।\n"
    "• বট PDF ডাউনলোড করে আপনার থাম্বনেইলসহ পাঠিয়ে দেবে।\n\n"
    "<b>৩. ভিডিও ডাউনলোড:</b>\n"
    "• YouTube, Facebook, Instagram, TikTok, X সহ যেকোনো পাবলিক ভিডিও লিংক পাঠান — বট সরাসরি ভিডিও ডাউনলোড করে পাঠাবে।\n\n"
    "<b>৪. Google Drive ফোল্ডার ডাউনলোড:</b>\n"
    "• পাবলিক Google Drive ফোল্ডার লিংক পাঠান — ফোল্ডারের সব ফাইল (সাবফোল্ডারসহ) একে একে ডাউনলোড করে পাঠানো হবে।\n"
    "• Google Docs, Sheets ও Slides PDF হিসেবে পাঠানো হবে।\n\n"
    "<b>📌 সীমাবদ্ধতা:</b> প্রতিটি ফাইল সর্বোচ্চ ৫০ MB, একবারে সর্বোচ্চ ৫০টি ফাইল প্রসেস করা যায়।\n"
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await ensure_access(update, context, force_notify=True):
        return
    if update.effective_user:
        record_start(update.effective_user.id)
        schedule_backup(context.bot)

    welcome_text = (
        "<b>👋 স্বাগতম!</b>\n\n"
        "এই বটের মাধ্যমে আপনি যেকোনো <b>ডকুমেন্ট ফাইল</b> (PDF, ZIP, DOCX ইত্যাদি) রিনেম ও কাস্টম থাম্বনেইল যুক্ত করতে পারবেন এবং পাবলিক লিংক থেকে <b>PDF, ভিডিও ও Google Drive ফোল্ডারের ফাইল</b> ডাউনলোড করতে পারবেন।\n\n"
        "<b>📌 ব্যবহারের নিয়ম:</b>\n"
        "১. যেকোনো <b>ফাইল/ডকুমেন্ট</b>, <b>পাবলিক PDF/ভিডিও লিংক</b> অথবা <b>Drive ফোল্ডার লিংক</b> পাঠান।\n"
        "২. প্রথমে ফাইলের <b>নাম</b> (আসল, আগের বা নতুন) নির্বাচন করুন।\n"
        "৩. এরপর <b>থাম্বনেইল</b> (নতুন বা সেভ করা) বেছে নিলেই আপডেটকৃত ফাইল পেয়ে যাবেন।\n\n"
        "শুরু করতে এখনই একটি ফাইল বা লিংক পাঠান। 📄"
    )
    if update.effective_user and is_admin(update.effective_user.id):
        await message.reply_text(welcome_text, reply_markup=ADMIN_REPLY_KEYBOARD, parse_mode="HTML")
    else:
        reply_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("সাহায্য / Help ❓", callback_data="help"),
                    InlineKeyboardButton("রিপোর্ট 🐞", callback_data="report"),
                ]
            ]
        )
        await message.reply_text(welcome_text, reply_markup=reply_markup, parse_mode="HTML")


async def help_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await ensure_access(update, context):
        return
    await message.reply_text(HELP_TEXT, parse_mode="HTML")


async def _handle_approval_callback(query: object, context: ContextTypes.DEFAULT_TYPE, user_id: int, data: str) -> None:
    if not is_admin(user_id):
        await query.message.reply_text("⛔ Access Denied")
        return
    action, raw_id = data.split(":", 1)
    if not raw_id.lstrip("-").isdigit():
        return
    target_id = int(raw_id)
    if action == "approve":
        allow_user(target_id)
        schedule_backup(context.bot)
        await query.edit_message_text(f"✅ <b>Approved:</b> <code>{target_id}</code>", parse_mode="HTML")
        msg = "🎉 অভিনন্দন! Admin আপনাকে বট ব্যবহারের অ্যাক্সেস দিয়েছেন।\nশুরু করতে /start দিন।"
    else:
        remove_user(target_id)
        schedule_backup(context.bot)
        await query.edit_message_text(f"❌ <b>Rejected:</b> <code>{target_id}</code>", parse_mode="HTML")
        msg = f"❌ আপনার অ্যাক্সেস অনুরোধ বাতিল করা হয়েছে। প্রয়োজনে @{ADMIN_USERNAME}-এ যোগাযোগ করুন।"
    try:
        await context.bot.send_message(chat_id=target_id, text=msg)
    except TelegramError:
        pass


async def button_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    if not query:
        return
    await query.answer()
    user_id = query.from_user.id
    data = query.data or ""

    if data.startswith(("approve:", "reject:")):
        await _handle_approval_callback(query, context, user_id, data)
        return

    if not is_user_allowed(user_id):
        await query.message.reply_text(
            f"🔒 এই বট ব্যবহার করতে @{ADMIN_USERNAME}-এর অনুমোদন প্রয়োজন।\nআপনার User ID: <code>{user_id}</code>",
            parse_mode="HTML",
        )
        return

    if data == "name_original":
        rec = select_name_mode(user_id, use_existing=False)
        chosen = rec.get("custom_name") or "document"
        await send_thumb_options(query.message, chosen, has_thumb=bool(rec.get("thumbnail_file_id")))
    elif data == "name_existing":
        rec = select_name_mode(user_id, use_existing=True)
        chosen = rec.get("custom_name") or "document"
        await send_thumb_options(query.message, chosen, has_thumb=bool(rec.get("thumbnail_file_id")))
    elif data == "rename":
        set_awaiting_state(user_id, name=True)
        await query.message.reply_text("নতুন ফাইলের নাম পাঠান:")
    elif data == "thumbnail":
        set_awaiting_state(user_id, thumb=True)
        await query.message.reply_text("নতুন থাম্বনেইল ছবি পাঠান:")
    elif data == "help":
        await query.message.reply_text(HELP_TEXT, parse_mode="HTML")
    elif data == "report":
        await prompt_user_report(query.message, context)
    elif data.startswith("report_reply:"):
        await prompt_report_feedback(query, context, user_id, data)
    elif data == "cancel_report_reply":
        await cancel_report_feedback(query, context, user_id)
    elif data == "cancel_post":
        context.user_data.pop("awaiting_admin_post", None)
        await query.edit_message_text("❌ ব্রডকাস্ট পোস্ট বাতিল করা হয়েছে।")
    elif data == "cancel_drive_folder":
        cancel_event = context.user_data.get("drive_folder_cancel")
        if cancel_event is not None:
            cancel_event.set()
            await query.edit_message_text("⏹️ প্রসেস বন্ধ করা হচ্ছে, অনুগ্রহ করে একটু অপেক্ষা করুন...")
        else:
            await query.edit_message_text("ℹ️ কোনো চলমান Drive ফোল্ডার প্রসেস পাওয়া যায়নি।")
    elif data == "apply_thumb":
        rec = get_user_record(user_id)
        if not rec.get("thumbnail_file_id"):
            await query.message.reply_text("কোনো থাম্বনেইল সেভ করা নেই। আগে একটি থাম্বনেইল সেট করুন।")
            return
        if await send_updated_pdf(update, context, rec):
            await query.message.reply_text("আপডেটকৃত ফাইল আপনার সেভ করা থাম্বনেইল সহ পাঠানো হয়েছে।")
    elif data == "send_no_thumb":
        rec = dict(get_user_record(user_id))
        rec["thumbnail_file_id"] = None
        if await send_updated_pdf(update, context, rec):
            await query.message.reply_text("আপডেটকৃত ফাইল পাঠানো হয়েছে।")
