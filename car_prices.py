import os
import sys
import re
import time
import requests
from bs4 import BeautifulSoup
import config
from scraper import (
    safe_http_get,
    normalize_persian,
    get_today_jalali_info,
)
from media_rubika import (
    send_admin_alert,
    split_long_message,
)

# ساعت و دقیقه انتشار خودکار شبانه (قابل تغییر از طریق فایل .env)
CAR_PRICE_POST_HOUR = int(os.getenv("CAR_PRICE_POST_HOUR", "21"))
CAR_PRICE_POST_MINUTE = int(os.getenv("CAR_PRICE_POST_MINUTE", "0"))
ENABLE_DAILY_CAR_PRICES = os.getenv("ENABLE_DAILY_CAR_PRICES", "true").strip().lower() != "false"

# منابع تاییدشده با جدول HTML مستقیم و زنده
IRANJIB_URL = "https://www.iranjib.ir/showgroup/45/"
HAMRAH_MECHANIC_URL = "https://www.hamrah-mechanic.com/carprice/"

# فهرست کامل ۴۸ خودروی هدف به ترتیب نمایش نهایی در کانال
CAR_SPECS = [
    {
        "name": "ساینا",
        "must": [("ساینا",)],
        "forbid": ("دوگانه", "گازسوز", "اتوماتیک", "اتومات", "اتو"),
        "prefer": ("s", "اس", "85", "دنده", "gx"),
    },
    {
        "name": "ساینا دوگانه",
        "must": [("ساینا",), ("دوگانه", "گازسوز")],
        "forbid": ("اتوماتیک", "اتومات", "اتو"),
        "prefer": ("s", "اس", "gx"),
    },
    {
        "name": "سهند",
        "must": [("سهند",)],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "دوگانه", "گازسوز", "e"),
        "prefer": ("s", "اس", "دنده"),
    },
    {
        "name": "سهند اتومات",
        "must": [("سهند",), ("اتوماتیک", "اتومات", "اتو", "e")],
        "forbid": ("دوگانه", "گازسوز"),
        "prefer": ("e", "اتوماتیک", "پلاس"),
    },
    {
        "name": "کوییک(S)",
        "must": [("کوییک",), ("s", "اس")],
        "forbid": ("rs", "ار اس", "gx", "gxl", "gxr", "جی ایکس", "اتوماتیک", "اتومات", "اتو", "r"),
        "prefer": ("85", "استاندارد", "دنده"),
    },
    {
        "name": "کوییک(RS)",
        "must": [("کوییک",), ("rs", "ار اس", "r تیپ s", "r s")],
        "forbid": ("gx", "gxl", "gxr", "اتوماتیک", "اتومات", "اتو"),
        "prefer": ("rs", "85"),
    },
    {
        "name": "کوییک(GX)",
        "must": [("کوییک",), ("gx", "gxl", "gxr", "جی ایکس")],
        "forbid": ("اتوماتیک", "اتومات", "اتو"),
        "prefer": ("gxl", "gx l", "l", "gx"),
    },
    {
        "name": "اطلس(S)",
        "must": [("اطلس",)],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "e", "پلاس", "g", "جی", "سانروف"),
        "prefer": ("s", "اس", "دنده"),
    },
    {
        "name": "اطلس(G) سانروف",
        "must": [("اطلس",), ("g", "جی", "سانروف")],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "e", "پلاس", "s", "اس"),
        "prefer": ("g", "سانروف"),
    },
    {
        "name": "پارس نوآ",
        "must": [("پارس نوا", "نوا", "p90")],
        "forbid": (),
        "prefer": ("دنده", "پارس نوا"),
    },
    {
        "name": "شاهین دنده بی‌سانروف",
        "must": [("شاهین",), ("gl", "جی ال", "بی سانروف", "بدون سانروف")],
        "forbid": ("اتوماتیک", "اتومات", "cvt", "پلاس"),
        "prefer": ("gl",),
    },
    {
        "name": "شاهین دنده باسانروف",
        "must": [("شاهین",), ("g", "جی", "سانروف", "دنده")],
        "forbid": ("gl", "جی ال", "بی سانروف", "بدون سانروف", "اتوماتیک", "اتومات", "cvt", "پلاس"),
        "prefer": ("g", "سانروف"),
    },
    {
        "name": "شاهین اتومات(cvt)",
        "must": [("شاهین",), ("اتوماتیک", "اتومات", "cvt")],
        "forbid": ("پلاس",),
        "prefer": ("cvt", "g"),
    },
    {
        "name": "شاهین پلاس",
        "must": [("شاهین",), ("پلاس",)],
        "forbid": (),
        "prefer": ("اتوماتیک", "اتومات"),
    },
    {
        "name": "سورن(XU7P)",
        "must": [("سورن",), ("xu7", "xu7p")],
        "forbid": ("دوگانه", "گازسوز", "ef7", "tu5", "tu5p"),
        "prefer": ("xu7p", "پلاس"),
    },
    {
        "name": "سورن(TU5)",
        "must": [("سورن",), ("tu5", "tu5p", "ef7")],
        "forbid": ("xu7", "xu7p", "دوگانه", "گازسوز"),
        "prefer": ("tu5p", "tu5", "ef7", "پلاس"),
    },
    {
        "name": "سورن دوگانه‌برق",
        "must": [("سورن",), ("دوگانه", "گازسوز")],
        "forbid": (),
        "prefer": ("بزرگ", "مخزن بزرگ", "ef7", "پلاس"),
    },
    {
        "name": "رانا دیسک",
        "must": [("رانا",)],
        "forbid": ("اتوماتیک", "اتومات"),
        "prefer": ("ارتقا", "پلاس", "پانوراما", "tu5p"),
    },
    {
        "name": "پ۲۰۷(tu3)",
        "must": [("207",), ("tu3",)],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "دنا"),
        "prefer": ("دنده", "tu3"),
    },
    {
        "name": "پ۲۰۷ هیدرول",
        "must": [("207",), ("هیدرولیک", "هیدرول")],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "tu3", "پانوراما", "پانا", "شیشه", "دنا", "صندوقدار", "sd"),
        "prefer": ("tu5", "دنده", "ارتقا"),
    },
    {
        "name": "پ۲۰۷فلز فرمان برقی",
        "must": [("207",)],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "tu3", "پانوراما", "پانا", "شیشه", "هیدرولیک", "هیدرول", "دنا", "صندوقدار", "sd", "mc"),
        "prefer": ("برقی", "فرمان برقی", "tu5", "tu5p", "فلز", "دنده"),
    },
    {
        "name": "پ۲۰۷ دنده پانارینگ",
        "must": [("207",), ("پانوراما", "پانا", "شیشه")],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "tu3", "دنا", "صندوقدار", "sd"),
        "prefer": ("الومینیومی", "الومینیوم", "ارتقا", "دنده", "tu5"),
    },
    {
        "name": "پ۲۰۷ اتو فلز",
        "must": [("207",), ("اتوماتیک", "اتومات", "اتو")],
        "forbid": ("پانوراما", "پانا", "شیشه", "دنا", "صندوقدار", "sd", "mc"),
        "prefer": ("tu5p", "فلز", "سقف فلز", "ارتقا"),
    },
    {
        "name": "پ۲۰۷ اتو پانا",
        "must": [("207",), ("اتوماتیک", "اتومات", "اتو"), ("پانوراما", "پانا", "شیشه")],
        "forbid": ("دنا", "صندوقدار", "sd", "mc"),
        "prefer": ("tu5p", "ارتقا", "پانوراما", "شیشه"),
    },
    {
        "name": "دنا دنده رینگ",
        "must": [("دنا",)],
        "forbid": ("اتوماتیک", "اتومات", "اتو", "207", "برقی"),
        "prefer": ("الومینیومی", "الومینیوم", "6 سرعته", "ef7p", "پلاس", "توربو"),
    },
    {
        "name": "دنا اتو",
        "must": [("دنا",), ("اتوماتیک", "اتومات", "اتو")],
        "forbid": ("207",),
        "prefer": ("اپشنال", "توربو", "پلاس"),
    },
    {
        "name": "تارا(V1)",
        "must": [("تارا",), ("v1", "v1p", "دنده")],
        "forbid": ("v4", "v2", "اتوماتیک", "اتومات", "اتو"),
        "prefer": ("پلاس", "v1p", "v1"),
    },
    {
        "name": "تارا(V4)توربو",
        "must": [("تارا",), ("v4", "اتوماتیک", "اتومات", "اتو")],
        "forbid": ("v1", "v1p", "v2", "دنده"),
        "prefer": ("v4", "lx", "اتوماتیک"),
    },
    {
        "name": "ریرا",
        "must": [("ریرا", "ری را")],
        "forbid": (),
        "prefer": ("توربو", "اتوماتیک"),
    },
    {
        "name": "هایما(S5)",
        "must": [("هایما",), ("s5", "اس 5", "5 اس")],
        "forbid": ("s8", "8s", "اس 8", "8 اس", "s7", "7x", "x7"),
        "prefer": ("پرو", "6 سرعته", "s5"),
    },
    {
        "name": "هایما(S8)",
        "must": [("هایما",), ("s8", "8s", "اس 8", "8 اس")],
        "forbid": ("s5", "اس 5", "s7", "7x", "x7"),
        "prefer": ("8s", "s8"),
    },
    {
        "name": "هایما(X7)",
        "must": [("هایما",), ("7x", "x7")],
        "forbid": ("s5", "s8", "8s", "اس 8", "8 اس", "s7"),
        "prefer": ("7x", "x7"),
    },
    {
        "name": "ایگل",
        "must": [("ایگل", "eagle")],
        "forbid": (),
        "prefer": ("kmc", "کی ام سی", "ایگل"),
    },
    {
        "name": "جک(x5)",
        "must": [("x5", "ایکس 5")],
        "forbid": ("j7", "s5", "t8", "t9", "a5", "بی ام و", "bmw"),
        "prefer": ("kmc", "کی ام سی", "جک"),
    },
    {
        "name": "جک(J7)",
        "must": [("j7", "جی 7")],
        "forbid": ("x5", "ej7", "برقی", "s5"),
        "prefer": ("kmc", "کی ام سی", "جک"),
    },
    {
        "name": "فیدلیتی الیت ۷ نفره",
        "must": [("فیدلیتی", "الیت"), ("الیت",)],
        "forbid": ("پرستیژ", "پرایم", "5 نفره"),
        "prefer": ("7", "هفت", "الیت"),
    },
    {
        "name": "فیدلیتی پرستیژ",
        "must": [("فیدلیتی",), ("پرستیژ", "پرایم")],
        "forbid": ("الیت",),
        "prefer": ("پرستیژ", "7", "هفت"),
    },
    {
        "name": "آریزو۸",
        "must": [("اریزو",), ("8",)],
        "forbid": ("6", "5"),
        "prefer": ("اکسلنت", "فونیکس", "8"),
    },
    {
        "name": "آریزو۶ جی‌تی",
        "must": [("اریزو",), ("6",)],
        "forbid": ("8", "5"),
        "prefer": ("gt", "جی تی", "فونیکس"),
    },
    {
        "name": "تیگو۷ دودف",
        "must": [("تیگو",), ("7",)],
        "forbid": ("8", "برقی", "هیبرید", "پلاگین", "e"),
        "prefer": ("پرومکس", "awd", "دو دیفرانسیل", "دودیفرانسیل", "پرو"),
    },
    {
        "name": "تیگو۸",
        "must": [("تیگو",), ("8",)],
        "forbid": ("7", "برقی", "هیبرید", "پلاگین", "e"),
        "prefer": ("پرومکس", "ie", "پرو"),
    },
    {
        "name": "اف ایکس",
        "must": [("fx", "اف ایکس")],
        "forbid": ("برقی", "ev", "الکتریکی"),
        "prefer": ("پریمیوم", "فونیکس", "awd"),
    },
    {
        "name": "رسپکت",
        "must": [("رسپکت",)],
        "forbid": (),
        "prefer": ("نیو", "تیپ 2", "2", "پرایم"),
    },
    {
        "name": "سیتروئن(c3)",
        "must": [("سیتروئن", "c3")],
        "forbid": ("c5",),
        "prefer": ("xr", "c3", "سایپا"),
    },
    {
        "name": "پراید وانت لاینر پاششی",
        "must": [("پراید", "151"), ("151", "وانت")],
        "forbid": ("اریسان", "نیسان", "مسقف"),
        "prefer": ("gx", "لاینر", "پاششی", "دا", "da"),
    },
    {
        "name": "آریسان بی مولتی",
        "must": [("اریسان",)],
        "forbid": ("پراید", "نیسان"),
        "prefer": ("2", "دوگانه"),
    },
    {
        "name": "نیسان تک",
        "must": [("نیسان", "زامیاد")],
        "forbid": (
            "اریسان", "دوگانه", "گازسوز", "دیزل", "پادرا", "کارون", "شوکا",
            "کیکس", "سلفی", "سیلفی", "قشقایی", "تریل", "التیما", "تیانا", "جوک", "سنترا", "پاترول", "اکسترا",
        ),
        "prefer": ("ابی", "بنزینی", "تک سوز", "زامیاد", "ex", "وانت", "اپشنال", "رادیال"),
    },
    {
        "name": "نیسان دوگانه",
        "must": [("نیسان", "زامیاد"), ("دوگانه", "گازسوز")],
        "forbid": (
            "اریسان", "دیزل", "پادرا", "کارون", "شوکا",
            "کیکس", "سلفی", "قشقایی", "تریل", "التیما",
        ),
        "prefer": ("ابی", "زامیاد", "ex", "وانت", "اپشنال", "رادیال"),
    },
]


def _clean_cell(text):
    if not text:
        return ""
    cleaned = text.replace("\u200e", " ").replace("\u200f", " ").replace("\u202a", " ").replace("\u202c", " ")
    return re.sub(r"\s+", " ", cleaned).strip()


def _to_latin_digits(text):
    if not text:
        return ""
    return text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))


def _normalize_for_car_check(text):
    """نرمال‌سازی دقیق با تفکیک حروف فارسی از انگلیسی/عدد (پشتیبانی کامل از نیم‌فاصله و کدهای لاتین)"""
    if not text:
        return ""
    s = _to_latin_digits(text)
    s = s.replace("\u200e", " ").replace("\u200f", " ").replace("\u200c", " ")
    s = s.replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    s = re.sub(r"([\u0600-\u06ff])([a-zA-Z0-9])", r"\1 \2", s)
    s = re.sub(r"([a-zA-Z0-9])([\u0600-\u06ff])", r"\1 \2", s)
    s = re.sub(r"[^\w\s\u0600-\u06ff]", " ", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _kw_in_norm_text(padded_norm_text, raw_kw):
    kw = _normalize_for_car_check(raw_kw)
    if not kw:
        return False
    if len(kw) <= 3 or kw.isascii():
        return f" {kw} " in padded_norm_text
    return kw in padded_norm_text


def _extract_model_year(text):
    latin = _to_latin_digits(text or "")
    years = [int(y) for y in re.findall(r"\b(140[0-9]|202[0-9])\b", latin)]
    return max(years) if years else 0


def _parse_price_cell(cell_text, is_rial_context=False):
    """استخراج دقیق قیمت تومانی از یک سلول جدول (نادیده گرفتن درصدها، خط تیره و سال ساخت)"""
    if not cell_text:
        return None
    if "%" in cell_text or "٪" in cell_text:
        return None

    clean = _to_latin_digits(cell_text).strip()
    if clean in ("-", "--", "---", "—", "ناموجود", "توافقی", "متوقف", "توقف تولید"):
        return None

    val = None
    m_comma = re.search(r"(?<![-\d])(\d{1,3}(?:[,،٬]\d{3}){2,3})(?!\d)", clean)
    if m_comma:
        num_str = m_comma.group(1).replace(",", "").replace("،", "").replace("٬", "")
        val = float(num_str)
    else:
        m_plain = re.search(r"(?<![-\d])(\d{9,11})(?!\d)", clean)
        if m_plain:
            val = float(m_plain.group(1))
        else:
            m_unit = re.search(r"(\d+(?:\.\d+)?)\s*(میلیارد|میلیون)", clean)
            if m_unit:
                mult = 1_000_000_000.0 if m_unit.group(2) == "میلیارد" else 1_000_000.0
                val = float(m_unit.group(1)) * mult

    if val is None or val <= 0:
        return None

    if is_rial_context and val >= 3_000_000_000:
        val = val / 10.0
    elif val > 40_000_000_000:
        val = val / 10.0

    int_toman = int(round(val))
    if 300_000_000 <= int_toman <= 35_000_000_000:
        return int_toman
    return None


def _extract_table_context_title(table_tag):
    caption = table_tag.find("caption")
    if caption:
        c_txt = _clean_cell(caption.get_text(" ", strip=True))
        if c_txt:
            return c_txt[:90]
    prev_heading = table_tag.find_previous(["h1", "h2", "h3", "h4"])
    if prev_heading:
        h_txt = _clean_cell(prev_heading.get_text(" ", strip=True))
        if h_txt and len(h_txt) <= 100:
            return h_txt
    return ""


def _detect_header_columns(table_tag):
    header_cells = []
    thead = table_tag.find("thead")
    if thead:
        tr = thead.find("tr")
        if tr:
            header_cells = [_clean_cell(c.get_text(" ", strip=True)) for c in tr.find_all(["th", "td"])]
    if not header_cells:
        first_tr = table_tag.find("tr")
        if first_tr:
            cand = [_clean_cell(c.get_text(" ", strip=True)) for c in first_tr.find_all(["th", "td"])]
            joined = " ".join(cand)
            if first_tr.find("th") or ("بازار" in joined) or ("کارخانه" in joined) or ("نمایندگی" in joined):
                header_cells = cand

    name_col = None
    market_col = None
    factory_col = None

    for idx, h in enumerate(header_cells):
        h_norm = normalize_persian(h)
        if not h_norm:
            continue
        if "تغییر" in h_norm or "نوسان" in h_norm or "درصد" in h_norm:
            continue
        if ("بازار" in h_norm or "ازاد" in h_norm) and market_col is None:
            market_col = idx
        elif ("کارخانه" in h_norm or "نمایندگی" in h_norm or "مصوب" in h_norm or "شرکت" in h_norm) and factory_col is None:
            factory_col = idx
        elif ("خودرو" in h_norm or "نام" in h_norm or "مدل" in h_norm or "تیپ" in h_norm) and name_col is None:
            name_col = idx
        elif "قیمت" in h_norm and market_col is None and factory_col is None:
            market_col = idx

    return header_cells, name_col, market_col, factory_col


def _scrape_structured_source(source_name, url, default_has_factory=False):
    records = []
    seen_sigs = set()

    try:
        resp = safe_http_get(url, timeout=20)
        if resp.status_code != 200:
            return [], f"خطای HTTP {resp.status_code}"

        soup = BeautifulSoup(resp.content, "html.parser")
        tables = soup.find_all("table")

        for table in tables:
            table_title = _extract_table_context_title(table)
            header_cells, h_name_col, h_market_col, h_factory_col = _detect_header_columns(table)
            header_joined = " ".join(header_cells)
            is_rial_table = ("ریال" in header_joined) and ("تومان" not in header_joined)

            for tr in table.find_all("tr"):
                raw_cells = [_clean_cell(c.get_text(" ", strip=True)) for c in tr.find_all(["td", "th"])]
                if len(raw_cells) < 2:
                    continue

                if header_cells and raw_cells == header_cells:
                    continue

                name_idx = None
                if h_name_col is not None and h_name_col < len(raw_cells) and raw_cells[h_name_col]:
                    name_idx = h_name_col
                else:
                    for i, c_txt in enumerate(raw_cells):
                        if c_txt and "%" not in c_txt and re.search(r"[\u0600-\u06ffA-Za-z]", c_txt):
                            if _parse_price_cell(c_txt) is None:
                                name_idx = i
                                break

                if name_idx is None:
                    continue

                car_name_raw = raw_cells[name_idx]
                if len(car_name_raw) < 2 or "نام خودرو" in car_name_raw or "قیمت بازار" in car_name_raw:
                    continue

                market_toman = None
                factory_toman = None

                if h_market_col is not None and h_market_col < len(raw_cells):
                    market_toman = _parse_price_cell(raw_cells[h_market_col], is_rial_context=is_rial_table)
                    if h_factory_col is not None and h_factory_col < len(raw_cells):
                        factory_toman = _parse_price_cell(raw_cells[h_factory_col], is_rial_context=is_rial_table)
                else:
                    post_cells = [
                        c for c in raw_cells[name_idx + 1:]
                        if ("%" not in c and "٪" not in c and not c.startswith("("))
                    ]
                    if len(post_cells) >= 1:
                        market_toman = _parse_price_cell(post_cells[0], is_rial_context=is_rial_table)
                    if default_has_factory and len(post_cells) >= 2:
                        factory_toman = _parse_price_cell(post_cells[1], is_rial_context=is_rial_table)

                if not market_toman and not factory_toman:
                    continue

                full_label = car_name_raw
                if table_title and not any(w in table_title for w in ("تولید داخل", "خودروهای", "قیمت روز")):
                    if normalize_persian(table_title) not in normalize_persian(car_name_raw):
                        full_label = f"{table_title} {car_name_raw}"

                year = _extract_model_year(full_label)
                sig = f"{source_name}|{full_label}|{market_toman}|{factory_toman}"
                if sig in seen_sigs:
                    continue
                seen_sigs.add(sig)

                records.append({
                    "id": len(records) + 1,
                    "source": source_name,
                    "name": car_name_raw,
                    "full_label": full_label,
                    "norm_padded": f" {_normalize_for_car_check(full_label)} ",
                    "year": year,
                    "market_toman": market_toman,
                    "factory_toman": factory_toman,
                })

        return records, f"{len(records)} سطر ساختارمند"
    except Exception as e:
        return [], f"خطا: {str(e)[:60]}"


def _row_matches_spec(row, spec):
    padded = row["norm_padded"]
    for group in spec["must"]:
        if not any(_kw_in_norm_text(padded, kw) for kw in group):
            return False
    for bad in spec["forbid"]:
        if _kw_in_norm_text(padded, bad):
            return False
    return True


def _score_row_for_spec(row, spec, prefer_factory=False):
    score = 0
    if row["market_toman"]:
        score += 50
    if prefer_factory and row["factory_toman"]:
        score += 120
    if row["year"] >= 1400:
        score += (row["year"] - 1400) * 20

    padded = row["norm_padded"]
    for pref in spec.get("prefer", ()):
        if _kw_in_norm_text(padded, pref):
            score += 12

    if " کارکرده " in padded or " قدیم " in padded:
        score -= 40
    score -= min(len(row["name"]) // 25, 4)
    return score


def _find_best_unused_row(spec, rows, used_ids, prefer_factory=False):
    best_row = None
    best_score = -10**9
    for row in rows:
        if row["id"] in used_ids:
            continue
        if not _row_matches_spec(row, spec):
            continue
        sc = _score_row_for_spec(row, spec, prefer_factory=prefer_factory)
        if sc > best_score:
            best_score = sc
            best_row = row
    return best_row


def _format_billion_toman(toman_val):
    return f"{toman_val / 1_000_000_000:.3f}"


def generate_daily_car_price_post(verbose=False):
    """استخراج ۱۰۰٪ پایتونی و ریاضی قیمت بازار، کارخانه و اختلاف دقیق (صفر مصرف AI)"""
    today_info = get_today_jalali_info()
    header_date = f"{today_info['weekday_fa']} {today_info['jd']} {today_info['month_fa']} {today_info['jy']}"

    ij_rows, ij_status = _scrape_structured_source("ایران‌جیب", IRANJIB_URL, default_has_factory=True)
    hm_rows, hm_status = _scrape_structured_source("همراه مکانیک", HAMRAH_MECHANIC_URL, default_has_factory=False)

    source_stats = {
        "ایران‌جیب": ij_status,
        "همراه مکانیک": hm_status,
    }

    if verbose:
        print("📊 وضعیت استخراج ساختاری مستقیم (پایتون خالص — صفر مصرف AI):")
        print(f"   • ایران‌جیب (بازار + کارخانه): {ij_status}")
        print(f"   • همراه مکانیک (بازار مدل روز): {hm_status}")

    if len(ij_rows) + len(hm_rows) < 20:
        msg = f"استخراج زنده قیمت خودرو ناکافی بود (ایران‌جیب: {ij_status} | همراه مکانیک: {hm_status})."
        print(f"   ⚠️ {msg}")
        send_admin_alert("car_price_scrape_failed", msg)
        return None, source_stats

    specs_by_specificity = sorted(
        CAR_SPECS,
        key=lambda sp: (len(sp["must"]), len(sp["forbid"])),
        reverse=True,
    )

    used_ij_ids = set()
    used_hm_ids = set()
    matched_results = {}

    for spec in specs_by_specificity:
        ij_match = _find_best_unused_row(spec, ij_rows, used_ij_ids, prefer_factory=True)
        hm_match = _find_best_unused_row(spec, hm_rows, used_hm_ids, prefer_factory=False)

        market_toman = None
        factory_toman = None
        trace_source = ""

        if ij_match and ij_match["market_toman"]:
            market_toman = ij_match["market_toman"]
            factory_toman = ij_match["factory_toman"]
            trace_source = f"[ایران‌جیب] {ij_match['name']}"
            used_ij_ids.add(ij_match["id"])
            if hm_match:
                used_hm_ids.add(hm_match["id"])
        elif ij_match and ij_match["factory_toman"] and hm_match and hm_match["market_toman"]:
            market_toman = hm_match["market_toman"]
            factory_toman = ij_match["factory_toman"]
            trace_source = f"[همراه مکانیک + ایران‌جیب] {hm_match['name']} / {ij_match['name']}"
            used_ij_ids.add(ij_match["id"])
            used_hm_ids.add(hm_match["id"])
        elif hm_match and hm_match["market_toman"]:
            market_toman = hm_match["market_toman"]
            factory_toman = hm_match["factory_toman"]
            trace_source = f"[همراه مکانیک] {hm_match['name']}"
            used_hm_ids.add(hm_match["id"])

        if not market_toman:
            continue

        if factory_toman:
            if factory_toman < int(market_toman * 0.25) or factory_toman > int(market_toman * 1.15):
                factory_toman = None

        matched_results[spec["name"]] = {
            "market_toman": market_toman,
            "factory_toman": factory_toman,
            "trace": trace_source,
        }

    car_blocks = []
    missing_cars = []
    with_factory_count = 0

    if verbose:
        print("\n🔎 جدول راستی‌آزمایی سطربه‌سطر (منبع دقیق هر خودرو):")

    for spec in CAR_SPECS:
        car_name = spec["name"]
        res = matched_results.get(car_name)
        if not res:
            missing_cars.append(car_name)
            continue

        market_toman = res["market_toman"]
        factory_toman = res["factory_toman"]
        market_str = _format_billion_toman(market_toman)

        if factory_toman:
            diff_toman = market_toman - factory_toman
            factory_str = _format_billion_toman(factory_toman)
            with_factory_count += 1
            if diff_toman >= 0:
                diff_str = _format_billion_toman(diff_toman)
                price_line = f"🔹 بازار: {market_str} | کارخانه: {factory_str} | اختلاف: {diff_str}"
            else:
                diff_str = _format_billion_toman(abs(diff_toman))
                price_line = f"🔹 بازار: {market_str} | کارخانه: {factory_str} | اختلاف: -{diff_str} (زیر کارخانه)"
        else:
            price_line = f"🔹 بازار: {market_str} (کارخانه اعلام نشده)"

        car_blocks.append(f"🚘 {car_name}\n{price_line}")

        if verbose:
            print(f"   • {car_name}  <=  {res['trace']}  |  {price_line.replace('🔹 ', '')}")

    if verbose:
        print(f"\n✅ جمع‌بندی: {len(car_blocks)} خودرو تطبیق یافت ({with_factory_count} مورد دارای قیمت کارخانه و اختلاف دقیق)")
        if missing_cars:
            print(f"⚠️ خودروهای بدون سطر منطبق در این لحظه ({len(missing_cars)} مورد): {', '.join(missing_cars)}")

    if len(car_blocks) < 15:
        print(f"   ⚠️ تعداد خودروهای تطبیق‌یافته کمتر از حد مجاز است ({len(car_blocks)} خودرو).")
        return None, source_stats

    header = (
        f"🔴 قیمت روز بازار آزاد و کارخانه خودروهای پرفروش/ {header_date}\n"
        f"🔺قیمت‌ها به میلیارد تومان (مثلاً 2.075 یعنی ۲ میلیارد و ۷۵ میلیون تومان)\n"
        f"🔺این رسانه صرفاً اعلام‌کننده نرخ‌های کف بازار و مصوب کارخانه می‌باشد."
    )
    body = "\n".join(car_blocks)
    footer_block = f"\n\n{config.CAFENET_FOOTER}" if config.CAFENET_FOOTER.strip() else ""

    final_post = (
        f"{header}\n\n"
        f"{body}"
        f"{footer_block}\n\n"
        f"🆔 {config.CHANNEL_DISPLAY_ID}"
    )
    return final_post, source_stats


def _send_preview_to_admin(text):
    """ارسال پیش‌نمایش لیست قیمت به چت خصوصی ادمین (با تقسیم خودکار هوشمند برای سقف کاراکتر روبیکا)"""
    if not config.ADMIN_CHAT_ID or not config.RUBIKA_BOT_TOKEN:
        print("⚠️ ADMIN_CHAT_ID یا توکن روبیکا تنظیم نشده؛ پیش‌نمایش فقط در ترمینال نمایش داده شد.")
        return False

    full_preview = f"🧪 [پیش‌نمایش خصوصی — استخراج مستقیم و ریاضی — در کانال منتشر نشده است]\n\n{text}"
    chunks = split_long_message(full_preview, max_chars=2400)
    print(f"   📏 طول کل متن: {len(full_preview)} کاراکتر | ارسال در {len(chunks)} بخش پیوسته به روبیکا...")

    for idx, chunk in enumerate(chunks, start=1):
        payload = {
            "chat_id": config.ADMIN_CHAT_ID,
            "text": chunk,
        }
        try:
            r = requests.post(f"{config.RUBIKA_BASE_URL}/sendMessage", json=payload, timeout=25)
            if r.status_code != 200 or r.json().get("status") != "OK":
                print(f"   ❌ خطای روبیکا در ارسال بخش {idx}/{len(chunks)}: کد {r.status_code} | {r.text[:200]}")
                return False
            if idx < len(chunks):
                time.sleep(1.5)
        except Exception as e:
            print(f"   ❌ خطای شبکه‌ای در ارسال بخش {idx}/{len(chunks)} به چت ادمین: {e}")
            return False

    return True


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except Exception:
        pass

    print("🚗 تست زنده موتور تمام‌پایتونی قیمت بازار، کارخانه و اختلاف دقیق (صفر مصرف AI)...")
    post_text, _ = generate_daily_car_price_post(verbose=True)
    if post_text:
        print("\n" + "=" * 72)
        if _send_preview_to_admin(post_text):
            print("📩 پیش‌نمایش کامل با موفقیت به چت خصوصی شما در روبیکا ارسال شد!")
        print("=" * 72)
    else:
        print("❌ ساخت لیست قیمت خودرو ناموفق بود.")
