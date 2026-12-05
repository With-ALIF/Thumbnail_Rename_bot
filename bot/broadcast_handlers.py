import asyncio

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.access import is_admin, load_access
from bot.stats import load_stats


async def broadcast_to_users(
    context: ContextTypes.DEFAULT_TYPE,
    message: object,
    *,
    source_chat_id: int | None = None,
    source_message_id: int | None = None,
    post_text: str = "",
) -> None:
    stats_users = set(load_stats().get("users", {}).keys())
    access_data = load_access()
    allowed_set = {str(uid) for uid in access_data.get("allowed", [])}
    pending_set = {str(uid) for uid in access_data.get("pending", [])}
    target_ids = sorted({int(u) for u in (stats_users | allowed_set | pending_set) if str(u).isdigit()})
    if not target_ids:
        await message.reply_text("ℹ️ পোস্ট পাঠানোর মতো কোনো ইউজার পাওয়া যায়নি।")
        return

    status_msg = await message.reply_text(f"⏳ মোট {len(target_ids)} জন ইউজারের কাছে পোস্ট পাঠানো হচ্ছে...")
    sent_count = failed_count = 0
    for uid in target_ids:
        try:
            if source_chat_id is not None and source_message_id is not None:
                await context.bot.copy_message(chat_id=uid, from_chat_id=source_chat_id, message_id=source_message_id)
            else:
                await context.bot.send_message(chat_id=uid, text=post_text)
            sent_count += 1
        except TelegramError:
            failed_count += 1
        await asyncio.sleep(0.05)

    await status_msg.edit_text(
        f"<b>📢 পোস্ট সম্পন্ন হয়েছে!</b>\n\n• ✅ পাঠানো হয়েছে: {sent_count}\n• ❌ ব্যর্থ হয়েছে: {failed_count}",
        parse_mode="HTML",
    )


async def post_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message:
        return
    if not is_admin(user.id if user else None):
        await message.reply_text("⛔ Access Denied")
        return
    reply = message.reply_to_message
    post_text = " ".join(context.args).strip() if context.args else ""
    if not reply and not post_text:
        context.user_data["awaiting_admin_post"] = True
        cancel_kb = InlineKeyboardMarkup([[InlineKeyboardButton("বাতিল করুন ❌", callback_data="cancel_post")]])
        await message.reply_text(
            "<b>📢 প্রোডাক্ট / ব্রডকাস্ট পোস্ট</b>\n\n"
            "এখন আপনার প্রোডাক্ট পোস্টটি (ছবি, ভিডিও, ডকুমেন্ট বা টেক্সট) পাঠান — আমি সাথে সাথে সব ইউজারের কাছে পাঠিয়ে দেব।",
            reply_markup=cancel_kb,
            parse_mode="HTML",
        )
        return
    await broadcast_to_users(
        context,
        message,
        source_chat_id=reply.chat_id if reply else None,
        source_message_id=reply.message_id if reply else None,
        post_text=post_text,
    )
