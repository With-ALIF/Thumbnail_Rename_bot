from telegram import InlineKeyboardMarkup, Message
from telegram.error import TelegramError

BIG_FILE_THRESHOLD_BYTES = 2 * 1024 * 1024


class ProgressReporter:
    def __init__(
        self,
        status_msg: Message | None,
        total_bytes: int | None = None,
        label: str | None = None,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        self.status_msg = status_msg
        self.total_bytes = total_bytes
        self.label = label
        self.reply_markup = reply_markup
        self.last_step = 0

    def set_total(self, total_bytes: int | None) -> None:
        self.total_bytes = total_bytes

    def reset(
        self,
        label: str | None = None,
        total_bytes: int | None = None,
        reply_markup: InlineKeyboardMarkup | None = None,
    ) -> None:
        self.label = label
        self.total_bytes = total_bytes
        if reply_markup is not None:
            self.reply_markup = reply_markup
        self.last_step = 0

    @property
    def is_big_file(self) -> bool:
        return self.total_bytes is not None and self.total_bytes >= BIG_FILE_THRESHOLD_BYTES

    async def update(self, processed_bytes: int) -> None:
        if not self.status_msg or not self.is_big_file or not self.total_bytes:
            return

        pct = min(100, int(processed_bytes * 100 / self.total_bytes))
        step = (pct // 10) * 10
        if step >= 10 and step > self.last_step:
            self.last_step = step
            filled = step // 10
            bar = "█" * filled + "░" * (10 - filled)
            header = f"⏳ {self.label}" if self.label else "⏳ প্রসেসিং হচ্ছে..."
            try:
                await self.status_msg.edit_text(
                    f"{header}\n[{bar}] {step}%",
                    reply_markup=self.reply_markup,
                )
            except TelegramError:
                pass
