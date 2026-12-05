import json
import os
from typing import Any

from bot.config import ADMIN_ID, ALLOWED_FILE


def _default_access() -> dict[str, Any]:
    return {"allowed": [], "pending": [], "profiles": {}}


def load_access() -> dict[str, Any]:
    if not os.path.exists(ALLOWED_FILE):
        return _default_access()
    try:
        with open(ALLOWED_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return _default_access()
        allowed = [int(x) for x in data.get("allowed", []) if str(x).isdigit()]
        pending = [int(x) for x in data.get("pending", []) if str(x).isdigit()]
        profiles = data.get("profiles")
        return {
            "allowed": allowed,
            "pending": pending,
            "profiles": profiles if isinstance(profiles, dict) else {},
        }
    except (OSError, json.JSONDecodeError, ValueError):
        return _default_access()


def save_access(data: dict[str, Any]) -> None:
    try:
        parent = os.path.dirname(ALLOWED_FILE)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(ALLOWED_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def is_admin(user_id: int | None) -> bool:
    return ADMIN_ID is not None and user_id is not None and user_id == ADMIN_ID


def is_user_allowed(user_id: int | None) -> bool:
    if user_id is None:
        return False
    if is_admin(user_id):
        return True
    data = load_access()
    return user_id in data["allowed"]


def save_user_profile(user_id: int, full_name: str | None, username: str | None) -> None:
    data = load_access()
    key = str(user_id)
    new_profile = {
        "name": full_name or "Unknown",
        "username": username or "",
    }
    if data["profiles"].get(key) != new_profile:
        data["profiles"][key] = new_profile
        save_access(data)


def get_user_profile(user_id: int) -> dict[str, str]:
    data = load_access()
    profile = data["profiles"].get(str(user_id))
    return profile if isinstance(profile, dict) else {}


def allow_user(user_id: int) -> bool:
    data = load_access()
    changed = False
    if user_id not in data["allowed"]:
        data["allowed"].append(user_id)
        changed = True
    if user_id in data["pending"]:
        data["pending"].remove(user_id)
        changed = True
    if changed:
        save_access(data)
    return changed


def remove_user(user_id: int) -> bool:
    data = load_access()
    changed = False
    if user_id in data["allowed"]:
        data["allowed"].remove(user_id)
        changed = True
    if user_id in data["pending"]:
        data["pending"].remove(user_id)
        changed = True
    if changed:
        save_access(data)
    return changed


def is_pending_notified(user_id: int) -> bool:
    data = load_access()
    return user_id in data["pending"] or user_id in data["allowed"]


def mark_pending_notified(user_id: int) -> bool:
    data = load_access()
    if user_id in data["pending"] or user_id in data["allowed"]:
        return False
    data["pending"].append(user_id)
    save_access(data)
    return True


def get_allowed_users() -> list[int]:
    return load_access()["allowed"]
