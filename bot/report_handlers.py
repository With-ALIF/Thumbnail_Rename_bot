import html

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.access import is_admin
from bot.access_guard import ensure_access
from bot.config import ADMIN_ID


async def prompt_user_report(message: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    context.user_data["awaiting_user_report"] = True
    await message.reply_text(
        "<b>🐞 সমস্যা / রিপোর্ট পাঠান</b>\n\n"
        "আপনার যেকোনো সমস্যা বা মতামত (টেক্সট বা স্ক্রিনশট) এখন পাঠান — আমি সরাসরি Admin-এর কাছে পাঠিয়ে দেব।\n"
        "<i>(বাতিল করতে <code>cancel</code> লিখুন)</i>",
        parse_mode="HTML",
    )


async def report_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message = update.effective_message
    if not message or not await ensure_access(update, context):
        return
    await prompt_user_report(message, context)


async def submit_user_report(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    if not context.user_data.pop("awaiting_user_report", False):
        return False

    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return True

    if message.text and message.text.strip().lower() in {"cancel", "/cancel"}:
        await message.reply_text("❌ রিপোর্ট পাঠানো বাতিল করা হয়েছে।")
        return True

    if ADMIN_ID is None:
        await message.reply_text("⚠️ Admin কনফিগার করা নেই।")
        return True

    full_name = html.escape(user.full_name or "Unknown")
    username = f"@{html.escape(user.username)}" if user.username else "N/A"
    header = (
        "<b>🐞 নতুন ইউজার রিপোর্ট</b>\n\n"
        f"• <b>নাম:</b> {full_name}\n"
        f"• <b>Username:</b> {username}\n"
        f"• <b>User ID:</b> <code>{user.id}</code>"
    )

    reply_markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton("ফিডব্যাক দিন 💬", callback_data=f"report_reply:{user.id}")]]
    )

    try:
        await context.bot.send_message(
            chat_id=ADMIN_ID,
            text=header,
            reply_markup=reply_markup,
            parse_mode="HTML",
        )
        await context.bot.copy_message(
            chat_id=ADMIN_ID,
            from_chat_id=message.chat_id,
            message_id=message.message_id,
        )
        await message.reply_text("✅ আপনার রিপোর্ট Admin-এর কাছে পাঠানো হয়েছে। ধন্যবাদ!")
    except TelegramError:
        await message.reply_text("❌ রিপোর্ট পাঠানো যায়নি। অনুগ্রহ করে পরে আবার চেষ্টা করুন।")

    return True


async def prompt_report_feedback(
    query: object,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    data: str,
) -> None:
    if not is_admin(user_id):
        await query.message.reply_text("⛔ Access Denied")
        return
    raw_id = data.split(":", 1)[1] if ":" in data else ""
    if not raw_id.lstrip("-").isdigit():
        return
    target_id = int(raw_id)
    context.user_data.pop("awaiting_admin_post", None)
    context.user_data["awaiting_report_reply"] = target_id
    cancel_kb = InlineKeyboardMarkup(
        [[InlineKeyboardButton("বাতিল করুন ❌", callback_data="cancel_report_reply")]]
    )
    await query.message.reply_text(
        "<b>💬 রিপোর্ট ফিডব্যাক পাঠান</b>\n\n"
        f"User ID <code>{target_id}</code>-এর জন্য আপনার ফিডব্যাক (টেক্সট, ছবি বা ডকুমেন্ট) পাঠান।\n"
        "<i>(বাতিল করতে <code>cancel</code> লিখুন বা নিচের বাটনে ক্লিক করুন)</i>",
        reply_markup=cancel_kb,
        parse_mode="HTML",
    )


async def cancel_report_feedback(
    query: object,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
) -> None:
    if not is_admin(user_id):
        await query.message.reply_text("⛔ Access Denied")
        return
    context.user_data.pop("awaiting_report_reply", None)
    await query.edit_message_text("❌ রিপোর্ট ফিডব্যাক পাঠানো বাতিল করা হয়েছে।")


async def submit_report_feedback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> bool:
    target_id = context.user_data.pop("awaiting_report_reply", None)
    if target_id is None:
        return False

    message = update.effective_message
    if not message:
        return True

    if message.text and message.text.strip().lower() in {"cancel", "/cancel"}:
        await message.reply_text("❌ রিপোর্ট ফিডব্যাক পাঠানো বাতিল করা হয়েছে।")
        return True

    reply_markup = InlineKeyboardMarkup(
        [[InlineKeyboardButton("রিপ্লাই / নতুন রিপোর্ট 🐞", callback_data="report")]]
    )

    try:
        if message.text:
            await context.bot.send_message(
                chat_id=target_id,
                text=f"<b>📩 Admin ফিডব্যাক:</b>\n\n{html.escape(message.text)}",
                reply_markup=reply_markup,
                parse_mode="HTML",
            )
        else:
            await context.bot.send_message(
                chat_id=target_id,
                text="<b>📩 Admin থেকে আপনার রিপোর্টের ফিডব্যাক এসেছে:</b>",
                parse_mode="HTML",
            )
            await context.bot.copy_message(
                chat_id=target_id,
                from_chat_id=message.chat_id,
                message_id=message.message_id,
                reply_markup=reply_markup,
            )
        await message.reply_text(
            f"✅ User ID <code>{target_id}</code>-এর কাছে আপনার ফিডব্যাক পাঠানো হয়েছে।",
            parse_mode="HTML",
        )
    except TelegramError:
        await message.reply_text("❌ ফিডব্যাক পাঠানো যায়নি (ইউজার বট ব্লক করে থাকতে পারেন)।")

    return True
