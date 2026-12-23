import json
import os
from typing import Any

from bot.config import DATA_FILE


def load_data() -> dict[str, dict[str, Any]]:
    if not os.path.exists(DATA_FILE):
        return {}
    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except json.JSONDecodeError:
        return {}


def save_data(data: dict[str, dict[str, Any]]) -> None:
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


data_store: dict[str, dict[str, Any]] = load_data()


def reload_data() -> None:
    data_store.clear()
    data_store.update(load_data())


def get_user_record(user_id: int) -> dict[str, Any]:
    key = str(user_id)
    if key not in data_store:
        data_store[key] = {
            "last_pdf_id": None,
            "original_name": None,
            "custom_name": None,
            "saved_custom_name": None,
            "thumbnail_file_id": None,
            "awaiting_name": False,
            "awaiting_thumb": False,
        }
    return data_store[key]


def set_user_thumbnail(user_id: int, file_id: str) -> dict[str, Any]:
    rec = get_user_record(user_id)
    rec["thumbnail_file_id"] = file_id
    rec["awaiting_thumb"] = False
    save_data(data_store)
    return rec


def set_user_custom_name(user_id: int, filename: str) -> dict[str, Any]:
    rec = get_user_record(user_id)
    rec["custom_name"] = filename
    rec["saved_custom_name"] = filename
    rec["awaiting_name"] = False
    save_data(data_store)
    return rec


def set_last_pdf(
    user_id: int,
    file_id: str,
    filename: str | None = None,
    message_id: int | None = None,
) -> dict[str, Any]:
    rec = get_user_record(user_id)
    rec["last_pdf_id"] = file_id
    # needed to download files over 20 MB through MTProto
    rec["last_pdf_message_id"] = message_id
    rec["original_name"] = filename
    rec["custom_name"] = filename
    save_data(data_store)
    return rec


def select_name_mode(user_id: int, *, use_existing: bool) -> dict[str, Any]:
    rec = get_user_record(user_id)
    if use_existing and rec.get("saved_custom_name"):
        saved_stem = os.path.splitext(rec["saved_custom_name"])[0]
        orig_ext = os.path.splitext(rec.get("original_name") or "")[1]
        if not orig_ext:
            orig_ext = os.path.splitext(rec["saved_custom_name"])[1]
        rec["custom_name"] = f"{saved_stem}{orig_ext}"
    else:
        rec["custom_name"] = rec.get("original_name") or rec.get("custom_name")
    save_data(data_store)
    return rec


def set_awaiting_state(user_id: int, *, name: bool | None = None, thumb: bool | None = None) -> dict[str, Any]:
    rec = get_user_record(user_id)
    if name is not None:
        rec["awaiting_name"] = name
    if thumb is not None:
        rec["awaiting_thumb"] = thumb
    save_data(data_store)
    return rec
