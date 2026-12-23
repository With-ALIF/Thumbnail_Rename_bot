import html
import os
import re
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

import httpx

from bot.config import make_work_dir, remove_work_dir
from bot.progress import ProgressReporter

MAX_PDF_SIZE_BYTES = 50 * 1024 * 1024
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


def normalize_pdf_url(url: str) -> str:
    parsed = urlparse(url.strip())
    host = parsed.netloc.lower()

    if "drive.google.com" in host:
        match = re.search(r"/file/d/([a-zA-Z0-9_-]+)", parsed.path)
        file_id = match.group(1) if match else parse_qs(parsed.query).get("id", [None])[0]
        if file_id:
            return f"https://drive.google.com/uc?export=download&id={file_id}"

    if "dropbox.com" in host:
        query = parse_qs(parsed.query)
        query["dl"] = ["1"]
        new_query = urlencode(query, doseq=True)
        return urlunparse(parsed._replace(query=new_query))

    if host == "github.com" and "/blob/" in parsed.path:
        raw_path = parsed.path.replace("/blob/", "/", 1)
        return f"https://raw.githubusercontent.com{raw_path}"

    return url.strip()


def _extract_filename(response: httpx.Response, url: str) -> str:
    cd = response.headers.get("content-disposition", "")
    filename = None

    utf8_match = re.search(r"filename\*=UTF-8''([^;\r\n]+)", cd, re.IGNORECASE)
    if utf8_match:
        filename = unquote(utf8_match.group(1)).strip().strip('"')
    else:
        plain_match = re.search(r'filename="?([^";\r\n]+)"?', cd, re.IGNORECASE)
        if plain_match:
            filename = plain_match.group(1).strip()

    if not filename:
        path_name = os.path.basename(urlparse(str(response.url)).path)
        if not path_name:
            path_name = os.path.basename(urlparse(url).path)
        filename = unquote(path_name) if path_name else "downloaded.pdf"

    filename = re.sub(r'[\\/:*?"<>|]+', "_", filename).strip()
    if not filename:
        filename = "downloaded.pdf"
    if not filename.lower().endswith(".pdf"):
        filename += ".pdf"
    return filename


def extract_gdrive_confirm_url(html_text: str) -> str | None:
    action_match = re.search(r'action=["\']([^"\']+)["\']', html_text)
    if not action_match:
        return None
    action_url = action_match.group(1).replace("&amp;", "&")
    inputs: dict[str, str] = {}
    for tag in re.findall(r"<input\b[^>]*>", html_text, re.IGNORECASE):
        if not re.search(r'type=["\']hidden["\']', tag, re.IGNORECASE):
            continue
        name_m = re.search(r'name=["\']([^"\']+)["\']', tag, re.IGNORECASE)
        val_m = re.search(r'value=["\']([^"\']*)["\']', tag, re.IGNORECASE)
        if name_m:
            inputs[name_m.group(1)] = html.unescape(val_m.group(1)) if val_m else ""
    if not inputs:
        return None
    return f"{action_url}?{urlencode(inputs)}"


async def download_pdf_from_url(
    url: str,
    user_id: int,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str]:
    target_url = normalize_pdf_url(url)
    work_dir = make_work_dir(user_id)
    dest_path = os.path.join(work_dir, f"{user_id}_url_download.pdf")

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=60.0,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            async with client.stream("GET", target_url) as response:
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()

                if "text/html" in content_type and "drive.google.com" in str(response.url):
                    html_body = (await response.aread()).decode("utf-8", errors="ignore")
                    confirm_url = extract_gdrive_confirm_url(html_body)
                    if not confirm_url:
                        raise ValueError("লিংকটি থেকে সরাসরি PDF পাওয়া যায়নি। নিশ্চিত করুন লিংকটি পাবলিক।")
                    return await _stream_pdf_to_file(client, confirm_url, dest_path, url, reporter)

                return await _write_pdf_stream(response, dest_path, url, reporter)
    except BaseException:
        remove_work_dir(work_dir)
        raise


async def _stream_pdf_to_file(
    client: httpx.AsyncClient,
    target_url: str,
    dest_path: str,
    original_url: str,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str]:
    async with client.stream("GET", target_url) as response:
        response.raise_for_status()
        return await _write_pdf_stream(response, dest_path, original_url, reporter)


async def _write_pdf_stream(
    response: httpx.Response,
    dest_path: str,
    original_url: str,
    reporter: ProgressReporter | None = None,
) -> tuple[str, str]:
    content_length = response.headers.get("content-length")
    total_size = int(content_length) if content_length and content_length.isdigit() else None
    if total_size and total_size > MAX_PDF_SIZE_BYTES:
        raise ValueError("ফাইলের সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")

    if reporter and total_size:
        reporter.set_total(total_size)

    total_bytes = 0
    first_chunk = b""

    with open(dest_path, "wb") as fp:
        async for chunk in response.aiter_bytes(chunk_size=65536):
            if not first_chunk:
                first_chunk = chunk[:1024]
                if b"%PDF" not in first_chunk:
                    raise ValueError("এই লিংকে কোনো বৈধ বা পাবলিক PDF ফাইল পাওয়া যায়নি।")
            total_bytes += len(chunk)
            if total_bytes > MAX_PDF_SIZE_BYTES:
                raise ValueError("ফাইলের সাইজ ৫০ MB-এর বেশি হওয়ায় টেলিগ্রামে পাঠানো সম্ভব নয়।")
            fp.write(chunk)
            if reporter:
                await reporter.update(total_bytes)

    if total_bytes == 0:
        raise ValueError("ডাউনলোড করা ফাইলটি খালি।")

    filename = _extract_filename(response, original_url)
    return dest_path, filename
