import html

from telegram import ReplyKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from bot.access import (
    allow_user,
    get_allowed_users,
    get_user_profile,
    is_admin,
    remove_user,
    save_user_profile,
)
from bot.backup import schedule_backup
from bot.stats import get_health_stats
from bot.system_info import get_system_metrics

ADMIN_BTN_POST = "📢 Post"
ADMIN_BTN_USERS = "👥 Users"
ADMIN_BTN_HEALTH = "🩺 Health Report"

ADMIN_REPLY_KEYBOARD = ReplyKeyboardMarkup(
    [[ADMIN_BTN_POST, ADMIN_BTN_USERS], [ADMIN_BTN_HEALTH]],
    resize_keyboard=True,
)


async def health_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message:
        return
    if not is_admin(user.id if user else None):
        await message.reply_text("⛔ Access Denied")
        return
    stats = get_health_stats()
    sys_info = get_system_metrics()
    report = (
        "<b>🩺 Bot Health Report</b>\n\n"
        f"• <b>Bot Status:</b> {stats['bot_status']}\n"
        f"• <b>Uptime:</b> <code>{sys_info['uptime']}</code>\n"
        f"• <b>Total Users:</b> {stats['total_users']}\n"
        f"• <b>Today's New Users:</b> {stats['today_new_users']}\n"
        f"• <b>Approved Users:</b> {len(get_allowed_users())}\n\n"
        "<b>🖥 Server Resources:</b>\n"
        f"• <b>CPU Usage:</b> {sys_info['cpu']}\n"
        f"• <b>Server RAM:</b> {sys_info['ram']}\n"
        f"• <b>Bot RAM:</b> {sys_info['bot_ram']}"
    )
    await message.reply_text(report, parse_mode="HTML")


async def allow_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message:
        return
    if not is_admin(user.id if user else None):
        await message.reply_text("⛔ Access Denied")
        return
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await message.reply_text("ব্যবহার: <code>/allow 123456789</code>", parse_mode="HTML")
        return
    target_id = int(context.args[0])
    allow_user(target_id)
    schedule_backup(context.bot)
    await message.reply_text(f"✅ User <code>{target_id}</code>-কে অ্যাক্সেস দেওয়া হয়েছে।", parse_mode="HTML")
    try:
        await context.bot.send_message(
            chat_id=target_id,
            text="🎉 অভিনন্দন! Admin আপনাকে বট ব্যবহারের অ্যাক্সেস দিয়েছেন।\nশুরু করতে /start দিন।",
        )
    except TelegramError:
        pass


async def remove_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message:
        return
    if not is_admin(user.id if user else None):
        await message.reply_text("⛔ Access Denied")
        return
    if not context.args or not context.args[0].lstrip("-").isdigit():
        await message.reply_text("ব্যবহার: <code>/remove 123456789</code>", parse_mode="HTML")
        return
    target_id = int(context.args[0])
    removed = remove_user(target_id)
    schedule_backup(context.bot)
    msg = (
        f"🚫 User <code>{target_id}</code>-এর অ্যাক্সেস বাতিল করা হয়েছে।"
        if removed
        else f"ℹ️ User <code>{target_id}</code> অনুমোদিত তালিকায় ছিল না।"
    )
    await message.reply_text(msg, parse_mode="HTML")


async def users_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    message, user = update.effective_message, update.effective_user
    if not message:
        return
    if not is_admin(user.id if user else None):
        await message.reply_text("⛔ Access Denied")
        return
    allowed = get_allowed_users()
    if not allowed:
        await message.reply_text("👥 কোনো অনুমোদিত ইউজার নেই।")
        return
    lines: list[str] = []
    updated = False
    for uid in allowed:
        profile = get_user_profile(uid)
        if not profile.get("name"):
            try:
                chat = await context.bot.get_chat(uid)
                save_user_profile(uid, chat.full_name, chat.username)
                profile = get_user_profile(uid)
                updated = True
            except TelegramError:
                pass
        name = html.escape(profile.get("name") or "Unknown")
        uname = f"@{html.escape(profile['username'])}" if profile.get("username") else "N/A"
        lines.append(f"• <b>{name}</b> ({uname}) — <code>{uid}</code>")
    if updated:
        schedule_backup(context.bot)
    await message.reply_text(f"<b>👥 অনুমোদিত ইউজার ({len(allowed)}):</b>\n\n" + "\n".join(lines), parse_mode="HTML")
