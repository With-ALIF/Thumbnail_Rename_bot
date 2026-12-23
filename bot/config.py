import os
import shutil
import tempfile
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


def make_work_dir(user_id: int) -> str:
    """Unique folder per task, so parallel downloads never share a file."""
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    return tempfile.mkdtemp(prefix=f"{user_id}_", dir=DOWNLOAD_DIR)


def remove_work_dir(path: str | None) -> None:
    """Remove a work folder, given the folder itself or a file inside it."""
    if not path:
        return
    root = os.path.abspath(DOWNLOAD_DIR)
    target = os.path.abspath(path)
    if os.path.dirname(target) != root:
        target = os.path.dirname(target)
    if os.path.dirname(target) == root:
        shutil.rmtree(target, ignore_errors=True)
