import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN is not set. Please define it in the .env file.")

_admin_raw = os.getenv("ADMIN_ID", "").strip()
ADMIN_ID: int | None = int(_admin_raw) if _admin_raw.isdigit() else None

DATA_FILE: str = os.getenv("DATA_FILE", "user_data.json")
STATS_FILE: str = os.getenv("STATS_FILE", "stats.json")
DOWNLOAD_DIR: str = os.getenv("DOWNLOAD_DIR", "downloads")

os.makedirs(DOWNLOAD_DIR, exist_ok=True)
