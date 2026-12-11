import html
import mimetypes
import os
import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from bot.config import DOWNLOAD_DIR
from bot.downloader import extract_gdrive_confirm_url
from bot.progress import ProgressReporter

MAX_FOLDER_FILES = 50
MAX_FOLDER_FILE_SIZE_BYTES = 50 * 1024 * 1024
MAX_FOLDER_DEPTH = 5
EMBEDDED_FOLDER_URL = "https://drive.google.com/embeddedfolderview"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

KIND_FILE = "file"
KIND_FOLDER = "folder"
KIND_DOCUMENT = "document"
KIND_SPREADSHEET = "spreadsheet"
KIND_PRESENTATION = "presentation"
KIND_FORM = "form"
KIND_DRAWING = "drawing"

_FOLDER_ID_RE = re.compile(r"/folders/([A-Za-z0-9_-]+)")
_FILE_LINK_RE = re.compile(
    r"^https://drive\.google\.com/file/d/([A-Za-z0-9_-]{10,})(?:/|$|\?)",
    re.IGNORECASE,
)
_DOCS_LINK_RE = re.compile(
    r"^https://docs\.google\.com/(document|spreadsheets|presentation|forms|drawings)"
    r"(?:/u/\d+)?/d/([A-Za-z0-9_-]{10,})(?:/|$|\?)",
    re.IGNORECASE,
)
_ANCHOR_RE = re.compile(
    r'<a\s+[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_TITLE_RE = re.compile(r"<title>(.*?)</title>", re.IGNORECASE | re.DOTALL)
_WHITESPACE_RE = re.compile(r"\s+")
_INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]+')

_DOCS_KIND_MAP = {
    "document": KIND_DOCUMENT,
    "spreadsheets": KIND_SPREADSHEET,
    "presentation": KIND_PRESENTATION,
    "forms": KIND_FORM,
    "drawings": KIND_DRAWING,
}
_EXPORT_KIND_PATHS = {
    KIND_DOCUMENT: "document",
    KIND_SPREADSHEET: "spreadsheets",
    KIND_PRESENTATION: "presentation",
    KIND_DRAWING: "drawings",
}


class DriveFolderError(ValueError):
    pass


class DriveFileTooLargeError(DriveFolderError):
    pass


class DriveFileNotDownloadableError(DriveFolderError):
    pass


@dataclass(frozen=True)
class DriveEntry:
    file_id: str
    name: str
    kind: str
    folder: str = ""


def _is_drive_host(host: str) -> bool:
    host = host.lower()
    return host == "drive.google.com" or host.endswith(".drive.google.com")


def extract_folder_id(url: str) -> str | None:
    parsed = urlparse(url.strip())
    if not _is_drive_host(parsed.netloc):
        return None
    match = _FOLDER_ID_RE.search(parsed.path)
    if match:
        return match.group(1)
    if "folderview" in parsed.path.lower():
        folder_id = parse_qs(parsed.query).get("id", [None])[0]
        if folder_id:
            return folder_id
    return None


def is_gdrive_folder_url(url: str) -> bool:
    return extract_folder_id(url) is not None


def _html_to_text(raw: str) -> str:
    text = html.unescape(_TAG_RE.sub(" ", raw))
    return _WHITESPACE_RE.sub(" ", text).strip()


def _sanitize_filename(name: str) -> str:
    name = _html_to_text(name)
    name = _INVALID_FILENAME_RE.sub("_", name)
    name = name.strip().rstrip(". ")
    if not name:
        return "file"
    if len(name) > 140:
        stem, extension = os.path.splitext(name)
        name = f"{stem[:120]}{extension[:19]}"
    return name


def _parse_folder_page(page: str) -> tuple[str, list[DriveEntry]]:
    title_match = _TITLE_RE.search(page)
    folder_name = _html_to_text(title_match.group(1)) if title_match else "Drive Folder"

    entries: list[DriveEntry] = []
    for href, inner_html in _ANCHOR_RE.findall(page):
        href = html.unescape(href).strip()
        parsed = urlparse(href)
        name = _html_to_text(inner_html)
        if not name:
            continue

        folder_match = _FOLDER_ID_RE.search(parsed.path)
        if folder_match and _is_drive_host(parsed.netloc):
            entries.append(
                DriveEntry(folder_match.group(1), name, KIND_FOLDER)
            )
            continue

        if _is_drive_host(parsed.netloc) and "folderview" in parsed.path.lower():
            folder_id = parse_qs(parsed.query).get("id", [None])[0]
            if folder_id:
                entries.append(DriveEntry(folder_id, name, KIND_FOLDER))
                continue

        file_match = _FILE_LINK_RE.match(href)
        if file_match:
            entries.append(DriveEntry(file_match.group(1), name, KIND_FILE))
            continue

        if _is_drive_host(parsed.netloc) and parsed.path.rstrip("/") in ("/open", "/uc"):
            file_id = parse_qs(parsed.query).get("id", [None])[0]
            if file_id and len(file_id) >= 10:
                entries.append(DriveEntry(file_id, name, KIND_FILE))
                continue

        docs_match = _DOCS_LINK_RE.match(href)
        if docs_match:
            kind = _DOCS_KIND_MAP.get(docs_match.group(1).lower())
            if kind:
                entries.append(
                    DriveEntry(docs_match.group(2), name, kind)
                )

    return folder_name, entries


async def _fetch_folder_page(client: httpx.AsyncClient, folder_id: str) -> str:
    response = await client.get(EMBEDDED_FOLDER_URL, params={"id": folder_id})
    if response.status_code in (401, 403, 404) or "accounts.google.com" in str(
        response.url
    ):
        raise DriveFolderError(
            "ফোল্ডারটি পাওয়া যায়নি অথবা পাবলিক নয়। Google Drive-এ ফোল্ডারটি "
            "'Anyone with the link' হিসেবে শেয়ার করা আছে কিনা নিশ্চিত করুন।"
        )
    response.raise_for_status()
    return response.text


async def _collect_folder_entries(
    client: httpx.AsyncClient,
    folder_id: str,
    folder_path: str,
    depth: int,
    entries: list[DriveEntry],
    seen_ids: set[str],
) -> str:
    page = await _fetch_folder_page(client, folder_id)
    folder_name, children = _parse_folder_page(page)

    for child in children:
        if len(entries) >= MAX_FOLDER_FILES:
            break
        if child.file_id in seen_ids:
            continue
        seen_ids.add(child.file_id)

        if child.kind == KIND_FOLDER:
            if depth + 1 < MAX_FOLDER_DEPTH:
                safe_folder_name = _sanitize_filename(child.name)
                child_path = (
                    f"{folder_path}/{safe_folder_name}"
                    if folder_path
                    else safe_folder_name
                )
                await _collect_folder_entries(
                    client,
                    child.file_id,
                    child_path,
                    depth + 1,
                    entries,
                    seen_ids,
                )
            continue

        entries.append(
            DriveEntry(child.file_id, child.name, child.kind, folder_path)
        )

    return _sanitize_filename(folder_name)


async def list_folder_entries(url: str) -> tuple[str, list[DriveEntry]]:
    folder_id = extract_folder_id(url)
    if not folder_id:
        raise DriveFolderError("সঠিক Google Drive ফোল্ডার লিংক পাওয়া যায়নি।")

    entries: list[DriveEntry] = []
    seen_ids: set[str] = set()
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=60.0,
        headers={"User-Agent": USER_AGENT},
    ) as client:
        folder_name = await _collect_folder_entries(
            client, folder_id, "", 0, entries, seen_ids
        )
    return folder_name, entries


def filename_for_entry(entry: DriveEntry) -> str:
    name = _sanitize_filename(entry.name)
    if entry.kind in _EXPORT_KIND_PATHS:
        stem = os.path.splitext(name)[0] or "document"
        return f"{_sanitize_filename(stem)}.pdf"
    return name


def _build_download_url(entry: DriveEntry) -> str:
    export_path = _EXPORT_KIND_PATHS.get(entry.kind)
    if export_path:
        return (
            f"https://docs.google.com/{export_path}/d/{entry.file_id}"
            "/export?format=pdf"
        )
    return f"https://drive.google.com/uc?export=download&id={entry.file_id}"


def _extract_header_filename(response: httpx.Response) -> str | None:
    cd = response.headers.get("content-disposition", "")
    utf8_match = re.search(r"filename\*=UTF-8''([^;\r\n]+)", cd, re.IGNORECASE)
    if utf8_match:
        return _sanitize_filename(unquote(utf8_match.group(1)).strip().strip('"'))
    plain_match = re.search(r'filename="?([^";\r\n]+)"?', cd, re.IGNORECASE)
    if plain_match:
        return _sanitize_filename(plain_match.group(1).strip())
    return None


def _resolve_final_filename(
    response: httpx.Response,
    entry: DriveEntry,
    fallback_name: str,
) -> str:
    if entry.kind in _EXPORT_KIND_PATHS:
        return fallback_name
    header_name = _extract_header_filename(response)
    chosen = header_name or fallback_name
    if not os.path.splitext(chosen)[1]:
        content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
        guessed_ext = mimetypes.guess_extension(content_type) if content_type else None
        if guessed_ext == ".jpe":
            guessed_ext = ".jpg"
        if guessed_ext:
            chosen = f"{chosen}{guessed_ext}"
    return chosen


async def _write_stream(
    response: httpx.Response,
    dest_path: str,
    reporter: ProgressReporter | None,
) -> None:
    content_length = response.headers.get("content-length")
    total_size = (
        int(content_length) if content_length and content_length.isdigit() else None
    )
    if total_size and total_size > MAX_FOLDER_FILE_SIZE_BYTES:
        raise DriveFileTooLargeError("ফাইলটির সাইজ ৫০ MB-এর বেশি")
    if reporter and total_size:
        reporter.set_total(total_size)

    downloaded = 0
    with open(dest_path, "wb") as fp:
        async for chunk in response.aiter_bytes(chunk_size=65536):
            downloaded += len(chunk)
            if downloaded > MAX_FOLDER_FILE_SIZE_BYTES:
                raise DriveFileTooLargeError("ফাইলটির সাইজ ৫০ MB-এর বেশি")
            fp.write(chunk)
            if reporter:
                await reporter.update(downloaded)

    if downloaded == 0:
        raise DriveFolderError("ফাইলটি খালি")


async def _stream_confirmed_file(
    client: httpx.AsyncClient,
    target_url: str,
    dest_path: str,
    entry: DriveEntry,
    fallback_name: str,
    reporter: ProgressReporter | None,
) -> str | None:
    async with client.stream("GET", target_url) as response:
        if response.status_code in (401, 403, 404):
            raise DriveFileNotDownloadableError("ফাইলটি পাবলিক নয় বা পাওয়া যায়নি")
        response.raise_for_status()
        content_type = response.headers.get("content-type", "").lower()
        if "text/html" in content_type:
            return None
        final_name = _resolve_final_filename(response, entry, fallback_name)
        await _write_stream(response, dest_path, reporter)
        return final_name


async def download_drive_entry(
    entry: DriveEntry,
    user_id: int,
    index: int,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str]:
    if entry.kind == KIND_FORM:
        raise DriveFileNotDownloadableError("Google Form সরাসরি ডাউনলোড করা যায় না")

    filename = filename_for_entry(entry)
    extension = os.path.splitext(filename)[1] or ".bin"
    dest_path = os.path.join(DOWNLOAD_DIR, f"{user_id}_drive_{index}{extension}")
    url = _build_download_url(entry)

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=60.0,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            async with client.stream("GET", url) as response:
                if response.status_code in (401, 403, 404):
                    raise DriveFileNotDownloadableError(
                        "ফাইলটি পাবলিক নয় বা পাওয়া যায়নি"
                    )
                response.raise_for_status()

                content_type = response.headers.get("content-type", "").lower()
                if "text/html" in content_type:
                    body = (await response.aread()).decode("utf-8", errors="ignore")
                    confirm_urls: list[str] = []
                    parsed_confirm = extract_gdrive_confirm_url(body)
                    if parsed_confirm:
                        confirm_urls.append(parsed_confirm)
                    if entry.kind == KIND_FILE:
                        confirm_urls.append(
                            f"https://drive.usercontent.google.com/download?id={entry.file_id}&export=download&confirm=t"
                        )
                    for candidate_url in confirm_urls:
                        resolved_name = await _stream_confirmed_file(
                            client, candidate_url, dest_path, entry, filename, reporter
                        )
                        if resolved_name:
                            return dest_path, resolved_name
                    raise DriveFileNotDownloadableError(
                        "ফাইলটি সরাসরি ডাউনলোড করা যায়নি"
                    )

                filename = _resolve_final_filename(response, entry, filename)
                await _write_stream(response, dest_path, reporter)
    except Exception:
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except OSError:
                pass
        raise

    return dest_path, filename
