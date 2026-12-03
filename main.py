from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    MessageHandler,
    filters,
)

from bot.backup import restore_from_channel
from bot.config import BOT_TOKEN
from bot.handlers import (
    button_handler,
    document_handler,
    health_handler,
    help_handler,
    photo_handler,
    start,
    text_handler,
)
from bot.keepalive import start_keepalive_server


async def _post_init(app: Application) -> None:
    await restore_from_channel(app.bot)


def main() -> None:
    start_keepalive_server()
    app = ApplicationBuilder().token(BOT_TOKEN).post_init(_post_init).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_handler))
    app.add_handler(CommandHandler("health", health_handler))
    app.add_handler(MessageHandler(filters.Document.ALL, document_handler))
    app.add_handler(CallbackQueryHandler(button_handler))
    app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND), text_handler))
    app.add_handler(MessageHandler(filters.PHOTO, photo_handler))

    print("🤖 Bot polling started...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
