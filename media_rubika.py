import time
import base64
import struct
import requests
import config
from scraper import safe_http_get

LAST_ALERTS = {}

# سقف ایمن کاراکتر برای هر تک‌پیام متنی در API نسخه ۳ روبیکا (در نظر گرفتن بایت‌های UTF-8 فارسی و ایموجی)
RUBIKA_SAFE_TEXT_CHARS = 2400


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
    """تقسیم هوشمند پیام‌های بسیار بلند (مثل لیست ۴۵ خودرویی) در مرز خطوط بدون بریدن وسط یک خودرو"""
    if not text or len(text) <= max_chars:
        return [text] if text else []

    lines = text.splitlines()
    chunks = []
    current_lines = []
    current_len = 0

    i = 0
    while i < len(lines):
        # اگر خط با 🚘 شروع می‌شود، خط نام خودرو و خط قیمت زیرش را به‌عنوان یک واحد جدانشدنی نگه دار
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
        width, height = struct.unpack("!II", img_bytes[16:24])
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

    if img_bytes.startswith(b"RIFF") and img_bytes[8:12] == b"WEBP" and len(img_bytes) >= 30:
        chunk_type = img_bytes[12:16]
        if chunk_type == b"VP8X" and len(img_bytes) >= 30:
            w = 1 + int.from_bytes(img_bytes[24:27], "little")
            h = 1 + int.from_bytes(img_bytes[27:30], "little")
            return w, h, "image/webp", "webp"
        if chunk_type == b"VP8 " and len(img_bytes) >= 30:
            w = struct.unpack("<H", img_bytes[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", img_bytes[28:30])[0] & 0x3FFF
            return w, h, "image/webp", "webp"
        if chunk_type == b"VP8L" and len(img_bytes) >= 25:
            bits = struct.unpack("<I", img_bytes[21:25])[0]
            w = (bits & 0x3FFF) + 1
            h = ((bits >> 14) & 0x3FFF) + 1
            return w, h, "image/webp", "webp"

    return None, None, None, None


def download_and_validate_image(img_url, referer_url=""):
    """دانلود تصویر در حافظه رم و بررسی حجم، فرمت و نسبت ابعاد"""
    try:
        extra_headers = {"Referer": referer_url} if referer_url else None
        resp = safe_http_get(img_url, timeout=18, extra_headers=extra_headers)
        if resp.status_code != 200:
            return None

        img_bytes = resp.content
        byte_len = len(img_bytes)
        if byte_len < config.MIN_IMAGE_BYTES or byte_len > config.MAX_IMAGE_BYTES:
            return None

        width, height, mime, ext = get_image_dimensions_and_mime(img_bytes)
        if not width or not height:
            return None

        if width < config.MIN_IMAGE_WIDTH or height < config.MIN_IMAGE_HEIGHT:
            return None

        aspect_ratio = max(width / height, height / width)
        if aspect_ratio > config.MAX_IMAGE_ASPECT_RATIO:
            return None

        return {
            "url": img_url,
            "bytes": img_bytes,
            "mime": mime,
            "ext": ext,
            "width": width,
            "height": height,
        }
    except Exception:
        return None


def is_circular_or_table_image(img_info):
    """بررسی بینایی با gpt-4o-mini برای تشخیص بخشنامه/جدول قیمت از عکس تزئینی و تبلیغاتی"""
    if not config.USE_VISION_VERIFICATION or not config.GAPGPT_API_KEY:
        return True

    b64_data = base64.b64encode(img_info["bytes"]).decode("ascii")
    data_uri = f"data:{img_info['mime']};base64,{b64_data}"

    headers = {
        "Authorization": f"Bearer {config.GAPGPT_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": "gpt-4o-mini",
        "messages": [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": (
                            "این تصویر را بررسی کن. آیا این تصویر یک بخشنامه رسمی، جدول قیمت، "
                            "جدول شرایط فروش خودرو، تقویم آموزشی/انتخاب واحد دانشگاه، جدول زمان‌بندی ثبت‌نام "
                            "یا اطلاعیه حاوی اعداد و متن دقیق است؟ (وجود واترمارک یا لوگوی سایت خبری روی تصویر ایرادی ندارد). "
                            "اگر فقط عکس نمای بیرونی ماشین، چهره افراد، ساختمان یا بنر تبلیغاتی بدون جدول اطلاعاتی است "
                            "فقط کلمه NO بنویس؛ و اگر حاوی جدول یا متن بخشنامه اطلاعاتی است فقط کلمه YES بنویس."
                        ),
                    },
                    {
                        "type": "image_url",
                        "image_url": {"url": data_uri, "detail": "low"},
                    },
                ],
            }
        ],
        "temperature": 0.0,
        "max_tokens": 10,
    }

    try:
        resp = requests.post(config.GAPGPT_URL, headers=headers, json=payload, timeout=40)
        if resp.status_code == 200:
            answer = resp.json()["choices"][0]["message"]["content"].strip().upper()
            return answer.startswith("YES")
    except Exception:
        pass
    return False


def collect_verified_circular_images(image_urls, page_url, post_text):
    """انتخاب و تایید حداکثر MAX_IMAGES_PER_POST تصویر بخشنامه معتبر برای یک پست"""
    if not config.ENABLE_CIRCULAR_IMAGES or not image_urls:
        return []

    if config.IMAGE_SCOPE == "cars_only":
        if not any(tag in post_text for tag in config.CAR_IMAGE_HASHTAGS):
            return []

    verified = []
    for img_url in image_urls[:config.MAX_CANDIDATE_IMAGES]:
        img_info = download_and_validate_image(img_url, referer_url=page_url)
        if not img_info:
            continue

        if is_circular_or_table_image(img_info):
            verified.append(img_info)
            if len(verified) >= config.MAX_IMAGES_PER_POST:
                break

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
            return None

        data1 = r1.json()
        upload_url = (data1.get("data") or {}).get("upload_url") or data1.get("upload_url")
        if not upload_url:
            return None

        filename = f"circular_{index}.{img_info['ext']}"
        r2 = requests.post(
            upload_url,
            files={"file": (filename, img_info["bytes"], img_info["mime"])},
            timeout=30,
        )
        if r2.status_code != 200:
            return None

        data2 = r2.json()
        file_id = (data2.get("data") or {}).get("file_id") or data2.get("file_id")
        return file_id
    except Exception:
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
    """ارسال پیام متنی به کانال روبیکا با تقسیم خودکار هوشمند برای پست‌های طولانی (مثل لیست شبانه خودرو)"""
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
    except Exception:
        pass
    return False


def send_post_to_rubika(text, verified_images=None):
    """انتشار هوشمند پست (همراه با تصویر بخشنامه و مدیریت خودکار طول کپشن، یا متنی در صورت نبود تصویر)"""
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

    if len(text) <= min(config.RUBIKA_MAX_CAPTION_CHARS, RUBIKA_SAFE_TEXT_CHARS):
        sent_first = _send_file_id_to_rubika(file_ids[0], caption_text=text)
        if not sent_first:
            return send_text_to_rubika(text)

        for extra_fid in file_ids[1:]:
            time.sleep(1.5)
            _send_file_id_to_rubika(extra_fid, caption_text="📄 ادامه جدول / بخشنامه تکمیلی")
        return True

    lines = [ln for ln in text.splitlines() if ln.strip()]
    short_caption = "\n".join(lines[:2]) if len(lines) >= 2 else lines[0]
    _send_file_id_to_rubika(file_ids[0], caption_text=short_caption)
    for extra_fid in file_ids[1:]:
        time.sleep(1.5)
        _send_file_id_to_rubika(extra_fid, caption_text="📄 ادامه جدول / بخشنامه تکمیلی")
    time.sleep(1)
    return send_text_to_rubika(text)
