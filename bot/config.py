import os
import time
from dotenv import load_dotenv

load_dotenv()

BOT_START_TIME: float = time.time()

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is not set. Please define it in the .env file.")


def _parse_optional_int(env_name: str) -> int | None:
    raw = os.getenv(env_name, "").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


ADMIN_ID: int | None = _parse_optional_int("ADMIN_ID")
ADMIN_USERNAME: str = os.getenv("ADMIN_USERNAME", "ALIF1230").strip().lstrip("@")
BACKUP_CHANNEL_ID: int | None = _parse_optional_int("BACKUP_CHANNEL_ID")
BACKUP_MESSAGE_ID: int | None = _parse_optional_int("BACKUP_MESSAGE_ID")
API_ID: int | None = _parse_optional_int("API_ID")
API_HASH: str = os.getenv("API_HASH", "").strip()

DATA_FILE: str = os.getenv("DATA_FILE", "user_data.json")
STATS_FILE: str = os.getenv("STATS_FILE", "stats.json")
ALLOWED_FILE: str = os.getenv("ALLOWED_FILE", "allowed_users.json")
DOWNLOAD_DIR: str = os.getenv("DOWNLOAD_DIR", "downloads")

os.makedirs(DOWNLOAD_DIR, exist_ok=True)
