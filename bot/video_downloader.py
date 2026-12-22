import asyncio
import base64
import binascii
import os
import re
import shutil
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from bot.config import DOWNLOAD_DIR
from bot.progress import ProgressReporter

MAX_VIDEO_SIZE_BYTES = 50 * 1024 * 1024
COOKIES_FILE = os.getenv("COOKIES_FILE", "cookies.txt")
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_YOUTUBE_CLIENT_FALLBACKS: tuple[str | None, ...] = (
    None,  
    "tv,web_safari",
    "android_vr",
    "tv_downgraded",
    "web_embedded",
)
_BOT_CHECK_MARKERS = (
    "sign in to confirm",
    "not a bot",
    "login required",
    "captcha",
    "http error 403",
)


class _VideoTooLargeError(ValueError):
    pass


class _YouTubeBotCheckError(ValueError):
    pass

VIDEO_HOSTS = (
    "youtube.com",
    "youtu.be",
    "facebook.com",
    "fb.watch",
    "instagram.com",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "reddit.com",
    "vimeo.com",
    "dailymotion.com",
    "threads.net",
    "pinterest.com",
    "pin.it",
    "snapchat.com",
)

VIDEO_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm", ".m4v")


def is_video_url(url: str) -> bool:
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()
    path = parsed.path.lower()
    if any(host == vh or host.endswith(f".{vh}") for vh in VIDEO_HOSTS):
        return True
    return path.endswith(VIDEO_EXTENSIONS)


def _sanitize_title(title: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", title or "video").strip()
    return (cleaned[:80] or "video").strip()


def _get_ffmpeg_path() -> str | None:
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _resolve_cookies_file() -> str | None:
    """Use cookies.txt from disk, or materialize it from a Render/local env var."""
    raw_cookies = os.getenv("YOUTUBE_COOKIES", "").strip()
    b64_cookies = os.getenv("YOUTUBE_COOKIES_B64", "").strip()
    if not raw_cookies and not b64_cookies:
        return COOKIES_FILE if os.path.exists(COOKIES_FILE) else None

    if b64_cookies:
        try:
            content = base64.b64decode(b64_cookies, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            print("⚠️ YOUTUBE_COOKIES_B64 পড়া যায়নি; cookies ছাড়াই চেষ্টা করা হবে।")
            return COOKIES_FILE if os.path.exists(COOKIES_FILE) else None
    else:
        if "\\n" in raw_cookies and "\n" not in raw_cookies:
            raw_cookies = raw_cookies.replace("\\n", "\n")
        content = raw_cookies

    if "youtube.com" not in content.lower():
        print("⚠️ YouTube cookie পাওয়া যায়নি; cookies ছাড়াই চেষ্টা করা হবে।")
        return COOKIES_FILE if os.path.exists(COOKIES_FILE) else None

    with open(COOKIES_FILE, "w", encoding="utf-8", newline="\n") as fp:
        fp.write(content if content.endswith("\n") else content + "\n")
    try:
        os.chmod(COOKIES_FILE, 0o600)
    except OSError:
        pass
    return COOKIES_FILE


def _download_sync(
    url: str,
    user_id: int,
    loop: asyncio.AbstractEventLoop,
    reporter: ProgressReporter | None,
) -> tuple[str, str]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise ValueError("ভিডিও ডাউনলোডার (yt-dlp) ইনস্টল করা নেই।") from exc

    outtmpl = os.path.join(DOWNLOAD_DIR, f"{user_id}_video_%(id)s.%(ext)s")

    def progress_hook(d: dict[str, Any]) -> None:
        if not reporter or d.get("status") != "downloading":
            return
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        downloaded = d.get("downloaded_bytes") or 0
        if total and total > 0:
            reporter.set_total(int(total))
            asyncio.run_coroutine_threadsafe(reporter.update(int(downloaded)), loop)

    ffmpeg_path = _get_ffmpeg_path()
    format_selector = (
        "bv*[filesize<42M]+ba[filesize<8M]/b[filesize<50M]/"
        "bv*[height<=720]+ba/b[height<=720]/"
        "bv*[height<=480]+ba/b[height<=480]/"
        "bv*[height<=360]+ba/b"
        if ffmpeg_path
        else "b[filesize<50M]/b[height<=720]/b[height<=480]/b"
    )
    ydl_opts: dict[str, Any] = {
        "format": format_selector,
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "overwrites": True,
        "socket_timeout": 20,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 0,
        "sleep_requests": 1,
    }
    cookies_file = _resolve_cookies_file()
    if cookies_file:
        ydl_opts["cookiefile"] = cookies_file
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = ffmpeg_path
        ydl_opts["merge_output_format"] = "mp4"

    clean_url = url.strip().rstrip("?")
    host = urlparse(clean_url).netloc.lower()
    is_youtube = host == "youtube.com" or host.endswith(".youtube.com") or host in ("youtu.be", "www.youtu.be", "music.youtube.com")
    if is_youtube:
        proxy = os.getenv("YOUTUBE_PROXY", "").strip()
        if proxy:
            ydl_opts["proxy"] = proxy
        impersonate = os.getenv("YOUTUBE_IMPERSONATE", "").strip()
        if impersonate:
            ydl_opts["impersonate"] = impersonate
        forced_client = os.getenv("YOUTUBE_PLAYER_CLIENT", "").strip()
        client_attempts: tuple[str | None, ...] = (forced_client,) if forced_client else _YOUTUBE_CLIENT_FALLBACKS
    else:
        client_attempts = (None,)

    last_error: Exception | None = None
    for attempt, player_client in enumerate(client_attempts):
        if attempt:
            time.sleep(min(1.5 * attempt, 4.0))
        opts = dict(ydl_opts)
        if player_client:
            opts["extractor_args"] = {
                "youtube": {
                    "player_client": [c.strip() for c in player_client.split(",") if c.strip()],
                }
            }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(clean_url, download=True)
                if not info:
                    raise ValueError("এই লিংক থেকে কোনো ভিডিও পাওয়া যায়নি।")
                if "entries" in info and info["entries"]:
                    info = info["entries"][0]
                requested = info.get("requested_downloads") or []
                file_path = (
                    requested[0].get("filepath")
                    if requested and isinstance(requested[0], dict)
                    else None
                ) or ydl.prepare_filename(info)
            break
        except Exception as exc:
            msg = str(exc).lower()
            if not is_youtube or not any(marker in msg for marker in _BOT_CHECK_MARKERS):
                raise
            last_error = exc
            print(f"WARNING: YouTube client '{player_client or 'default'}' blocked: {exc}")
    else:
        raise _YouTubeBotCheckError(str(last_error)) from last_error

    if not os.path.exists(file_path):
        raise ValueError("ভিডিও ফাইলটি ডাউনলোড করা যায়নি (সম্ভবত ৫০ MB-এর বেশি বা প্রাইভেট লিংক)।")

    if os.path.getsize(file_path) > MAX_VIDEO_SIZE_BYTES:
        os.remove(file_path)
        raise ValueError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")

    title = _sanitize_title(str(info.get("title") or "Video"))
    return file_path, title


async def _resolve_tiktok_url(client: httpx.AsyncClient, url: str) -> str:
    host = urlparse(url).netloc.lower()
    if host.startswith(("vm.tiktok.com", "vt.tiktok.com")) or "/t/" in url:
        try:
            resp = await client.get(url)
            resolved = str(resp.url).strip()
            if resolved and "tiktok.com" in urlparse(resolved).netloc.lower():
                return resolved.split("?")[0]
        except httpx.HTTPError:
            pass
    return url


async def _fetch_tikwm_data(client: httpx.AsyncClient, target_url: str) -> dict[str, Any] | None:
    for attempt in range(2):
        api_resp = await client.get("https://www.tikwm.com/api/", params={"url": target_url})
        if api_resp.status_code == 429 and attempt == 0:
            await asyncio.sleep(1.2)
            continue
        api_resp.raise_for_status()
        payload = api_resp.json()
        if isinstance(payload, dict):
            data = payload.get("data")
            if isinstance(data, dict) and (data.get("play") or data.get("hdplay") or data.get("wmplay")):
                return data
            msg = str(payload.get("msg") or "").lower()
            if attempt == 0 and ("limit" in msg or "frequent" in msg or "busy" in msg):
                await asyncio.sleep(1.2)
                continue
        return None
    return None


async def _download_tiktok_fallback(
    url: str,
    user_id: int,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str, str]:
    clean_url = url.strip().rstrip("?")
    dest_path = os.path.join(DOWNLOAD_DIR, f"{user_id}_tiktok.mp4")

    headers = {"User-Agent": _BROWSER_UA}
    async with httpx.AsyncClient(follow_redirects=True, timeout=60.0, headers=headers) as client:
        resolved_url = await _resolve_tiktok_url(client, clean_url)
        data = await _fetch_tikwm_data(client, clean_url)
        if not data and resolved_url != clean_url:
            data = await _fetch_tikwm_data(client, resolved_url)

        video_url = (
            data.get("play") or data.get("hdplay") or data.get("wmplay")
            if isinstance(data, dict)
            else None
        )
        if not video_url:
            raise ValueError(f"UNRESOLVED:{resolved_url}")

        if isinstance(video_url, str) and video_url.startswith("/"):
            video_url = f"https://www.tikwm.com{video_url}"

        title = _sanitize_title(str(data.get("title") or "TikTok Video"))
        async with client.stream("GET", video_url) as stream_resp:
            stream_resp.raise_for_status()
            content_length = stream_resp.headers.get("content-length")
            total_size = int(content_length) if content_length and content_length.isdigit() else None
            if total_size and total_size > MAX_VIDEO_SIZE_BYTES:
                raise _VideoTooLargeError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")
            if reporter and total_size:
                reporter.set_total(total_size)

            downloaded = 0
            with open(dest_path, "wb") as fp:
                async for chunk in stream_resp.aiter_bytes(chunk_size=65536):
                    downloaded += len(chunk)
                    if downloaded > MAX_VIDEO_SIZE_BYTES:
                        raise _VideoTooLargeError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")
                    fp.write(chunk)
                    if reporter:
                        await reporter.update(downloaded)

    return dest_path, title, resolved_url


async def download_video_from_url(
    url: str,
    user_id: int,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str]:
    loop = asyncio.get_running_loop()
    is_tiktok = "tiktok.com" in urlparse(url.strip()).netloc.lower()
    target_url = url

    if is_tiktok:
        try:
            file_path, title, _ = await _download_tiktok_fallback(url, user_id, reporter)
            return file_path, title
        except _VideoTooLargeError:
            raise
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("UNRESOLVED:"):
                target_url = msg.split(":", 1)[1] or url
        except Exception:
            pass

    try:
        return await asyncio.to_thread(_download_sync, target_url, user_id, loop, reporter)
    except _YouTubeBotCheckError as exc:
        print(f"⚠️ YouTube bot check after client rotation ({target_url}): {exc}")
        raise ValueError(
            "YouTube সার্ভার এই IP-তে Bot Check সক্রিয় করেছে। কিছুক্ষণ পর আবার চেষ্টা করুন; "
            "Render-এর মতো ক্লাউড IP-তে YOUTUBE_PROXY (রেসিডেনশিয়াল প্রক্সি) সেট করলে সমাধান হয়।"
        ) from exc
    except ValueError:
        raise
    except Exception as exc:
        print(f"⚠️ Video download failed ({target_url}): {exc}")
        msg = str(exc).lower()
        if "file is larger than max-filesize" in msg:
            raise ValueError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।") from exc
        if "sign in to confirm" in msg or "not a bot" in msg or "login required" in msg:
            raise ValueError("YouTube সার্ভার রিকোয়েস্ট ব্লক করেছে (Bot Check)। একটু পর আবার চেষ্টা করুন।") from exc
        raise ValueError("ভিডিও ডাউনলোড করা যায়নি। নিশ্চিত করুন লিংকটি পাবলিক ও সঠিক।") from exc
