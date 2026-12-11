import os
import re
import time
import calendar
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode
import requests
import feedparser
from bs4 import BeautifulSoup
import urllib3
import config

try:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
except Exception:
    pass

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))

MAX_NEWS_AGE_DAYS = int(
    os.getenv("MAX_NEWS_AGE_DAYS", str(getattr(config, "MAX_NEWS_AGE_DAYS", 0)))
)
# ارفاق ۶ ساعته پس از نیمه‌شب برای اطلاعیه‌هایی که آخر شب (۲۱ تا ۲۳:۵۹) منتشر شده‌اند
MIDNIGHT_GRACE_MINUTES = 360

JALALI_MONTH_NAMES = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]

JALALI_WEEKDAY_NAMES = [
    "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه",
]

PERSIAN_MONTH_MAP = {
    "فروردین": 1,
    "اردیبهشت": 2,
    "اردی بهشت": 2,
    "خرداد": 3,
    "تیر": 4,
    "مرداد": 5,
    "شهریور": 6,
    "مهر": 7,
    "ابان": 8,
    "آبان": 8,
    "اذر": 9,
    "آذر": 9,
    "دی": 10,
    "بهمن": 11,
    "اسفند": 12,
}

# لینک‌های غیرخبری، صفحات ثابت راهنما و منوهای پنل کاربری در سایت‌های تخصصی کافی‌نت
CAFENET_EXCLUDED_URL_PARTS = (
    "/category/", "/tag/", "/tags/", "/author/", "/page/", "?page=", "&page=",
    "/login", "/logout", "/signout", "/register", "/signup", "/signin",
    "/account", "/profile", "/cart", "/checkout", "/shop", "/product",
    "/contact", "/about", "/terms", "/privacy", "/faq", "/pricing", "/plan",
    "/panel", "/dashboard", "/ticket", "/support", "/wallet", "/payment",
    "/subscription", "/package", "/tariff", "/home/index",
    "/tools", "/tool/", "/forms", "/form/", "/wp-content/", "/wp-json/", "/feed",
    "/search", "?s=",
    "/amoozesh", "/tutorial", "/guide", "/services", "/service/",
    "/samane", "/systems", "/eblagh-adliran", "/sana/", "/links",
)

# لینک‌های منویی و غیرآگهی در صفحات کاریابی (مثل ایران استخدام)
JOB_BOARD_EXCLUDED_EXACT_PATHS = {
    "/estekhdam",
    "/jobs",
    "/search",
    "/register",
    "/login",
    "/employers",
}

JOB_BOARD_STATIC_TITLES = {
    "جستجوی ازمون های استخدامی",
    "جستجوی اگهی های استخدامی",
    "درج اگهی استخدام",
    "مشاهده همه اگهی ها",
    "همه اگهی های استخدام",
    "صفحه اصلی",
}

# دامنه‌های غیرخبری که نباید هنگام استخراج آدرس اصلی خبر از net120.ir دنبال شوند
NET120_IGNORED_EXTERNAL_DOMAINS = (
    "net120.ir",
    "enamad.ir",
    "trustseal.enamad.ir",
    "samandehi.ir",
    "ble.ir",
    "bale.ai",
    "eitaa.com",
    "rubika.ir",
    "t.me",
    "telegram.me",
    "instagram.com",
    "aparat.com",
    "google.com",
    "googletagmanager.com",
    "yektanet.com",
    "sabavision.com",
)

CAFENET_GENERIC_CTA_TEXTS = {
    "مشاهده خبر", "مشاهده", "ادامه مطلب", "ادامه خبر", "بیشتر بخوانید",
    "مطالعه بیشتر", "خواندن خبر", "جزئیات خبر", "مشاهده جزئیات",
    "مشاهده همه", "اخبار کافی نت", "اخبار کافی نت ها", "اخبار", "read more",
}

CAFENET_STATIC_TITLE_PHRASES = (
    "آموزش کافی نت",
    "سایت ها و سامانه ها",
    "معرفی سامانه",
    "فهرست سامانه",
    "لیست سامانه",
    "لینک سامانه",
)

HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update(config.HEADERS)

# وضعیت احراز هویت خودکار برای سایت اشتراکی کافی‌نت یار نت ۱۲۰ (net120.ir)
_NET120_LOGGED_IN = False
_NET120_LAST_FAIL_TS = 0.0
_NET120_FAIL_COOLDOWN_SECONDS = 600


def _raw_http_get(url, timeout=15, extra_headers=None):
    """درخواست خام GET با مدیریت خودکار خطای گواهی SSL در برخی سایت‌ها"""
    try:
        return HTTP_SESSION.get(url, timeout=timeout, headers=extra_headers)
    except requests.exceptions.SSLError:
        return HTTP_SESSION.get(url, timeout=timeout, headers=extra_headers, verify=False)


def _raw_http_post(url, data=None, timeout=15, extra_headers=None, allow_redirects=True):
    """درخواست خام POST با مدیریت خودکار خطای گواهی SSL و کنترل ریدایرکت"""
    try:
        return HTTP_SESSION.post(
            url,
            data=data,
            timeout=timeout,
            headers=extra_headers,
            allow_redirects=allow_redirects,
        )
    except requests.exceptions.SSLError:
        return HTTP_SESSION.post(
            url,
            data=data,
            timeout=timeout,
            headers=extra_headers,
            allow_redirects=allow_redirects,
            verify=False,
        )


def _is_net120_url(url):
    try:
        host = urlparse(url).netloc.lower()
        return host == "net120.ir" or host.endswith(".net120.ir")
    except Exception:
        return False


def _is_net120_login_url(url):
    try:
        path = urlparse(url).path.lower()
        return "/login" in path
    except Exception:
        return False


def _is_ignored_net120_external_url(url):
    try:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return True
        host = parsed.netloc.lower()
        if not host:
            return True
        for dom in NET120_IGNORED_EXTERNAL_DOMAINS:
            if host == dom or host.endswith(f".{dom}"):
                return True
        return False
    except Exception:
        return True


def _extract_net120_external_article_url(soup, page_url):
    """استخراج لینک واقعی خبر اصلی از داخل تگ iframe یا دکمه «ورود به سایت ...» در صفحه NewsShow نت ۱۲۰"""
    for iframe in soup.find_all("iframe"):
        src = (iframe.get("src") or iframe.get("data-src") or "").strip()
        if not src:
            continue
        full_src = urljoin(page_url, src).split("#")[0]
        if not _is_ignored_net120_external_url(full_src):
            return full_src

    fallback_ext = ""
    for a_tag in soup.find_all("a", href=True):
        href = (a_tag.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_href = urljoin(page_url, href).split("#")[0]
        if _is_ignored_net120_external_url(full_href):
            continue
        link_txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True))
        if any(k in link_txt for k in ("ورود به سایت", "مشاهده خبر", "مشاهده در", "ادامه خبر", "سایت منبع")):
            return full_href
        if not fallback_ext and len(urlparse(full_href).path.strip("/")) >= 2:
            fallback_ext = full_href

    return fallback_ext


def ensure_net120_login(force=False, verbose=True):
    """ورود خودکار دائمی به اشتراک net120.ir بدون دنبال کردن ریدایرکت /default.aspx و با تشخیص کوکی .ASPXAUTH"""
    global _NET120_LOGGED_IN, _NET120_LAST_FAIL_TS

    mobile = os.getenv("NET120_MOBILE", "").strip()
    password = os.getenv("NET120_PASSWORD", "").strip()
    if not mobile or not password:
        return False

    if not force and _NET120_LOGGED_IN and (".ASPXAUTH" in HTTP_SESSION.cookies):
        return True

    now_ts = time.time()
    if not force and _NET120_LAST_FAIL_TS and (now_ts - _NET120_LAST_FAIL_TS) < _NET120_FAIL_COOLDOWN_SECONDS:
        return False

    try:
        login_page_url = "https://net120.ir/Login"
        r_get = _raw_http_get(login_page_url, timeout=15)

        payload = {}
        try:
            soup = BeautifulSoup(r_get.content, "html.parser")
            form = (
                soup.find("form", id="frmSendCode")
                or soup.find("form", id="frmlogin")
                or soup.find("form")
            )
            if form:
                for hidden_inp in form.find_all("input", attrs={"type": "hidden"}):
                    h_name = (hidden_inp.get("name") or "").strip()
                    if h_name:
                        payload[h_name] = hidden_inp.get("value", "")
        except Exception:
            pass

        payload["mobile"] = mobile
        payload["password"] = password

        ajax_headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Referer": login_page_url,
            "Origin": "https://net120.ir",
            "Accept": "application/json, text/javascript, */*; q=0.01",
        }
        r_post = _raw_http_post(
            "https://net120.ir/Home/IsValidateUser",
            data=payload,
            timeout=15,
            extra_headers=ajax_headers,
            allow_redirects=False,
        )

        body_text = r_post.text or ""
        has_auth_cookie = (".ASPXAUTH" in HTTP_SESSION.cookies) or (".ASPXAUTH" in r_post.cookies)
        has_success_json = bool(re.search(r'"success"\s*:\s*true', body_text, re.IGNORECASE))

        if has_auth_cookie or has_success_json:
            _NET120_LOGGED_IN = True
            _NET120_LAST_FAIL_TS = 0.0
            if verbose:
                print("   🔐 ورود خودکار به اشتراک نت ۱۲۰ (net120.ir) با موفقیت انجام شد.")
            return True

        err_msg = f"HTTP {r_post.status_code}"
        m_msg = re.search(r'"message"\s*:\s*"([^"]+)"', body_text, re.IGNORECASE)
        if m_msg:
            err_msg = m_msg.group(1)

        _NET120_LOGGED_IN = False
        _NET120_LAST_FAIL_TS = time.time()
        if verbose:
            print(f"   ⚠️ ورود خودکار به نت ۱۲۰ ناموفق بود ({err_msg})؛ تلاش مجدد پس از ۱۰ دقیقه.")
        return False
    except Exception as e:
        _NET120_LOGGED_IN = False
        _NET120_LAST_FAIL_TS = time.time()
        if verbose:
            print(f"   ⚠️ خطای ارتباطی در ورود خودکار به نت ۱۲۰: {str(e)[:60]}")
        return False


def gregorian_to_jalali(gy, gm, gd):
    """تبدیل دقیق تاریخ میلادی به شمسی با پایتون خالص"""
    g_d_m = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334]
    gy2 = (gy + 1) if (gm > 2) else gy
    days = (
        355666
        + (365 * gy)
        + ((gy2 + 3) // 4)
        - ((gy2 + 99) // 100)
        + ((gy2 + 399) // 400)
        + gd
        + g_d_m[gm - 1]
    )
    jy = -1595 + (33 * (days // 12053))
    days %= 12053
    jy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        jy += (days - 1) // 365
        days = (days - 1) % 365
    if days < 186:
        jm = 1 + (days // 31)
        jd = 1 + (days % 31)
    else:
        jm = 7 + ((days - 186) // 30)
        jd = 1 + ((days - 186) % 30)
    return jy, jm, jd


def jalali_to_gregorian(jy, jm, jd):
    """تبدیل دقیق تاریخ شمسی به میلادی با پایتون خالص"""
    jy += 1595
    days = (
        -355668
        + (365 * jy)
        + ((jy // 33) * 8)
        + (((jy % 33) + 3) // 4)
        + jd
        + (((jm - 1) * 31) if (jm < 7) else (((jm - 7) * 30) + 186))
    )
    gy = 400 * (days // 146097)
    days %= 146097
    if days > 36524:
        days -= 1
        gy += 100 * (days // 36524)
        days %= 36524
        if days >= 365:
            days += 1
    gy += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        gy += (days - 1) // 365
        days = (days - 1) % 365
    gd = days + 1
    sal_a = [
        0, 31,
        29 if ((gy % 4 == 0 and gy % 100 != 0) or (gy % 400 == 0)) else 28,
        31, 30, 31, 30, 31, 31, 30, 31, 30, 31,
    ]
    gm = 0
    while gm < 13 and gd > sal_a[gm]:
        gd -= sal_a[gm]
        gm += 1
    return gy, gm, gd


def get_today_jalali_info():
    """دریافت اطلاعات دقیق تاریخ شمسی و میلادی امروز به وقت رسمی ایران"""
    now_iran = datetime.now(IRAN_TZ)
    jy, jm, jd = gregorian_to_jalali(now_iran.year, now_iran.month, now_iran.day)
    weekday_fa = JALALI_WEEKDAY_NAMES[now_iran.weekday()]
    month_fa = JALALI_MONTH_NAMES[jm - 1]
    return {
        "now_iran": now_iran,
        "today_date": now_iran.date(),
        "jy": jy,
        "jm": jm,
        "jd": jd,
        "month_fa": month_fa,
        "weekday_fa": weekday_fa,
        "jalali_str": f"{weekday_fa} {jd} {month_fa} {jy}",
        "jalali_numeric": f"{jy}/{jm:02d}/{jd:02d}",
        "gregorian_str": now_iran.strftime("%Y-%m-%d"),
    }


def format_jalali_date(dt_obj):
    """تبدیل یک شیء datetime به رشته خوانای شمسی به وقت ایران"""
    if not dt_obj:
        return "نامشخص"
    iran_dt = dt_obj.astimezone(IRAN_TZ) if dt_obj.tzinfo else dt_obj.replace(tzinfo=IRAN_TZ)
    jy, jm, jd = gregorian_to_jalali(iran_dt.year, iran_dt.month, iran_dt.day)
    return f"{jd} {JALALI_MONTH_NAMES[jm - 1]} {jy}"


def is_news_outdated(pub_dt, has_time=True, max_age_days=None):
    """بررسی دقیق منقضی/قدیمی بودن تاریخ انتشار خبر نسبت به تاریخ امروز ایران"""
    if not pub_dt:
        return False, ""

    if max_age_days is None:
        max_age_days = MAX_NEWS_AGE_DAYS

    now_iran = datetime.now(IRAN_TZ)
    today_iran = now_iran.date()
    pub_iran = pub_dt.astimezone(IRAN_TZ) if pub_dt.tzinfo else pub_dt.replace(tzinfo=IRAN_TZ)
    pub_date = pub_iran.date()
    pub_jalali_str = format_jalali_date(pub_iran)

    day_diff = (today_iran - pub_date).days
    if day_diff <= 0:
        return False, pub_jalali_str

    if max_age_days == 0:
        if has_time and day_diff == 1:
            age_seconds = (now_iran - pub_iran).total_seconds()
            if 0 <= age_seconds <= (MIDNIGHT_GRACE_MINUTES * 60):
                return False, pub_jalali_str
        return True, f"تاریخ انتشار قبل از امروز ({pub_jalali_str})"

    if day_diff > max_age_days:
        return True, f"تاریخ انتشار قدیمی ({pub_jalali_str} - {day_diff} روز پیش)"

    return False, pub_jalali_str


def _to_latin_digits(text):
    if not text:
        return ""
    trans = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    return text.translate(trans)


def _parse_relative_persian_time(text):
    """تبدیل زمان‌های نسبی فارسی (مانند «18 دقیقه پیش»، «2 ساعت پیش»، «۳ روز پیش»، «دیروز») به datetime ایران"""
    if not text:
        return None, False

    cleaned = _to_latin_digits(text).replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    now_iran = datetime.now(IRAN_TZ)

    if any(
        k in cleaned
        for k in ("لحظاتی پیش", "لحظاتی قبل", "چند لحظه پیش", "چند ثانیه پیش", "کمتر از یک دقیقه", "هم اکنون")
    ):
        return now_iran, True

    cleaned_num = re.sub(r"\bیک\s+(ثانیه|دقیقه|ساعت|روز|هفته|ماه)\b", r"1 \1", cleaned)
    m = re.search(r"(\d+)\s*(ثانیه|دقیقه|ساعت|روز|هفته|ماه)\s*(?:پیش|قبل)", cleaned_num)
    if m:
        val = int(m.group(1))
        unit = m.group(2)
        if unit == "ثانیه":
            return now_iran - timedelta(seconds=val), True
        if unit == "دقیقه":
            return now_iran - timedelta(minutes=val), True
        if unit == "ساعت":
            return now_iran - timedelta(hours=val), True
        if unit == "روز":
            return now_iran - timedelta(days=val), False
        if unit == "هفته":
            return now_iran - timedelta(days=val * 7), False
        if unit == "ماه":
            return now_iran - timedelta(days=val * 30), False

    if "دیروز" in cleaned:
        return now_iran - timedelta(days=1), False
    if "پریروز" in cleaned:
        return now_iran - timedelta(days=2), False
    if "امروز" in cleaned:
        return now_iran, False

    return None, False


def _clean_job_board_title_and_date(raw_title):
    """استخراج تاریخ نسبی و تمیزسازی برچسب‌های اضافی انتهای کارت آگهی در سایت‌های کاریابی (با حفظ نام شهرها)"""
    if not raw_title:
        return "", None, False

    pub_dt, has_time = _parse_relative_persian_time(raw_title)
    cleaned = re.sub(r"\s+", " ", raw_title).strip()

    cleaned = re.sub(
        r"\s*(?:[۰-۹0-9]+|یک)\s*(?:ثانیه|دقیقه|ساعت|روز|هفته|ماه)\s*(?:پیش|قبل)\s*$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"\s*(?:لحظاتی\s+پیش|امروز|دیروز|پریروز)\s*$", "", cleaned)
    cleaned = re.sub(r"\s*\(\s*حقوق\s+توافقی\s*\)\s*$", "", cleaned)
    cleaned = re.sub(
        r"\s*(?:تمام\s*وقت|پاره\s*وقت|ساعات\s+کاری\s+مختلف|دورکاری|شناور|پروژه‌ای|پروژه\s+ای)\s*$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"\s*\(\s*حقوق\s+توافقی\s*\)\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    return cleaned, pub_dt, has_time


def _parse_iso_or_rfc_datetime(raw_str):
    if not raw_str:
        return None, False
    cleaned = _to_latin_digits(raw_str.strip())

    m = re.search(
        r"(20\d{2})[-/](\d{1,2})[-/](\d{1,2})(?:[T\s](\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?(Z|[+-]\d{2}:?\d{2})?)?",
        cleaned,
    )
    if m:
        try:
            gy, gm, gd = int(m.group(1)), int(m.group(2)), int(m.group(3))
            if 1 <= gm <= 12 and 1 <= gd <= 31:
                if m.group(4) is not None:
                    hh, mm = int(m.group(4)), int(m.group(5))
                    ss = int(m.group(6) or 0)
                    tz_part = m.group(7)
                    tz_obj = IRAN_TZ
                    if tz_part == "Z":
                        tz_obj = timezone.utc
                    elif tz_part:
                        tz_clean = tz_part.replace(":", "")
                        sign = 1 if tz_clean[0] == "+" else -1
                        tzh = int(tz_clean[1:3])
                        tzm = int(tz_clean[3:5])
                        tz_obj = timezone(timedelta(minutes=sign * (tzh * 60 + tzm)))
                    dt_val = datetime(gy, gm, gd, hh, mm, ss, tzinfo=tz_obj).astimezone(IRAN_TZ)
                    return dt_val, True
                else:
                    return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass

    try:
        dt_rfc = parsedate_to_datetime(cleaned)
        if dt_rfc:
            if dt_rfc.tzinfo is None:
                dt_rfc = dt_rfc.replace(tzinfo=IRAN_TZ)
            return dt_rfc.astimezone(IRAN_TZ), True
    except Exception:
        pass

    return None, False


def _parse_persian_date_from_text(text):
    if not text:
        return None, False
    cleaned = _to_latin_digits(text).replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")

    m_num = re.search(r"(13\d{2}|14\d{2})[/\-](\d{1,2})[/\-](\d{1,2})", cleaned)
    if m_num:
        try:
            jy, jm, jd = int(m_num.group(1)), int(m_num.group(2)), int(m_num.group(3))
            if 1 <= jm <= 12 and 1 <= jd <= 31:
                gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
                return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass

    m_txt = re.search(
        r"(\d{1,2})\s+(فروردین|اردیبهشت|اردی بهشت|خرداد|تیر|مرداد|شهریور|مهر|آبان|ابان|آذر|اذر|دی|بهمن|اسفند)\s+(13\d{2}|14\d{2})",
        cleaned,
    )
    if m_txt:
        try:
            jd = int(m_txt.group(1))
            jm = PERSIAN_MONTH_MAP.get(m_txt.group(2))
            jy = int(m_txt.group(3))
            if jm and 1 <= jd <= 31:
                gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
                return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass

    return None, False


def _parse_and_clean_net120_title(raw_title):
    """حذف ایموجی پین و پسوند «(منبع - X دقیقه پیش)» از تیترهای net120.ir همراه با استخراج تاریخ دقیق"""
    if not raw_title:
        return "", None, False

    cleaned = re.sub(r"^[\s📌📍🔹🔸•\-\*]+", "", raw_title).strip()
    pub_dt = None
    has_time = False

    m = re.search(r"\s*\(([^()]{2,80})\)\s*$", cleaned)
    if m:
        inner = m.group(1).strip()
        dt_rel, has_t_rel = _parse_relative_persian_time(inner)
        if dt_rel:
            pub_dt, has_time = dt_rel, has_t_rel
            cleaned = cleaned[:m.start()].strip()
        else:
            dt_abs, has_t_abs = _parse_persian_date_from_text(inner)
            if dt_abs:
                pub_dt, has_time = dt_abs, has_t_abs
                cleaned = cleaned[:m.start()].strip()

    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned, pub_dt, has_time


def _extract_parenthetical_persian_date(text):
    """استخراج تاریخ انتشار درج‌شده در پرانتز انتهای تیتر مانند «(۱۹ آذر ۱۴۰۵)»"""
    if not text:
        return None, False
    cleaned = _to_latin_digits(text).replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    m = re.search(
        r"\(\s*(\d{1,2})\s+(فروردین|اردیبهشت|اردی بهشت|خرداد|تیر|مرداد|شهریور|مهر|آبان|ابان|آذر|اذر|دی|بهمن|اسفند)\s+(13\d{2}|14\d{2})\s*\)",
        cleaned,
    )
    if m:
        try:
            jd = int(m.group(1))
            jm = PERSIAN_MONTH_MAP.get(m.group(2))
            jy = int(m.group(3))
            if jm and 1 <= jd <= 31:
                gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
                return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass
    return None, False


def _extract_date_from_url(url):
    if not url:
        return None, False
    path = urlparse(url).path

    m_g = re.search(r"/(20\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)", path)
    if m_g:
        try:
            gy, gm, gd = int(m_g.group(1)), int(m_g.group(2)), int(m_g.group(3))
            if 1 <= gm <= 12 and 1 <= gd <= 31:
                return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass

    m_j = re.search(r"/(13\d{2}|14\d{2})/(\d{1,2})/(\d{1,2})(?:/|$)", path)
    if m_j:
        try:
            jy, jm, jd = int(m_j.group(1)), int(m_j.group(2)), int(m_j.group(3))
            if 1 <= jm <= 12 and 1 <= jd <= 31:
                gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
                return datetime(gy, gm, gd, 12, 0, 0, tzinfo=IRAN_TZ), False
        except Exception:
            pass

    return None, False


def _extract_rss_entry_datetime(item):
    for attr in ("published_parsed", "updated_parsed", "created_parsed"):
        parsed_struct = getattr(item, attr, None)
        if parsed_struct:
            try:
                ts = calendar.timegm(parsed_struct)
                return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(IRAN_TZ), True
            except Exception:
                continue

    for attr in ("published", "updated", "pubDate", "dc_date"):
        raw_val = getattr(item, attr, None)
        if raw_val:
            dt_val, has_t = _parse_iso_or_rfc_datetime(str(raw_val))
            if dt_val:
                return dt_val, has_t
            dt_val, has_t = _parse_persian_date_from_text(str(raw_val))
            if dt_val:
                return dt_val, has_t

    return None, False


def _extract_publish_date_from_soup(soup, url=""):
    meta_selectors = [
        ("meta", {"property": "article:published_time"}),
        ("meta", {"property": "og:published_time"}),
        ("meta", {"name": "pubdate"}),
        ("meta", {"name": "publishdate"}),
        ("meta", {"name": "publish-date"}),
        ("meta", {"name": "dc.date"}),
        ("meta", {"name": "dc.date.issued"}),
        ("meta", {"name": "parsely-pub-date"}),
        ("meta", {"itemprop": "datePublished"}),
        ("meta", {"itemprop": "dateCreated"}),
    ]
    for tag_name, attrs in meta_selectors:
        tag = soup.find(tag_name, attrs=attrs)
        if tag and tag.get("content"):
            dt_val, has_t = _parse_iso_or_rfc_datetime(tag.get("content"))
            if dt_val:
                return dt_val, has_t
            dt_val, has_t = _parse_persian_date_from_text(tag.get("content"))
            if dt_val:
                return dt_val, has_t

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        raw_json = script.string or script.get_text() or ""
        m_dp = re.search(r'"datePublished"\s*:\s*"([^"]+)"', raw_json)
        if m_dp:
            dt_val, has_t = _parse_iso_or_rfc_datetime(m_dp.group(1))
            if dt_val:
                return dt_val, has_t
            dt_val, has_t = _parse_persian_date_from_text(m_dp.group(1))
            if dt_val:
                return dt_val, has_t

    article_scope = (
        soup.select_one("article, main, .single, .post, .news-detail, .entry-header, .news-header")
        or soup
    )
    for time_tag in article_scope.find_all("time"):
        if time_tag.find_parent(["nav", "footer"]):
            continue
        dt_attr = time_tag.get("datetime") or time_tag.get("content") or ""
        if dt_attr:
            dt_val, has_t = _parse_iso_or_rfc_datetime(dt_attr)
            if dt_val:
                return dt_val, has_t
        txt = time_tag.get_text(" ", strip=True)
        dt_val, has_t = _parse_persian_date_from_text(txt)
        if dt_val:
            return dt_val, has_t
        dt_val, has_t = _parse_iso_or_rfc_datetime(txt)
        if dt_val:
            return dt_val, has_t

    dt_url, has_t_url = _extract_date_from_url(url)
    if dt_url:
        return dt_url, has_t_url

    date_candidates = article_scope.select(
        ".post-date, .entry-date, .news-date, .published, .publish-date, .item-date, .date-time, .tarikh, .date"
    )
    for el in date_candidates:
        if el.find_parent(["nav", "footer", "aside"]):
            continue
        txt = el.get_text(" ", strip=True)
        dt_val, has_t = _parse_persian_date_from_text(txt)
        if dt_val:
            return dt_val, has_t
        dt_val, has_t = _parse_iso_or_rfc_datetime(txt)
        if dt_val:
            return dt_val, has_t

    header_text = article_scope.get_text(" ", strip=True)[:700]
    dt_val, has_t = _parse_persian_date_from_text(header_text)
    if dt_val:
        return dt_val, has_t

    return None, False


def safe_http_get(url, timeout=15, extra_headers=None):
    """دریافت ایمن صفحه یا تصویر با مدیریت خودکار SSL و احراز هویت خودکار برای net120.ir"""
    global _NET120_LOGGED_IN

    if _is_net120_url(url) and not _is_net120_login_url(url):
        merged_headers = dict(extra_headers) if extra_headers else {}
        manual_cookie = os.getenv("NET120_COOKIE", "").strip()
        has_creds = bool(
            os.getenv("NET120_MOBILE", "").strip() and os.getenv("NET120_PASSWORD", "").strip()
        )

        if has_creds:
            ensure_net120_login(force=False)
        elif manual_cookie and "Cookie" not in merged_headers:
            merged_headers["Cookie"] = manual_cookie

        resp = _raw_http_get(url, timeout=timeout, extra_headers=merged_headers or None)

        if has_creds and _is_net120_login_url(resp.url):
            _NET120_LOGGED_IN = False
            if ensure_net120_login(force=True):
                resp = _raw_http_get(url, timeout=timeout, extra_headers=merged_headers or None)
        return resp

    return _raw_http_get(url, timeout=timeout, extra_headers=extra_headers)


def canonicalize_url(url):
    """استانداردسازی لینک (حذف پارامترهای ردیابی و اسلش اضافه)"""
    if not url:
        return ""
    try:
        parsed = urlparse(url.strip())
        query_items = [
            (k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
            if not k.lower().startswith(("utm_", "fbclid", "gclid"))
        ]
        clean_path = parsed.path.rstrip("/")
        return urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            clean_path,
            "",
            urlencode(query_items),
            "",
        ))
    except Exception:
        return url.strip().split("#")[0].rstrip("/")


def normalize_persian(text):
    """یکسان‌سازی حروف عربی/فارسی، نیم‌فاصله و اعداد برای مقایسه دقیق متون"""
    if not text:
        return ""
    replacements = {
        "ي": "ی",
        "ك": "ک",
        "ة": "ه",
        "أ": "ا",
        "إ": "ا",
        "آ": "ا",
        "\u200c": " ",
        "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4",
        "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
        "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4",
        "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    }
    for src, dst in replacements.items():
        text = text.replace(src, dst)
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return text


def clean_html_text(raw_html):
    """حذف کدهای اضافه HTML و مرتب‌سازی فاصله‌ها"""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def _extract_card_title_for_link(a_tag):
    """استخراج تیتر تمیز از تگ لینک یا کارت والد (سازگار با دکمه‌های «مشاهده خبر» و کارت‌های Bootstrap 5)"""
    child_heading = a_tag.find(["h1", "h2", "h3", "h4", "h5", "h6"])
    if child_heading:
        h_txt = re.sub(r"\s+", " ", child_heading.get_text(" ", strip=True)).strip()
        if 10 <= len(h_txt) <= 220:
            return h_txt

    txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()
    norm_txt = normalize_persian(txt)

    if not norm_txt or norm_txt in CAFENET_GENERIC_CTA_TEXTS or norm_txt.startswith(("مشاهده ", "ادامه ", "بیشتر ")):
        card_parent = a_tag.find_parent(["article", "li"])
        if card_parent is None:
            card_parent = a_tag.find_parent("div", class_=re.compile(r"\bcard\b", re.IGNORECASE))
        if card_parent is None:
            parent_div = a_tag.find_parent("div")
            if parent_div is not None and len(parent_div.find_all("a", href=True)) <= 4:
                card_parent = parent_div
        if card_parent is not None:
            for h_tag in card_parent.find_all(["h2", "h3", "h4", "h5", "h6", "h1"]):
                cand = re.sub(r"\s+", " ", h_tag.get_text(" ", strip=True)).strip()
                norm_cand = normalize_persian(cand)
                if 12 <= len(cand) <= 220 and norm_cand not in CAFENET_GENERIC_CTA_TEXTS:
                    return cand

    return txt


def _extract_card_date_for_link(a_tag, title_text=""):
    """استخراج مطمئن تاریخ انتشار از پرانتز انتهای تیتر یا تگ‌های رسمی تاریخ روی کارت خبر"""
    dt_paren, has_t_paren = _extract_parenthetical_persian_date(title_text)
    if dt_paren:
        return dt_paren, has_t_paren

    card_parent = a_tag.find_parent(["article", "li", "div"])
    if not card_parent or len(card_parent.find_all("a", href=True)) > 6:
        return None, False

    time_tag = card_parent.find("time")
    if time_tag:
        dt_attr = time_tag.get("datetime") or time_tag.get("content") or ""
        if dt_attr:
            dt_val, has_t = _parse_iso_or_rfc_datetime(dt_attr)
            if dt_val:
                return dt_val, has_t
        t_txt = time_tag.get_text(" ", strip=True)
        dt_val, has_t = _parse_persian_date_from_text(t_txt)
        if dt_val:
            return dt_val, has_t

    for el in card_parent.select(".date, .post-date, .entry-date, .news-date, .publish-date, .tarikh, .meta-date"):
        el_txt = el.get_text(" ", strip=True)
        dt_val, has_t = _parse_persian_date_from_text(el_txt)
        if dt_val:
            return dt_val, has_t
        dt_val, has_t = _parse_iso_or_rfc_datetime(el_txt)
        if dt_val:
            return dt_val, has_t

    return None, False


def extract_web_entries_from_soup(soup, web_url, base_domain, source_type):
    """استخراج دومرحله‌ای لینک‌های واقعی آگهی، اطلاعیه‌های دانشگاهی و اخبار سایت‌های تخصصی کافی‌نت"""
    for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
        tag.decompose()

    for widget in soup.select(".sidebar, #sidebar, .widget, .widgets, .related-posts, .side-bar"):
        widget.decompose()

    clean_web_url = canonicalize_url(web_url)
    job_source_types = ("hamedan_recruitment", "recruitment_general", "national_recruitment")
    min_len = (
        10
        if source_type in ("hamedan_recruitment", "university", "university_hamedan")
        else (20 if source_type == "cafenet_news" else 14)
    )
    max_len = 220 if source_type in ("cafenet_news",) + job_source_types else 190
    general_job_markers = (
        "استخدام", "دعوت به همکاری", "همکاری", "آزمون", "فراخوان", "جذب",
        "بهورز", "پزشک", "کارشناس", "تکنسین", "نتایج", "کارنامه",
        "ثبت نام", "ثبت‌نام", "منابع", "کارت ورود", "شرایط فروش",
    )

    entries = []
    seen_urls = set()

    def collect_from_tags(tag_list):
        for a_tag in tag_list:
            raw_href = (a_tag.get("href") or "").strip()
            if not raw_href or raw_href.startswith(("#", "javascript:", "mailto:", "tel:")):
                continue

            href = urljoin(base_domain, raw_href).split("#")[0]
            clean_href = canonicalize_url(href)

            if (
                not href.startswith(base_domain)
                or clean_href == canonicalize_url(base_domain)
                or clean_href == clean_web_url
                or clean_href in seen_urls
            ):
                continue

            lower_href = href.lower()
            if any(frag in lower_href for frag in config.EXCLUDED_URL_FRAGMENTS):
                continue

            parsed_href_check = urlparse(href)
            if parsed_href_check.path.rstrip("/").lower() in JOB_BOARD_EXCLUDED_EXACT_PATHS:
                continue

            pub_dt, has_time = _extract_date_from_url(href)

            if source_type == "cafenet_news":
                if any(frag in lower_href for frag in CAFENET_EXCLUDED_URL_PARTS):
                    continue
                if re.search(r"\.(jpg|jpeg|png|webp|pdf|zip|rar|mp4)(\?.*)?$", lower_href):
                    continue
                txt = _extract_card_title_for_link(a_tag)
                if _is_net120_url(href):
                    txt, net120_dt, net120_has_t = _parse_and_clean_net120_title(txt)
                    if not pub_dt and net120_dt:
                        pub_dt, has_time = net120_dt, net120_has_t
            elif source_type in job_source_types:
                raw_txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()
                txt, job_dt, job_has_t = _clean_job_board_title_and_date(raw_txt)
                if not pub_dt and job_dt:
                    pub_dt, has_time = job_dt, job_has_t
            else:
                txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()

            norm_txt = normalize_persian(txt)

            if (
                len(txt) < min_len
                or len(txt) > max_len
                or norm_txt in config.GENERIC_NAV_TITLES
                or norm_txt in CAFENET_GENERIC_CTA_TEXTS
                or norm_txt in JOB_BOARD_STATIC_TITLES
            ):
                continue

            if source_type == "cafenet_news":
                if len(norm_txt.split()) < 4:
                    continue
                if any(normalize_persian(ph) in norm_txt for ph in CAFENET_STATIC_TITLE_PHRASES):
                    continue

            if norm_txt.startswith(("استخدام استان", "استخدام های ", "اگهی های ", "صفحه ", "مشاهده ", "ادامه ", "جستجوی ")):
                continue

            if not pub_dt and source_type == "cafenet_news" and not _is_net120_url(href):
                pub_dt, has_time = _extract_card_date_for_link(a_tag, title_text=txt)

            if source_type == "cafenet_news":
                parsed_href = urlparse(href)
                path_parts = [p for p in parsed_href.path.split("/") if p]
                is_news_id_url = bool(
                    re.search(r"/(?:news|newsshow)(?:/[^/]+)?/\d+(?:/|$)", parsed_href.path, re.IGNORECASE)
                    or (
                        "/news" in parsed_href.path.lower()
                        and re.search(r"(?:^|&)id=\d+", parsed_href.query, re.IGNORECASE)
                    )
                )
                is_post_slug = (
                    len(path_parts) >= 1
                    and len(path_parts[-1]) >= 4
                    and path_parts[-1].lower() != "news"
                )
                in_content_block = bool(
                    a_tag.find_parent(["article", "main", "h1", "h2", "h3", "h4", "h5", "h6", "li"])
                    or a_tag.find_parent("div", class_=re.compile(r"\bcard\b", re.IGNORECASE))
                )
                if is_news_id_url or (is_post_slug and (in_content_block or len(txt) >= 24)):
                    seen_urls.add(clean_href)
                    entries.append({
                        "title": txt, "summary": txt, "link": href,
                        "published_at": pub_dt, "has_time": has_time,
                    })

            elif source_type in job_source_types:
                has_job_id = bool(re.search(r"/\d{4,}", href))
                has_marker = any(m in txt for m in config.HAMEDAN_JOB_MARKERS) or any(
                    m in txt for m in general_job_markers
                )
                in_article_header = bool(a_tag.find_parent(["article", "h2", "h3", "h4"]))
                if has_marker or has_job_id or in_article_header:
                    seen_urls.add(clean_href)
                    entries.append({
                        "title": txt, "summary": txt, "link": href,
                        "published_at": pub_dt, "has_time": has_time,
                    })

            elif source_type in ("university", "university_hamedan"):
                has_uni_marker = any(m in txt for m in config.UNIVERSITY_WEB_MARKERS)
                in_news_block = bool(a_tag.find_parent(["article", "h1", "h2", "h3", "h4", "li"]))
                if has_uni_marker or (in_news_block and len(txt) >= 18):
                    seen_urls.add(clean_href)
                    entries.append({
                        "title": txt, "summary": txt, "link": href,
                        "published_at": pub_dt, "has_time": has_time,
                    })

            else:
                if any(m in txt for m in general_job_markers):
                    seen_urls.add(clean_href)
                    entries.append({
                        "title": txt, "summary": txt, "link": href,
                        "published_at": pub_dt, "has_time": has_time,
                    })

            if len(entries) >= 22:
                break

    priority_tags = soup.select(
        "article a[href], main a[href], h1 a[href], h2 a[href], h3 a[href], h4 a[href], "
        "h5 a[href], h6 a[href], .card-title a[href], "
        ".entry-title a[href], .post-title a[href], .news-title a[href]"
    )
    collect_from_tags(priority_tags)

    if len(entries) < 3:
        collect_from_tags(soup.find_all("a", href=True))

    return entries


def fetch_entries_from_source(source):
    """دریافت اخبار از فیدهای RSS یا اسکرپر دومرحله‌ای صفحات وب"""
    entries = []
    source_type = source.get("type", "rss")
    last_status = None

    for feed_url in source.get("urls", []):
        try:
            resp = safe_http_get(feed_url, timeout=15)
            last_status = resp.status_code
            if resp.status_code == 200:
                parsed = feedparser.parse(resp.content)
                for item in parsed.entries or []:
                    title = clean_html_text(getattr(item, "title", ""))
                    summary = clean_html_text(
                        getattr(item, "summary", "") or getattr(item, "description", "")
                    )
                    link = getattr(item, "link", "").strip().split("#")[0]
                    if title and link:
                        pub_dt, has_time = _extract_rss_entry_datetime(item)
                        if not pub_dt:
                            pub_dt, has_time = _extract_date_from_url(link)
                        entries.append({
                            "title": title,
                            "summary": summary,
                            "link": link,
                            "published_at": pub_dt,
                            "has_time": has_time,
                        })
                if entries:
                    return entries, f"RSS ({len(entries)} مورد)"
        except Exception as e:
            last_status = str(e)[:60]
            continue

    for web_url in source.get("fallback_webs", []):
        try:
            resp = safe_http_get(web_url, timeout=15)
            last_status = resp.status_code
            if resp.status_code != 200:
                continue

            if _is_net120_url(web_url) and _is_net120_login_url(resp.url):
                last_status = "نیازمند ورود/اشتراک (Login)"
                continue

            parsed_url = urlparse(web_url)
            base_domain = f"{parsed_url.scheme}://{parsed_url.netloc}"
            soup = BeautifulSoup(resp.content, "html.parser")
            entries = extract_web_entries_from_soup(soup, web_url, base_domain, source_type)

            if entries:
                return entries, f"اسکرپ وب ({len(entries)} مورد)"
        except Exception as e:
            last_status = str(e)[:60]
            continue

    return entries, f"عدم دریافت (وضعیت: {last_status})"


def _remove_headline_link_lists(root):
    """حذف لیست‌های تیترهای «آخرین اخبار / پربازدیدها» پیش از استخراج متن اصلی خبر"""
    for list_tag in list(root.find_all(["ul", "ol"])):
        li_items = list_tag.find_all("li", recursive=False)
        if len(li_items) < 3:
            continue
        link_heavy_count = 0
        for li in li_items:
            li_txt = re.sub(r"\s+", " ", li.get_text(" ", strip=True))
            if not li_txt:
                continue
            a_tags = li.find_all("a", href=True)
            a_txt = " ".join(re.sub(r"\s+", " ", a.get_text(" ", strip=True)) for a in a_tags)
            if a_txt and (len(a_txt) / len(li_txt)) >= 0.72:
                link_heavy_count += 1
        if (link_heavy_count / len(li_items)) >= 0.75:
            list_tag.decompose()


def _extract_table_lines(content_root):
    """استخراج سطرهای جداول متنی HTML"""
    table_lines = []
    for table in content_root.find_all("table"):
        for tr in table.find_all("tr"):
            cells = [
                re.sub(r"\s+", " ", cell.get_text(" ", strip=True)).strip()
                for cell in tr.find_all(["th", "td"])
            ]
            cells = [c for c in cells if c]
            if len(cells) >= 2:
                row_str = " | ".join(cells)
                if 8 <= len(row_str) <= 450:
                    table_lines.append(row_str)
    return list(dict.fromkeys(table_lines))


def _pick_largest_from_srcset(srcset_str, page_url):
    if not srcset_str:
        return ""
    candidates = []
    for part in srcset_str.split(","):
        tokens = part.strip().split()
        if tokens and not tokens[0].startswith("data:image/"):
            w_num = 0
            if len(tokens) > 1 and tokens[1].endswith("w"):
                try:
                    w_num = int(tokens[1][:-1])
                except ValueError:
                    w_num = 0
            candidates.append((w_num, tokens[0]))
    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        return urljoin(page_url, candidates[0][1]).split("#")[0]
    return ""


def _pick_best_src_from_img(img_tag, page_url):
    parent_a = img_tag.find_parent("a", href=True)
    if parent_a:
        href = (parent_a.get("href") or "").strip()
        if re.search(r"\.(jpg|jpeg|png|webp)(\?.*)?$", href, re.IGNORECASE):
            return urljoin(page_url, href).split("#")[0]

    parent_pic = img_tag.find_parent("picture")
    if parent_pic:
        best_pic_url = ""
        for source_tag in parent_pic.find_all("source"):
            s_url = _pick_largest_from_srcset(
                (source_tag.get("srcset") or source_tag.get("data-srcset") or "").strip(),
                page_url,
            )
            if s_url:
                best_pic_url = s_url
                if re.search(r"\.(jpg|jpeg|png)(\?.*)?$", s_url, re.IGNORECASE):
                    return s_url
        if best_pic_url:
            return best_pic_url

    for attr in ("data-lazy-src", "data-src", "data-original", "data-full-url", "data-large-file"):
        val = (img_tag.get(attr) or "").strip()
        if val and not val.startswith("data:image/"):
            return urljoin(page_url, val).split("#")[0]

    srcset_url = _pick_largest_from_srcset(
        (img_tag.get("srcset") or img_tag.get("data-srcset") or "").strip(),
        page_url,
    )
    if srcset_url:
        return srcset_url

    src = (img_tag.get("src") or "").strip()
    if src and not src.startswith("data:image/"):
        return urljoin(page_url, src).split("#")[0]

    return ""


def _is_explicitly_tiny_img_tag(img_tag):
    """حذف سریع آیکون‌های خیلی کوچک پیش از دانلود"""
    for attr in ("width", "height"):
        raw = str(img_tag.get(attr) or "").strip().lower().replace("px", "")
        if raw.isdigit() and 0 < int(raw) < 120:
            return True
    return False


def _extract_candidate_image_urls(roots, page_url):
    """استخراج جامع تصاویر کاندید از بدنه متن، کادر اصلی مقاله، تگ‌های picture و لینک‌های مستقیم تصویر"""
    if not isinstance(roots, (list, tuple)):
        roots = [roots]

    scored_urls = []
    seen = set()
    order_idx = 0

    def _register_candidate(full_url, context_text, is_in_primary_body):
        nonlocal order_idx
        if not full_url or not full_url.startswith(("http://", "https://")):
            return

        canon = canonicalize_url(full_url)
        if canon in seen:
            return

        lower_url = full_url.lower()
        if lower_url.endswith((".svg", ".gif")) or ".svg?" in lower_url or ".gif?" in lower_url:
            return

        if any(bad in lower_url for bad in config.EXCLUDED_IMAGE_URL_WORDS):
            return

        alt_text = normalize_persian(f"{context_text} {full_url}")
        is_preferred = any(
            normalize_persian(w) in alt_text for w in config.PREFERRED_IMAGE_URL_WORDS
        )
        if is_preferred and is_in_primary_body:
            priority = 0
        elif is_preferred:
            priority = 1
        elif is_in_primary_body:
            priority = 2
        else:
            priority = 3

        seen.add(canon)
        scored_urls.append((priority, order_idx, full_url))
        order_idx += 1

    for root_pos, root in enumerate(roots):
        if root is None:
            continue
        is_primary = root_pos == 0

        for img in root.find_all("img"):
            if _is_explicitly_tiny_img_tag(img):
                continue
            full_url = _pick_best_src_from_img(img, page_url)
            fig = img.find_parent("figure")
            fig_caption = fig.get_text(" ", strip=True) if fig else ""
            ctx = f"{img.get('alt', '')} {img.get('title', '')} {fig_caption}"
            _register_candidate(full_url, ctx, is_primary)

        for a_tag in root.find_all("a", href=True):
            href = (a_tag.get("href") or "").strip()
            if re.search(r"\.(jpg|jpeg|png|webp)(\?.*)?$", href, re.IGNORECASE):
                full_url = urljoin(page_url, href).split("#")[0]
                ctx = f"{a_tag.get_text(' ', strip=True)} {a_tag.get('title', '')}"
                _register_candidate(full_url, ctx, is_primary)

    scored_urls.sort(key=lambda item: (item[0], item[1]))
    max_to_return = max(config.MAX_CANDIDATE_IMAGES * 2, 8)
    return [item[2] for item in scored_urls[:max_to_return]]


def fetch_article_details(url, fallback_summary):
    """باز کردن صفحه اصلی خبر (با دنبال کردن خودکار iframe در net120.ir و حذف فهرست اخبار جانبی)"""
    if not url:
        return {"text": fallback_summary, "image_urls": [], "published_at": None, "has_time": False}
    try:
        response = safe_http_get(url, timeout=15)
        if response.status_code != 200:
            return {"text": fallback_summary, "image_urls": [], "published_at": None, "has_time": False}

        effective_url = response.url or url
        if _is_net120_url(effective_url) and _is_net120_login_url(effective_url):
            return {"text": fallback_summary, "image_urls": [], "published_at": None, "has_time": False}

        soup = BeautifulSoup(response.content, "html.parser")

        # اگر خبر از net120.ir/NewsShow بود، آدرس واقعی خبر را از iframe یا لینک منبع استخراج کرده و همان صفحه اصلی را بخوان
        if _is_net120_url(effective_url):
            ext_url = _extract_net120_external_article_url(soup, effective_url)
            if ext_url:
                try:
                    ext_resp = safe_http_get(ext_url, timeout=15)
                    if ext_resp.status_code == 200 and len(ext_resp.content) > 500:
                        soup = BeautifulSoup(ext_resp.content, "html.parser")
                        effective_url = ext_resp.url or ext_url
                except Exception:
                    pass

        pub_dt, has_time = _extract_publish_date_from_soup(soup, url=effective_url)

        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()

        for widget in soup.select(
            ".sidebar, #sidebar, .widget, .widgets, .related-posts, .related-news, "
            ".more-news, .box-related, .also-read, .tags, .post-tags, .side-bar, .related, .comments, "
            ".banner, .ads, .advert, .advertisement, .latest-news, .last-news, .most-visited, "
            ".most-viewed, .hot-news, .breaking-news, .ticker, .news-ticker, .other-news, "
            ".similar-news, .related-articles, .suggested-news, .top-news, .news-list"
        ):
            widget.decompose()

        content_root = (
            soup.select_one(
                "[itemprop='articleBody'], .item-body, .item-fulltext, .news-text, .news-body, "
                ".news_body, .news_text, .article-body, .article-content, .entry-content, "
                ".post-content, .post-body, .single-content, .item-text, .news-content, "
                ".detail-body, .content-body, .body-text, .job-description, .job-content, "
                ".body, article, main"
            )
            or soup
        )

        article_root = (
            soup.select_one(
                "article, .single-news, .news-detail, .news-page, .item-detail, .post, .single, main"
            )
            or content_root
        )

        _remove_headline_link_lists(content_root)

        paragraphs = []
        for el in content_root.find_all(["p", "li", "h2", "h3", "h4", "blockquote"]):
            txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
            if not txt:
                continue
            if el.name in ("h2", "h3", "h4"):
                a_child = el.find("a", href=True)
                if a_child:
                    a_txt = re.sub(r"\s+", " ", a_child.get_text(" ", strip=True)).strip()
                    if a_txt and (len(a_txt) / len(txt)) >= 0.85:
                        continue
            if (
                len(txt) >= 12
                and "کلیه حقوق" not in txt
                and "بازنشر" not in txt
                and "انتهای پیام" not in txt
                and not txt.startswith(("بیشتر بخوانید", "مطالب مرتبط", "همچنان بخوانید", "برچسب"))
            ):
                paragraphs.append(txt)

        if len(" ".join(paragraphs)) < 160:
            raw_body_lines = [
                re.sub(r"\s+", " ", ln).strip()
                for ln in content_root.get_text(separator="\n").splitlines()
            ]
            for ln in raw_body_lines:
                if (
                    len(ln) >= 14
                    and "کلیه حقوق" not in ln
                    and "بازنشر" not in ln
                    and "انتهای پیام" not in ln
                    and not ln.startswith(("بیشتر بخوانید", "مطالب مرتبط", "همچنان بخوانید", "برچسب", "اشتراک"))
                ):
                    paragraphs.append(ln)

        table_lines = _extract_table_lines(content_root)
        unique_paragraphs = list(dict.fromkeys(paragraphs))

        combined_blocks = []
        if unique_paragraphs:
            combined_blocks.append("\n".join(unique_paragraphs))
        if table_lines:
            combined_blocks.append("جدول جزئیات و ارقام بخشنامه:\n" + "\n".join(table_lines[:40]))

        full_text = "\n\n".join(combined_blocks).strip()
        if len(full_text) <= len(fallback_summary):
            full_text = fallback_summary
        else:
            full_text = full_text[:3600]

        roots_for_images = [content_root]
        if article_root is not content_root:
            roots_for_images.append(article_root)
        image_urls = _extract_candidate_image_urls(roots_for_images, effective_url)

        return {
            "text": full_text,
            "image_urls": image_urls,
            "published_at": pub_dt,
            "has_time": has_time,
        }
    except Exception:
        return {"text": fallback_summary, "image_urls": [], "published_at": None, "has_time": False}
