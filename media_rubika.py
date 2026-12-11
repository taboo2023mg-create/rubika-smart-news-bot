import time
import base64
import struct
from urllib.parse import urlsplit, urlunsplit, quote
import requests
import config
from scraper import safe_http_get

LAST_ALERTS = {}

# سقف ایمن کاراکتر برای پیام متنی و کپشن یکپارچه زیر عکس در API نسخه ۳ روبیکا
RUBIKA_SAFE_TEXT_CHARS = 2400
RUBIKA_SAFE_CAPTION_CHARS = 1800

# سقف نسبت ابعاد نامتقارن: مسدودسازی بنر افقی تبلیغاتی، آزادسازی بخشنامه و جدول عمودی بلند
MAX_HORIZONTAL_BANNER_RATIO = 2.8
MAX_VERTICAL_CIRCULAR_RATIO = 5.8

VISION_MODELS = ["gpt-4o-mini", "gemini-2.5-flash"]


def _sanitize_ascii_url(url):
    """تبدیل ایمن حروف فارسی/یونیکد در URL و هدر Referer به Percent-Encoding برای جلوگیری قطعی از خطای latin-1"""
    if not url:
        return ""
    try:
        parts = urlsplit(url.strip())
        safe_path = quote(parts.path, safe="/:@!$&'()*+,;=-._~%")
        safe_query = quote(parts.query, safe="=&/:@!$&'()*+,;=-._~%?")
        safe_frag = quote(parts.fragment, safe="/:@!$&'()*+,;=-._~%")
        sanitized = urlunsplit((parts.scheme, parts.netloc, safe_path, safe_query, safe_frag))
        sanitized.encode("latin-1")
        return sanitized
    except Exception:
        try:
            parts = urlsplit(url.strip())
            if parts.scheme and parts.netloc:
                fallback = f"{parts.scheme}://{parts.netloc}/"
                fallback.encode("latin-1")
                return fallback
        except Exception:
            pass
        return ""


def send_admin_alert(alert_key, message_text):
    """ارسال پیام هشدار اضطراری به چت خصوصی ادمین (با مکانیزم ضداسپم ساعتی)"""
    if not config.ENABLE_ADMIN_ALERTS or not config.ADMIN_CHAT_ID:
        return
    now = time.time()
    if now - LAST_ALERTS.get(alert_key, 0) < config.ALERT_COOLDOWN_SECONDS:
        return
    LAST_ALERTS[alert_key] = now
    payload = {
        "chat_id": config.ADMIN_CHAT_ID,
        "text": f"⚠️ هشدار سیستم ربات {config.CHANNEL_DISPLAY_ID}:\n\n{message_text}",
    }
    try:
        requests.post(f"{config.RUBIKA_BASE_URL}/sendMessage", json=payload, timeout=15)
    except Exception:
        pass


def split_long_message(text, max_chars=RUBIKA_SAFE_TEXT_CHARS):
    """تقسیم هوشمند پیام‌های بسیار بلند (مثل لیست ۴۸ خودرویی) در مرز خطوط بدون بریدن وسط یک خودرو"""
    if not text or len(text) <= max_chars:
        return [text] if text else []

    lines = text.splitlines()
    chunks = []
    current_lines = []
    current_len = 0

    i = 0
    while i < len(lines):
        if lines[i].startswith("🚘") and i + 1 < len(lines) and lines[i + 1].startswith("🔹"):
            unit_lines = [lines[i], lines[i + 1]]
            i += 2
        else:
            unit_lines = [lines[i]]
            i += 1

        unit_text = "\n".join(unit_lines)
        added_len = len(unit_text) + (1 if current_lines else 0)

        if current_lines and (current_len + added_len) > max_chars:
            chunks.append("\n".join(current_lines).strip())
            current_lines = list(unit_lines)
            current_len = len(unit_text)
        else:
            current_lines.extend(unit_lines)
            current_len += added_len

    if current_lines:
        chunks.append("\n".join(current_lines).strip())

    return [c for c in chunks if c]


def get_image_dimensions_and_mime(img_bytes):
    """استخراج ابعاد واقعی و نوع فایل تصاویر PNG، JPEG و WEBP بدون نیاز به کتابخانه جانبی"""
    if not img_bytes or len(img_bytes) < 32:
        return None, None, None, None

    if img_bytes.startswith(b"\x89PNG\r\n\x1a\n") and len(img_bytes) >= 24:
        width, height = struct.unpack("!II", img_bytes)
        return width, height, "image/png", "png"

    if img_bytes.startswith(b"\xff\xd8"):
        idx = 2
        total_len = len(img_bytes)
        sof_markers = {
            0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
            0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
        }
        while idx + 4 < total_len:
            if img_bytes[idx] != 0xFF:
                idx += 1
                continue
            while idx < total_len and img_bytes[idx] == 0xFF:
                idx += 1
            if idx >= total_len:
                break
            marker = img_bytes[idx]
            idx += 1
            if marker in (0xD8, 0xD9, 0x01) or (0xD0 <= marker <= 0xD7):
                continue
            if idx + 2 > total_len:
                break
            seg_len = struct.unpack("!H", img_bytes[idx:idx + 2])[0]
            if seg_len < 2 or idx + seg_len > total_len:
                break
            if marker in sof_markers and idx + 7 <= total_len:
                height, width = struct.unpack("!HH", img_bytes[idx + 3:idx + 7])
                return width, height, "image/jpeg", "jpg"
            idx += seg_len

    if img_bytes.startswith(b"RIFF") and img_bytes == b"WEBP" and len(img_bytes) >= 30:
        chunk_type = img_bytes
        if chunk_type == b"VP8X" and len(img_bytes) >= 30:
            w = 1 + int.from_bytes(img_bytes, "little")
            h = 1 + int.from_bytes(img_bytes, "little")
            return w, h, "image/webp", "webp"
        if chunk_type == b"VP8 " and len(img_bytes) >= 30:
            w = struct.unpack("<H", img_bytes)[0] & 0x3FFF
            h = struct.unpack("<H", img_bytes)[0] & 0x3FFF
            return w, h, "image/webp", "webp"
        if chunk_type == b"VP8L" and len(img_bytes) >= 25:
            bits = struct.unpack("<I", img_bytes)[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return w, h, "image/webp", "webp"

    return None, None, None, None


def _download_and_validate_image_with_reason(img_url, referer_url=""):
    """دانلود تصویر در رم و اعتبارسنجی فنی با هدرهای ایمن ASCII و گزارش دلیل دقیق رد شدن"""
    try:
        safe_img_url = _sanitize_ascii_url(img_url) or img_url
        safe_referer = _sanitize_ascii_url(referer_url)
        extra_headers = {"Referer": safe_referer} if safe_referer else None
        resp = safe_http_get(safe_img_url, timeout=18, extra_headers=extra_headers)
        if resp.status_code != 200:
            return None, f"خطای دانلود HTTP {resp.status_code}"

        img_bytes = resp.content
        byte_len = len(img_bytes)
        if byte_len < config.MIN_IMAGE_BYTES:
            return None, f"حجم خیلی کم ({byte_len // 1024}KB)"
        if byte_len > config.MAX_IMAGE_BYTES:
            return None, f"حجم بیش از حد مجاز ({byte_len // (1024 * 1024)}MB)"

        width, height, mime, ext = get_image_dimensions_and_mime(img_bytes)
        if not width or not height:
            return None, "فرمت تصویری نامعتبر یا غیرپشتیبانی"

        min_w = min(config.MIN_IMAGE_WIDTH, 360)
        min_h = min(config.MIN_IMAGE_HEIGHT, 200)
        if width < min_w or height < min_h:
            return None, f"ابعاد کوچک ({width}x{height})"

        horizontal_ratio = width / height
        vertical_ratio = height / width
        if horizontal_ratio > MAX_HORIZONTAL_BANNER_RATIO:
            return None, f"بنر افقی تبلیغاتی ({width}x{height})"
        if vertical_ratio > MAX_VERTICAL_CIRCULAR_RATIO:
            return None, f"نوار عمودی غیرمتعارف ({width}x{height})"

        return {
            "url": safe_img_url,
            "bytes": img_bytes,
            "mime": mime,
            "ext": ext,
            "width": width,
            "height": height,
        }, ""
    except Exception as e:
        return None, f"خطای شبکه در دانلود ({str(e)[:45]})"


def download_and_validate_image(img_url, referer_url=""):
    """رابط استاندارد دانلود و اعتبارسنجی تصویر"""
    img_info, _ = _download_and_validate_image_with_reason(img_url, referer_url=referer_url)
    return img_info


def is_circular_or_table_image(img_info):
    """بررسی بینایی دقیق با detail=auto برای تشخیص بخشنامه، جدول، تقویم و اینفوگرافیک مفید از عکس تزئینی"""
    if not config.USE_VISION_VERIFICATION or not config.GAPGPT_API_KEY:
        return True

    b64_data = base64.b64encode(img_info["bytes"]).decode("ascii")
    data_uri = f"data:{img_info['mime']};base64,{b64_data}"

    headers = {
        "Authorization": f"Bearer {config.GAPGPT_API_KEY}",
        "Content-Type": "application/json",
    }

    vision_prompt = (
        "این تصویر را با دقت بررسی کن. آیا این تصویر حاوی اطلاعات کاربردی و خواندنی برای مخاطب است؟ "
        "موارد مجاز (پاسخ YES): بخشنامه رسمی، جدول قیمت، جدول شرایط فروش خودرو، تقویم آموزشی یا زمان‌بندی انتخاب واحد دانشگاه، "
        "جدول مهلت ثبت‌نام یا واریز، اینفوگرافیک خبری/آموزشی، تصویر مراحل کار با سامانه، یا پوستر اطلاعیه رسمی که دارای متن، تاریخ، مبلغ یا شرایط مشخص است "
        "(وجود لوگو یا واترمارک خبرگزاری روی تصویر بخشنامه ایرادی ندارد). "
        "موارد غیرمجاز (پاسخ NO): عکس معمولی نمای بیرونی خودرو، چهره افراد یا مسئولین، عکس ساختمان/اسکناس/اداره بدون اطلاعات متنی مفید، "
        "لوگو، یا بنر تبلیغاتی سایت خبری. "
        "فقط و فقط یکی از دو کلمه YES یا NO را بنویس."
    )

    for model_name in VISION_MODELS:
        payload = {
            "model": model_name,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": vision_prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": data_uri, "detail": "auto"},
                        },
                    ],
                }
            ],
            "temperature": 0.0,
            "max_tokens": 10,
        }

        try:
            resp = requests.post(config.GAPGPT_URL, headers=headers, json=payload, timeout=45)
            if resp.status_code == 200:
                answer = (resp.json()["choices"][0]["message"]["content"] or "").strip().upper()
                return answer.startswith("YES")
            else:
                print(
                    f"      ⚠️ خطای Vision با مدل {model_name} (کد {resp.status_code} | فرمت {img_info['ext']}): "
                    f"{resp.text[:140]}"
                )
        except Exception as e:
            print(f"      ⚠️ خطای ارتباطی Vision با مدل {model_name}: {str(e)[:80]}")

    return False


def collect_verified_circular_images(image_urls, page_url, post_text):
    """انتخاب و تایید حداکثر MAX_IMAGES_PER_POST تصویر مفید با گزارش شفاف برای هر کاندید"""
    if not config.ENABLE_CIRCULAR_IMAGES or not image_urls:
        return []

    if config.IMAGE_SCOPE == "cars_only":
        if not any(tag in post_text for tag in config.CAR_IMAGE_HASHTAGS):
            return []

    verified = []
    candidates = image_urls[:config.MAX_CANDIDATE_IMAGES]
    for idx, img_url in enumerate(candidates, start=1):
        img_info, reject_reason = _download_and_validate_image_with_reason(img_url, referer_url=page_url)
        if not img_info:
            print(f"      • تصویر کاندید {idx}/{len(candidates)}: رد قبل از Vision ({reject_reason})")
            continue

        if is_circular_or_table_image(img_info):
            print(
                f"      • تصویر کاندید {idx}/{len(candidates)}: ✅ تایید توسط Vision "
                f"({img_info['width']}x{img_info['height']} | {img_info['ext']})"
            )
            verified.append(img_info)
            if len(verified) >= config.MAX_IMAGES_PER_POST:
                break
        else:
            print(
                f"      • تصویر کاندید {idx}/{len(candidates)}: رد توسط Vision (تزئینی/غیربخشنامه‌ای | "
                f"{img_info['width']}x{img_info['height']} | {img_info['ext']})"
            )

    return verified


def upload_image_to_rubika(img_info, index=1):
    """اجرای مراحل ۱ و ۲ آپلود فایل تصویری در API نسخه ۳ روبیکا و دریافت file_id"""
    try:
        r1 = requests.post(
            f"{config.RUBIKA_BASE_URL}/requestSendFile",
            json={"type": "Image"},
            timeout=20,
        )
        if r1.status_code != 200:
            print(f"   ⚠️ خطا در requestSendFile روبیکا: کد {r1.status_code} | {r1.text[:140]}")
            return None

        data1 = r1.json()
        upload_url = (data1.get("data") or {}).get("upload_url") or data1.get("upload_url")
        if not upload_url:
            print(f"   ⚠️ پاسخ requestSendFile فاقد upload_url بود: {str(data1)[:140]}")
            return None

        filename = f"circular_{index}.{img_info['ext']}"
        r2 = requests.post(
            upload_url,
            files={"file": (filename, img_info["bytes"], img_info["mime"])},
            timeout=35,
        )
        if r2.status_code != 200:
            print(f"   ⚠️ خطا در آپلود فایل تصویر ({filename}) روی سرور روبیکا: کد {r2.status_code} | {r2.text[:140]}")
            return None

        data2 = r2.json()
        file_id = (data2.get("data") or {}).get("file_id") or data2.get("file_id")
        if not file_id:
            print(f"   ⚠️ پاسخ آپلود تصویر فاقد file_id بود: {str(data2)[:140]}")
        return file_id
    except Exception as e:
        print(f"   ⚠️ خطای شبکه‌ای در آپلود تصویر به روبیکا: {e}")
        return None


def _send_single_text_chunk(text_chunk):
    """ارسال یک قطعه متنی به کانال روبیکا"""
    payload = {
        "chat_id": config.RUBIKA_CHANNEL_ID,
        "text": text_chunk,
    }
    try:
        response = requests.post(f"{config.RUBIKA_BASE_URL}/sendMessage", json=payload, timeout=25)
        if response.status_code == 200:
            res_json = response.json()
            if res_json.get("status") == "OK":
                return True
        err_msg = f"کد {response.status_code} - {response.text[:200]}"
        print(f"   ❌ خطا در ارسال متن به روبیکا: {err_msg}")
        send_admin_alert("rubika_send_error", f"خطا در انتشار پست در کانال:\n{err_msg}")
        return False
    except Exception as e:
        print(f"   ❌ خطای شبکه‌ای هنگام ارسال به روبیکا: {e}")
        return False


def send_text_to_rubika(text):
    """ارسال پیام متنی به کانال روبیکا با تقسیم خودکار هوشمند برای پست‌های طولانی"""
    chunks = split_long_message(text, max_chars=RUBIKA_SAFE_TEXT_CHARS)
    if not chunks:
        return False

    for idx, chunk in enumerate(chunks, start=1):
        if not _send_single_text_chunk(chunk):
            return False
        if idx < len(chunks):
            time.sleep(1.5)
    return True


def _send_file_id_to_rubika(file_id, caption_text=""):
    """ارسال نهایی تصویر آپلودشده با file_id در کانال روبیکا"""
    payload = {
        "chat_id": config.RUBIKA_CHANNEL_ID,
        "file_id": file_id,
    }
    if caption_text:
        payload["text"] = caption_text

    try:
        resp = requests.post(f"{config.RUBIKA_BASE_URL}/sendFile", json=payload, timeout=25)
        if resp.status_code == 200 and resp.json().get("status") == "OK":
            return True
        print(f"   ⚠️ خطا در sendFile روبیکا (طول کپشن: {len(caption_text)}): کد {resp.status_code} | {resp.text[:140]}")
    except Exception as e:
        print(f"   ⚠️ خطای شبکه‌ای در sendFile روبیکا: {e}")
    return False


def send_post_to_rubika(text, verified_images=None):
    """انتشار هوشمند پست همراه با تصویر تاییدشده (بدون از دست دادن تصویر در کپشن‌های بلند)"""
    if not verified_images:
        return send_text_to_rubika(text)

    file_ids = []
    for idx, img_info in enumerate(verified_images, start=1):
        fid = upload_image_to_rubika(img_info, index=idx)
        if fid:
            file_ids.append(fid)

    if not file_ids:
        print("   ⚠️ آپلود تصویر انجام نشد؛ در حال ارسال پست به صورت متنی...")
        return send_text_to_rubika(text)

    lines = [ln for ln in text.splitlines() if ln.strip()]
    short_caption = "\n".join(lines[:2]) if len(lines) >= 2 else (lines[0] if lines else "")

    max_unified_caption = min(config.RUBIKA_MAX_CAPTION_CHARS, RUBIKA_SAFE_CAPTION_CHARS)
    if len(text) <= max_unified_caption:
        if _send_file_id_to_rubika(file_ids[0], caption_text=text):
            for extra_fid in file_ids[1:]:
                time.sleep(1.5)
                _send_file_id_to_rubika(extra_fid, caption_text="📄 ادامه جدول / بخشنامه تکمیلی")
            return True
        print("   ℹ️ ارسال یکپارچه تصویر با کپشن کامل پذیرفته نشد؛ ارسال تصویر با کپشن کوتاه + متن کامل زیر آن...")

    sent_img = _send_file_id_to_rubika(file_ids[0], caption_text=short_caption)
    if sent_img:
        for extra_fid in file_ids[1:]:
            time.sleep(1.5)
            _send_file_id_to_rubika(extra_fid, caption_text="📄 ادامه جدول / بخشنامه تکمیلی")
        time.sleep(1.2)
    return send_text_to_rubika(text)
