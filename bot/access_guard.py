import html
from urllib.parse import quote

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.access import (
    is_pending_notified,
    is_user_allowed,
    mark_pending_notified,
    save_user_profile,
)
from bot.backup import schedule_backup
from bot.config import ADMIN_ID, ADMIN_USERNAME


async def ensure_access(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    *,
    force_notify: bool = False,
) -> bool:
    user = update.effective_user
    message = update.effective_message
    if not user:
        return False
    save_user_profile(user.id, user.full_name, user.username)
    if is_user_allowed(user.id):
        return True

    if message:
        username_line = f"@{user.username}" if user.username else "N/A"
        prefilled = (
            "আসসালামু আলাইকুম,\n"
            "আমি Thumbnail Rename Bot ব্যবহারের জন্য অ্যাক্সেস নিতে আগ্রহী।\n\n"
            f"• নাম: {user.full_name or 'N/A'}\n"
            f"• ইউজারনেম: {username_line}\n"
            f"• User ID: {user.id}\n\n"
            "অনুগ্রহ করে আমাকে বট ব্যবহারের অনুমতি দিন। ধন্যবাদ!"
        )
        admin_url = f"https://t.me/{ADMIN_USERNAME}?text={quote(prefilled)}"
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("Request Access💬", url=admin_url)]]
        )
        await message.reply_text(
            "<b>🔒 অ্যাক্সেস সীমাবদ্ধ</b>\n\n"
            "এই বটটি বর্তমানে শুধুমাত্র অনুমোদিত ব্যবহারকারীদের জন্য সংরক্ষিত।\n"
            "অ্যাক্সেস পেতে নিচের বাটনে ক্লিক করে Admin-কে আপনার রিকোয়েস্ট পাঠান:\n\n"
            f"🆔 <b>আপনার User ID:</b> <code>{user.id}</code>\n"
            "<i>(প্রয়োজনে আইডির ওপর ট্যাপ করে কপি করুন)</i>",
            reply_markup=keyboard,
            parse_mode="HTML",
        )

    if ADMIN_ID is not None and (force_notify or not is_pending_notified(user.id)):
        full_name = html.escape(user.full_name or "Unknown")
        username = f"@{html.escape(user.username)}" if user.username else "N/A"
        admin_keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Approve ✅", callback_data=f"approve:{user.id}"),
                    InlineKeyboardButton("Reject ❌", callback_data=f"reject:{user.id}"),
                ]
            ]
        )
        try:
            await context.bot.send_message(
                chat_id=ADMIN_ID,
                text=(
                    "<b>🔔 নতুন অ্যাক্সেস অনুরোধ</b>\n\n"
                    f"• <b>নাম:</b> {full_name}\n"
                    f"• <b>Username:</b> {username}\n"
                    f"• <b>User ID:</b> <code>{user.id}</code>"
                ),
                reply_markup=admin_keyboard,
                parse_mode="HTML",
            )
            mark_pending_notified(user.id)
            schedule_backup(context.bot)
        except TelegramError as exc:
            print(f"⚠️ Failed to notify admin ({ADMIN_ID}): {exc}")

    return False
