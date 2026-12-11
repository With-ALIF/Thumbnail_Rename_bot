from datetime import datetime, timezone
import json
import os
from typing import Any

from bot.config import STATS_FILE


def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _default_stats() -> dict[str, Any]:
    return {"users": {}}


def load_stats() -> dict[str, Any]:
    if not os.path.exists(STATS_FILE):
        return _default_stats()
    try:
        with open(STATS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _default_stats()
        users = data.get("users")
        result: dict[str, Any] = {"users": users if isinstance(users, dict) else {}}
        start_time = data.get("start_time")
        if isinstance(start_time, (int, float)) and start_time > 0:
            result["start_time"] = float(start_time)
        return result
    except (OSError, json.JSONDecodeError):
        return _default_stats()


def get_or_init_start_time(fallback: float) -> float:
    data = load_stats()
    start_time = data.get("start_time")
    if isinstance(start_time, (int, float)) and start_time > 0:
        return float(start_time)
    data["start_time"] = float(fallback)
    save_stats(data)
    return float(fallback)


def save_stats(data: dict[str, Any]) -> None:
    try:
        parent = os.path.dirname(STATS_FILE)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def record_start(user_id: int) -> None:
    data = load_stats()
    key = str(user_id)
    if key not in data["users"]:
        data["users"][key] = _today_str()
        save_stats(data)


def get_health_stats() -> dict[str, int | str]:
    data = load_stats()
    users: dict[str, str] = data["users"]
    today = _today_str()
    today_new_users = sum(1 for join_date in users.values() if join_date == today)
    return {
        "bot_status": "Online",
        "total_users": len(users),
        "today_new_users": today_new_users,
    }
