import asyncio
import base64
import binascii
import os
import re
import shutil
import tempfile
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from bot.config import make_work_dir, remove_work_dir
from bot.progress import ProgressReporter

MAX_VIDEO_SIZE_BYTES = 50 * 1024 * 1024
COOKIES_FILE = os.getenv("COOKIES_FILE", "cookies.txt")
INSTAGRAM_COOKIES_FILE = os.getenv("INSTAGRAM_COOKIES_FILE", "instagram_cookies.txt")
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

_YOUTUBE_CLIENT_FALLBACKS: tuple[str | None, ...] = (
    "mweb",
    None,
    "tv,web_safari",
    "web_embedded",
    "android_vr",  # does not support cookies, so it runs without them
)
_written_cookie_files: set[str] = set()
_cookies_lock = threading.Lock()
_RECOVERABLE_YT_MARKERS = (
    "http error 403",
    "403: forbidden",
    "forbidden",
    "http error 429",
    "too many requests",
    "sign in to confirm",
    "not a bot",
    "login required",
    "captcha",
    "po token",
    "gvs",
    "signature",
    "nsig",
    "sabr",
    "js challenge",
    "no player url available",
    "requested format is not available",
)
_NON_RECOVERABLE_YT_MARKERS = (
    "private video",
    "video unavailable",
    "this video has been removed",
    "account associated with this video has been terminated",
    "copyright",
)


class _VideoTooLargeError(ValueError):
    pass


class _YouTubeBotCheckError(ValueError):
    pass


class _YouTubeForbiddenError(ValueError):
    pass


class _YouTubeRateLimitError(ValueError):
    pass


class _YouTubePoTokenError(ValueError):
    pass


class _YouTubeSignatureError(ValueError):
    pass


def _redact_sensitive(text: str) -> str:
    cleaned = re.sub(r"(https?|socks5h?)://[^:\s/@]+:[^@\s/]+@", r"\1://***:***@", text)
    cleaned = re.sub(r"(po_token=)[^\s;\"']+", r"\1***", cleaned, flags=re.IGNORECASE)
    return cleaned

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


def _materialize_cookies_file(
    target_file: str,
    raw_env: str,
    b64_env: str,
    domain_marker: str,
) -> str | None:
    """Use a cookies file from disk, or materialize it from Render/local env vars."""
    with _cookies_lock:
        if target_file in _written_cookie_files and os.path.exists(target_file):
            return target_file

        raw_cookies = os.getenv(raw_env, "").strip()
        b64_cookies = os.getenv(b64_env, "").strip()
        if not raw_cookies and not b64_cookies:
            return target_file if os.path.exists(target_file) else None

        if b64_cookies:
            try:
                content = base64.b64decode(b64_cookies, validate=True).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError):
                print(f"⚠️ {b64_env} পড়া যায়নি; cookies ছাড়াই চেষ্টা করা হবে।")
                return target_file if os.path.exists(target_file) else None
        else:
            if "\\n" in raw_cookies and "\n" not in raw_cookies:
                raw_cookies = raw_cookies.replace("\\n", "\n")
            content = raw_cookies

        if domain_marker not in content.lower():
            print(f"⚠️ {domain_marker} cookie পাওয়া যায়নি; cookies ছাড়াই চেষ্টা করা হবে।")
            return target_file if os.path.exists(target_file) else None

        parent = os.path.dirname(os.path.abspath(target_file)) or "."
        os.makedirs(parent, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".cookies_", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fp:
                fp.write(content if content.endswith("\n") else content + "\n")
            os.replace(tmp_path, target_file)
        except Exception:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise
        _written_cookie_files.add(target_file)
        try:
            os.chmod(target_file, 0o600)
        except OSError:
            pass
        return target_file


def _resolve_cookies_file(is_instagram: bool = False) -> str | None:
    if is_instagram:
        return _materialize_cookies_file(
            INSTAGRAM_COOKIES_FILE,
            "INSTAGRAM_COOKIES",
            "INSTAGRAM_COOKIES_B64",
            "instagram.com",
        )
    return _materialize_cookies_file(
        COOKIES_FILE,
        "YOUTUBE_COOKIES",
        "YOUTUBE_COOKIES_B64",
        "youtube.com",
    )


def _get_impersonate_target(target_name: str = "chrome") -> Any:
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget

        return ImpersonateTarget.from_str(target_name)
    except Exception:
        return None


def _is_recoverable_youtube_error(msg: str) -> bool:
    if any(m in msg for m in _NON_RECOVERABLE_YT_MARKERS):
        return False
    return any(m in msg for m in _RECOVERABLE_YT_MARKERS)


def _classify_youtube_error(exc: Exception) -> Exception:
    msg = str(exc).lower()
    if "po token" in msg or "gvs" in msg:
        return _YouTubePoTokenError(str(exc))
    if "signature" in msg or "nsig" in msg or "js challenge" in msg or "no player url" in msg:
        return _YouTubeSignatureError(str(exc))
    if "sign in to confirm" in msg or "not a bot" in msg or "login required" in msg or "captcha" in msg:
        return _YouTubeBotCheckError(str(exc))
    if "429" in msg or "too many requests" in msg:
        return _YouTubeRateLimitError(str(exc))
    if "403" in msg or "forbidden" in msg:
        return _YouTubeForbiddenError(str(exc))
    return exc


def _extract_with_ydl(yt_dlp_mod: Any, opts: dict[str, Any], clean_url: str) -> tuple[dict[str, Any], str]:
    with yt_dlp_mod.YoutubeDL(opts) as ydl:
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
        return info, file_path


def _download_sync(
    url: str,
    user_id: int,
    loop: asyncio.AbstractEventLoop,
    reporter: ProgressReporter | None,
    work_dir: str,
) -> tuple[str, str]:
    try:
        import yt_dlp
    except ImportError as exc:
        raise ValueError("ভিডিও ডাউনলোডার (yt-dlp) ইনস্টল করা নেই।") from exc

    outtmpl = os.path.join(work_dir, f"{user_id}_video_%(id)s.%(ext)s")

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
        "b[ext=mp4][filesize<50M]/b[filesize<50M]/"
        "bv*[filesize<42M]+ba[filesize<8M]/"
        "bv*[filesize_approx<42M]+ba[filesize_approx<8M]/"
        "b[height<=720]/bv*[height<=720]+ba/"
        "b[height<=480]/bv*[height<=480]+ba/"
        "bv*[height<=360]+ba/b"
        if ffmpeg_path
        else "b[ext=mp4][filesize<50M]/b[filesize<50M]/b[height<=720]/b[height<=480]/b"
    )
    ydl_opts: dict[str, Any] = {
        "format": format_selector,
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [progress_hook],
        "overwrites": True,
        "max_filesize": MAX_VIDEO_SIZE_BYTES,
        "concurrent_fragment_downloads": 4,
        "socket_timeout": 15,
        "retries": 2,
        "fragment_retries": 2,
        "extractor_retries": 0,
    }
    clean_url = url.strip().rstrip("?")
    proxy = (os.getenv("VIDEO_PROXY") or os.getenv("YOUTUBE_PROXY") or "").strip()
    if proxy:
        ydl_opts["proxy"] = proxy
    host = urlparse(clean_url).netloc.lower()
    is_youtube = host == "youtube.com" or host.endswith(".youtube.com") or host in ("youtu.be", "www.youtu.be", "music.youtube.com")
    is_instagram = host == "instagram.com" or host.endswith(".instagram.com")

    cookies_file = _resolve_cookies_file(is_instagram=is_instagram)
    job_cookies: str | None = None
    if cookies_file:
        # private copy per download: parallel yt-dlp runs must not write one file
        job_cookies = os.path.join(work_dir, "cookies.txt")
        shutil.copyfile(cookies_file, job_cookies)
        ydl_opts["cookiefile"] = job_cookies
    if ffmpeg_path:
        ydl_opts["ffmpeg_location"] = ffmpeg_path
        ydl_opts["merge_output_format"] = "mp4"

    if is_youtube:
        impersonate_name = os.getenv("YOUTUBE_IMPERSONATE", "").strip()
        if impersonate_name:
            target = _get_impersonate_target(impersonate_name)
            if target is not None:
                ydl_opts["impersonate"] = target
        forced_client = os.getenv("YOUTUBE_PLAYER_CLIENT", "").strip()
        client_attempts: tuple[str | None, ...] = (forced_client,) if forced_client else _YOUTUBE_CLIENT_FALLBACKS
    elif is_instagram:
        ig_attempts: list[dict[str, Any]] = [{"use_cookies": False}]
        ig_impersonate = _get_impersonate_target()
        if ig_impersonate is not None:
            ig_attempts.append({"use_cookies": False, "impersonate": ig_impersonate})
        if job_cookies:
            ig_attempts.append({"use_cookies": True})
    else:
        client_attempts = (None,)

    last_error: Exception | None = None
    if is_instagram:
        for attempt, cfg in enumerate(ig_attempts):
            if attempt:
                time.sleep(min(1.5 * attempt, 3.0))
            opts = dict(ydl_opts)
            if not cfg.get("use_cookies"):
                opts.pop("cookiefile", None)
            if cfg.get("impersonate") is not None:
                opts["impersonate"] = cfg["impersonate"]
            try:
                info, file_path = _extract_with_ydl(yt_dlp, opts, clean_url)
                break
            except Exception as exc:
                last_error = exc
        else:
            assert last_error is not None
            raise last_error
    else:
        yt_po_token = os.getenv("YOUTUBE_PO_TOKEN", "").strip()
        pot_provider_url = (os.getenv("POT_PROVIDER_URL") or os.getenv("BGUTIL_POT_PROVIDER_URL") or "").strip()
        for attempt, player_client in enumerate(client_attempts):
            if attempt:
                time.sleep(min(0.4 * attempt, 1.5))
            opts = dict(ydl_opts)
            if player_client == "android_vr":
                opts.pop("cookiefile", None)
            extractor_args: dict[str, dict[str, list[str]]] = {}
            if player_client or yt_po_token:
                yt_args: dict[str, list[str]] = {}
                if player_client:
                    yt_args["player_client"] = [c.strip() for c in player_client.split(",") if c.strip()]
                if yt_po_token:
                    yt_args["po_token"] = [yt_po_token]
                extractor_args["youtube"] = yt_args
            if pot_provider_url:
                extractor_args["youtubepot-bgutilhttp"] = {"base_url": [pot_provider_url]}
            if extractor_args:
                opts["extractor_args"] = extractor_args
            try:
                info, file_path = _extract_with_ydl(yt_dlp, opts, clean_url)
                break
            except Exception as exc:
                msg = str(exc).lower()
                if not is_youtube or not _is_recoverable_youtube_error(msg):
                    raise
                last_error = exc
                print(
                    f"⚠️ YouTube client '{player_client or 'default'}' failed: "
                    f"{_redact_sensitive(str(exc))}"
                )
        else:
            assert last_error is not None
            raise _classify_youtube_error(last_error) from last_error

    if not os.path.exists(file_path):
        raise ValueError("ভিডিও ফাইলটি ডাউনলোড করা যায়নি (সম্ভবত ৫০ MB-এর বেশি বা প্রাইভেট লিংক)।")

    if os.path.getsize(file_path) > MAX_VIDEO_SIZE_BYTES:
        os.remove(file_path)
        raise ValueError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")

    title = _sanitize_title(str(info.get("title") or "Video"))
    return file_path, title


async def _resolve_instagram_share_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if "instagram.com" not in parsed.netloc.lower() or "/share/" not in parsed.path:
        return url
    for ua in ("TelegramBot (like TwitterBot)", "curl/8.5.0"):
        try:
            async with httpx.AsyncClient(
                follow_redirects=True, timeout=20.0, headers={"User-Agent": ua}
            ) as client:
                resp = await client.get(url.strip())
                resolved = str(resp.url).strip()
                if resolved and re.search(r"/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+", resolved):
                    return resolved.split("?")[0]
                match = re.search(
                    r"https?://(?:www\.)?instagram\.com/(?:reel|reels|p|tv)/[A-Za-z0-9_-]+/?",
                    resp.text,
                )
                if match:
                    return match.group(0)
        except httpx.HTTPError:
            continue
    return url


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
    *,
    work_dir: str,
) -> tuple[str, str, str]:
    clean_url = url.strip().rstrip("?")
    dest_path = os.path.join(work_dir, f"{user_id}_tiktok.mp4")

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
    """Return (file_path, title). The caller must call remove_work_dir(file_path)."""
    work_dir = make_work_dir(user_id)
    try:
        return await _download_video(url, user_id, reporter, work_dir)
    except BaseException:
        remove_work_dir(work_dir)
        raise


async def _download_video(
    url: str,
    user_id: int,
    reporter: ProgressReporter | None,
    work_dir: str,
) -> tuple[str, str]:
    loop = asyncio.get_running_loop()
    is_tiktok = "tiktok.com" in urlparse(url.strip()).netloc.lower()
    target_url = url

    if is_tiktok:
        try:
            file_path, title, _ = await _download_tiktok_fallback(
                url, user_id, reporter, work_dir=work_dir
            )
            return file_path, title
        except _VideoTooLargeError:
            raise
        except ValueError as exc:
            msg = str(exc)
            if msg.startswith("UNRESOLVED:"):
                target_url = msg.split(":", 1)[1] or url
        except Exception:
            pass
    elif "instagram.com" in urlparse(url.strip()).netloc.lower():
        target_url = await _resolve_instagram_share_url(url)

    try:
        return await asyncio.to_thread(
            _download_sync, target_url, user_id, loop, reporter, work_dir
        )
    except _YouTubePoTokenError as exc:
        print(f"⚠️ YouTube PO Token error ({target_url}): {_redact_sensitive(str(exc))}")
        raise ValueError(
            "YouTube PO Token পাওয়া যায়নি বা গ্রহণ হয়নি। YOUTUBE_PO_TOKEN অথবা POT_PROVIDER_URL সেট করুন।"
        ) from exc
    except _YouTubeSignatureError as exc:
        print(f"⚠️ YouTube signature extraction error ({target_url}): {_redact_sensitive(str(exc))}")
        raise ValueError(
            "YouTube সিগনেচার/JS চ্যালেঞ্জ এক্সট্র্যাক্ট করা যায়নি। yt-dlp ও deno আপডেট আছে কিনা দেখুন।"
        ) from exc
    except _YouTubeForbiddenError as exc:
        print(f"⚠️ YouTube 403 Forbidden ({target_url}): {_redact_sensitive(str(exc))}")
        raise ValueError(
            "YouTube সার্ভার থেকে HTTP 403 Forbidden এরর এসেছে। "
            "নতুন YOUTUBE_COOKIES_B64, PO Token বা VIDEO_PROXY ব্যবহার করুন।"
        ) from exc
    except _YouTubeRateLimitError as exc:
        print(f"⚠️ YouTube 429 Rate Limit ({target_url}): {_redact_sensitive(str(exc))}")
        raise ValueError("YouTube সার্ভার রিকোয়েস্ট লিমিট করেছে (429 Too Many Requests)। কিছুক্ষণ পর আবার চেষ্টা করুন।") from exc
    except _YouTubeBotCheckError as exc:
        print(f"⚠️ YouTube bot check after client rotation ({target_url}): {_redact_sensitive(str(exc))}")
        raise ValueError(
            "YouTube সার্ভার এই IP-তে Bot Check সক্রিয় করেছে। কিছুক্ষণ পর আবার চেষ্টা করুন; "
            "Render-এর মতো ক্লাউড IP-তে YOUTUBE_PROXY (রেসিডেনশিয়াল প্রক্সি) সেট করলে সমাধান হয়।"
        ) from exc
    except ValueError:
        raise
    except Exception as exc:
        print(f"⚠️ Video download failed ({target_url}): {_redact_sensitive(str(exc))}")
        msg = str(exc).lower()
        if "file is larger than max-filesize" in msg:
            raise ValueError("ভিডিওর সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।") from exc
        if "429" in msg or "too many requests" in msg:
            raise ValueError("সার্ভার রিকোয়েস্ট লিমিট করেছে (429 Too Many Requests)। কিছুক্ষণ পর আবার চেষ্টা করুন।") from exc
        if "sign in to confirm" in msg or "not a bot" in msg or "login required" in msg:
            raise ValueError("YouTube সার্ভার রিকোয়েস্ট ব্লক করেছে (Bot Check)। একটু পর আবার চেষ্টা করুন।") from exc
        raise ValueError("ভিডিও ডাউনলোড করা যায়নি। নিশ্চিত করুন লিংকটি পাবলিক ও সঠিক।") from exc
