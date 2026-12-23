from telegram.error import Conflict
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from bot.backup import restore_from_channel, schedule_backup
from bot.config import BOT_START_TIME, BOT_TOKEN
from bot.handlers import (
    allow_handler,
    button_handler,
    document_handler,
    health_handler,
    help_handler,
    photo_handler,
    post_handler,
    remove_handler,
    report_handler,
    start,
    text_handler,
    users_handler,
)
from bot.keepalive import start_keepalive_server
from bot.services import close_mtproto
from bot.stats import get_or_init_start_time


async def _post_init(app: Application) -> None:
    await restore_from_channel(app.bot)
    if get_or_init_start_time(BOT_START_TIME) == BOT_START_TIME:
        schedule_backup(app.bot)


async def _post_shutdown(app: Application) -> None:
    await close_mtproto()


async def _error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, Conflict):
        print("⚠️ Conflict: Another bot instance (e.g. Render) is already polling with this BOT_TOKEN.")
        return
    print(f"⚠️ Error: {context.error}")


def main() -> None:
    start_keepalive_server()
    app = (
        ApplicationBuilder()
        .token(BOT_TOKEN)
        .concurrent_updates(8)
        .connect_timeout(30)
        .read_timeout(180)
        .write_timeout(180)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )
    app.add_error_handler(_error_handler)

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_handler))
    app.add_handler(CommandHandler("report", report_handler))
    app.add_handler(CommandHandler("health", health_handler))
    app.add_handler(CommandHandler("allow", allow_handler))
    app.add_handler(CommandHandler("remove", remove_handler))
    app.add_handler(CommandHandler("users", users_handler))
    app.add_handler(CommandHandler("post", post_handler))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), text_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))

    print("🤖 Bot polling started...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
