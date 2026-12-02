import os
import sys
import re
import json
import time
from datetime import datetime
from urllib.parse import urljoin, urlparse, urlunparse, parse_qsl, urlencode, quote
import requests
import feedparser
from bs4 import BeautifulSoup
from dotenv import load_dotenv

# فعال‌سازی چاپ آنی و زنده گزارش‌ها در ترمینال و لاگ سرورهای ابری (لینوکس/لیارا)
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

# ۱. شناسایی دقیق مسیر پوشه پروژه و بارگذاری تنظیمات از فایل .env
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(BASE_DIR, ".env"))

RUBIKA_BOT_TOKEN = (os.getenv("RUBIKA_BOT_TOKEN") or "").strip()
RUBIKA_API_URL = (os.getenv("RUBIKA_API_URL") or "https://botapi.rubika.ir/v3").strip().rstrip("/")
RUBIKA_CHANNEL_ID = (os.getenv("RUBIKA_CHANNEL_ID") or "").strip()
GAPGPT_API_KEY = (os.getenv("GAPGPT_API_KEY") or "").strip()

RUBIKA_BASE_URL = f"{RUBIKA_API_URL}/{RUBIKA_BOT_TOKEN}"
GAPGPT_URL = "https://api.gapgpt.ir/v1/chat/completions"

# ۲. تنظیمات مدیریتی، مسیر دیسک تاریخچه، فوتر اختصاصی کافی‌نت و هشدار خصوصی به ادمین
HISTORY_FILE = (os.getenv("HISTORY_FILE") or "").strip() or os.path.join(BASE_DIR, "posted_news.json")
MAX_POSTS_PER_RUN = 5            # حداکثر ۵ پست در هر دور ۱۵ دقیقه‌ای
MAX_POSTS_PER_SOURCE = 1         # حداکثر ۱ پست از هر سایت در هر دور
CHECK_INTERVAL_MINUTES = 15      # فاصله زمانی بررسی خودکار اخبار (به دقیقه)
MODELS_TO_TRY = ["gpt-4o-mini", "gemini-2.5-flash"]

# فوتر ثابت پایین پست‌ها (خوانده‌شده از فایل .env برای حفظ حریم خصوصی در گیت‌هاب)
_raw_footer = (os.getenv("CAFENET_FOOTER") or "").strip()
CAFENET_FOOTER = _raw_footer.replace("\\n", "\n") if _raw_footer else (
    "💻 ارائه کلیه خدمات الکترونیکی و ثبت‌نام‌های اینترنتی (حضوری و غیرحضوری)"
)

# تنظیمات هشدار اضطراری به چت خصوصی ادمین (خوانده‌شده از فایل .env برای حفظ امنیت در گیت‌هاب)
ENABLE_ADMIN_ALERTS = True
ADMIN_CHAT_ID = (os.getenv("ADMIN_CHAT_ID") or "").strip()
ALERT_COOLDOWN_SECONDS = 3600    # ارسال هر نوع هشدار حداکثر یک‌بار در ساعت
LAST_ALERTS = {}

# ۳. فهرست ۱۵ منبع تاییدشده و اولویت‌بندی‌شده (ویژه همدان + استخدام سراسری + خودرویی + خبرگزاری‌ها)
SOURCES = [
    # ۱. صفحات و فیدهای اختصاصی استخدام استان همدان (اولویت اول)
    {
        "name": "ایران استخدام (ویژه همدان)",
        "urls": [
            f"https://iranestekhdam.ir/tag/{quote('استخدام-همدان')}/feed/",
            f"https://iranestekhdam.ir/?s={quote('همدان')}&feed=rss2",
        ],
        "fallback_webs": [
            f"https://iranestekhdam.ir/tag/{quote('استخدام-همدان')}/",
            f"https://iranestekhdam.ir/?s={quote('همدان')}",
        ],
        "type": "hamedan_recruitment",
    },
    {
        "name": "ای استخدام (ویژه همدان)",
        "urls": [],
        "fallback_webs": [
            f"https://www.e-estekhdam.com/{quote('استخدام-های-همدان')}",
            f"https://www.e-estekhdam.com/{quote('استخدام-همدان')}",
        ],
        "type": "hamedan_recruitment",
    },

    # ۲. فید سراسری سایت‌های تخصصی استخدام (استخدام‌های دولتی و خصوصی سراسری، دورکاری و شامل همدان)
    {
        "name": "ایران استخدام (سراسری)",
        "urls": ["https://iranestekhdam.ir/feed/"],
        "fallback_webs": ["https://iranestekhdam.ir/"],
        "type": "recruitment_general",
    },
    {
        "name": "ای استخدام (سراسری)",
        "urls": ["https://www.e-estekhdam.com/feed", "https://www.e-estekhdam.com/rss"],
        "fallback_webs": ["https://www.e-estekhdam.com/"],
        "type": "recruitment_general",
    },

    # ۳. منابع خبری اختصاصی استان همدان
    {"name": "ایسنا همدان", "urls": ["https://www.isna.ir/rss/tp/38"], "type": "rss"},
    {"name": "خبرگزاری مهر همدان", "urls": ["https://www.mehrnews.com/rss/pl/61"], "type": "rss"},

    # ۴. سایت‌های تخصصی و معتبر خودرویی
    {"name": "پدال (اخبار خودرو)", "urls": ["https://www.pedal.ir/feed/"], "type": "rss"},
    {"name": "مجله همراه مکانیک", "urls": ["https://www.hamrah-mechanic.com/mag/feed/"], "type": "rss"},
    {"name": "چرخان (اخبار خودرو)", "urls": ["https://charkhan.com/feed"], "type": "rss"},

    # ۵. خبرگزاری‌های رسمی و اقتصادی کشور
    {"name": "تجارت‌نیوز", "urls": ["https://tejaratnews.com/feed"], "type": "rss"},
    {"name": "اقتصادآنلاین", "urls": ["https://www.eghtesadonline.com/fa/rss/allnews"], "type": "rss"},
    {"name": "خبرگزاری ایسنا", "urls": ["https://www.isna.ir/rss"], "type": "rss"},
    {"name": "خبرآنلاین", "urls": ["https://www.khabaronline.ir/rss"], "type": "rss"},
    {"name": "خبرگزاری مهر", "urls": ["https://www.mehrnews.com/rss"], "type": "rss"},
    {"name": "باشگاه خبرنگاران جوان", "urls": ["https://www.yjc.ir/fa/rss/allnews"], "type": "rss"},
]

# ۴. تنظیمات فیلتر جغرافیایی (استان همدان + چنداستانی شامل همدان + سراسری/دورکاری مجاز؛ سایر استان‌ها غیرمجاز)
HAMEDAN_LOCATIONS = [
    "همدان", "استان همدان", "ملایر", "نهاوند", "تویسرکان", "اسدآباد", "اسداباد",
    "کبودرآهنگ", "کبودراهنگ", "شهرستان بهار", "شهر بهار", "رزن", "فامنین",
    "درگزین", "لالجین", "قهاوند",
]

NATIONWIDE_KEYWORDS = [
    "سراسری", "سراسر کشور", "سراسر ایران", "کل کشور", "تمامی استان", "تمام استان",
    "همه استان", "کلیه استان", "31 استان", "سی و یک استان", "استان های کشور",
    "استانهای کشور", "سطح کشور", "دستگاه های اجرایی", "آزمون فراگیر",
    "دورکاری", "دورکار", "بدون محدودیت استان",
    # خودروسازان سواری، تجاری، کامیون و وارداتی (ذاتاً کشوری)
    "ایران خودرو", "ایران‌خودرو", "ایران خودرو دیزل", "سایپا", "سایپا دیزل",
    "پارس خودرو", "زامیاد", "بهمن موتور", "بهمن دیزل", "مدیران خودرو",
    "کرمان موتور", "فردا موتور", "آرین موتور", "آرین پارس موتور", "ماموت خودرو",
    "ماموت دیزل", "سیبا موتور", "آریا دیزل", "کاریزان خودرو", "پیلسان",
    "خودروهای وارداتی", "خودرو وارداتی", "فروش کامیون", "فروش کامیونت", "فروش کشنده",
    # طرح‌ها و سامانه‌های کشوری
    "سهام عدالت", "یارانه", "کالابرگ", "سازمان سنجش", "ترمیم معدل", "کنکور",
    "صندوق اعتباری هنر", "درگاه ملی مجوزها", "سامانه مودیان", "سازمان ثبت احوال",
    "سامانه سماح", "سامانه بازارگاه", "بیمه سلامت", "شرکت ملی پست",
]

# نشانه‌های قطعی سراسری بودن در متن کامل خبر (برای جلوگیری از حذف اخبار کشوری که نام همدان در آن‌ها نیامده)
STRONG_NATIONWIDE_FULLTEXT_MARKERS = [
    "سراسر کشور", "سراسر ایران", "کل کشور", "تمامی استان", "تمام استان", "همه استان",
    "کلیه استان", "31 استان", "سی و یک استان", "استان های کشور", "استانهای کشور",
    "سطح کشور", "دورکاری", "دورکار", "بدون محدودیت مکانی", "بدون محدودیت استانی",
    # خودروسازان و طرح‌های فروش کشوری (سواری و سنگین/تجاری)
    "ایران خودرو", "ایران‌خودرو", "ایران خودرو دیزل", "سایپا", "سایپا دیزل",
    "پارس خودرو", "زامیاد", "بهمن موتور", "بهمن دیزل", "مدیران خودرو",
    "کرمان موتور", "فردا موتور", "آرین موتور", "ماموت خودرو", "ماموت دیزل",
    "سیبا موتور", "آریا دیزل", "خودروهای وارداتی", "خودرو وارداتی",
    "سامانه یکپارچه خودرو", "فروش کامیون", "فروش کامیونت", "فروش کشنده",
    "ثبت نام کامیون", "ثبت نام کامیونت", "ثبت نام کشنده",
    # دانشگاه‌ها، یارانه و سامانه‌های سراسری ۲۴ حوزه
    "سازمان سنجش", "ترمیم معدل", "سابقه تحصیلی", "امتحانات نهایی", "دانشگاه آزاد",
    "پیام نور", "علمی کاربردی", "مای مدیو", "سهام عدالت", "کالابرگ", "یارانه نقدی", "یارانه معیشتی",
    "سامانه ثنا", "سامانه سخا", "سامانه سجام", "سامانه خودنویس", "سامانه کاتب",
    "سامانه مودیان", "سازمان امور مالیاتی", "سازمان ثبت احوال", "پنجره ملی خدمات دولت",
    "وام ازدواج", "وام فرزندآوری", "نهضت ملی مسکن", "درگاه ملی مجوزها", "درگاه ملی مجوز",
    "سامانه جامع تجارت", "سامانه بازارگاه", "بیمه شخص ثالث", "بیمه سلامت",
    "صندوق اعتباری هنر", "سامانه سماح", "شرکت ملی پست", "گمرک جمهوری اسلامی", "سامانه همتا",
]

OTHER_PROVINCES_AND_CITIES = [
    "تهران", "شهریار", "اسلامشهر", "رباط کریم", "ورامین", "پاکدشت", "پردیس", "ملارد", "اندیشه",
    "گلستان", "گرگان", "گنبد کاووس", "مازندران", "ساری", "بابل", "آمل", "قائمشهر", "میاندورود", "گلوگاه",
    "گیلان", "رشت", "لاهیجان", "بندر انزلی", "بندرانزلی", "خراسان", "مشهد", "نیشابور", "سبزوار", "بجنورد", "بیرجند",
    "آذربایجان", "تبریز", "مراغه", "بناب", "ارومیه", "خوی", "اردبیل", "زنجان", "قزوین",
    "البرز", "کرج", "ماهدشت", "فردیس", "قم", "استان قم", "شکوهیه", "شهرک صنعتی شکوهیه",
    "استان مرکزی", "اراک", "ساوه", "شهر صنعتی کاوه",
    "لرستان", "خرم آباد", "بروجرد", "کرمانشاه", "کردستان", "سنندج", "ایلام",
    "خوزستان", "اهواز", "آبادان", "دزفول", "شوش", "شوشتر", "اندیمشک", "ماهشهر",
    "چهارمحال", "شهرکرد", "کهگیلویه", "یاسوج", "استان فارس", "شیراز", "کازرون", "مرودشت",
    "بوشهر", "هرمزگان", "بندرعباس", "قشم", "جزیره کیش", "کرمان", "سیرجان", "رفسنجان",
    "یزد", "میبد", "سیستان", "بلوچستان", "زاهدان", "سمنان", "اصفهان", "کاشان", "نجف آباد",
]

# نشانه‌های استخدام سراسری، دولتی، بانکی، صنعتی ملی، نظامی، دورکاری و شرکت‌های خصوصی کشوری/چنداستانی
NATIONAL_RECRUITMENT_MARKERS = [
    "سراسری", "کل کشور", "سراسر کشور", "سراسر ایران", "31 استان", "سی و یک استان",
    "چند استان", "تمامی استان", "تمام استان", "همه استان", "کلیه استان", "استان های", "استانهای",
    "دورکاری", "دورکار", "غیرحضوری", "بدون محدودیت", "کشوری",
    "دولتی", "دستگاه های اجرایی", "فراگیر",
    "بانک", "آموزش و پرورش", "تامین اجتماعی", "قوه قضائیه", "وزارت",
    "ارتش", "سپاه", "فراجا", "نیروی انتظامی", "وزارت دفاع", "دانشگاه افسری",
    "مرزبانی", "نفت", "گاز", "پتروشیمی", "سازمان سنجش", "جهاد دانشگاهی",
    "بیمه مرکزی", "مخابرات", "راه آهن", "راه‌آهن", "فرودگاه", "گمرک", "مالیاتی",
    # شرکت‌های خصوصی و هلدینگ‌های سراسری/زنجیره‌ای
    "زنجیره ای", "افق کوروش", "فروشگاه رفاه", "جانبو", "دیجی کالا", "اسنپ", "تپسی",
    "میهن", "کاله", "گلرنگ", "همراه اول", "ایرانسل", "رایتل", "مپنا", "تیپاکس", "پست",
]

# لیست مسدودسازی فوری اخبار مرتبط با اتباع خارجی (بررسی روی تیتر و خلاصه با صفر مصرف AI)
EXCLUDED_FOREIGN_NATIONAL_KEYWORDS = [
    "اتباع", "اتباع خارجی", "اتباع بیگانه", "اتباع غیرمجاز", "اتباع افغانستانی",
    "پناهندگان", "مهاجرین خارجی", "مهاجران خارجی", "کارت آمایش", "کارت هوشمند اتباع",
    "دفاتر کفالت", "کفالت اتباع", "سرشماری اتباع",
]

# عبارات منفی برای حذف فوری مقالات آموزشی، سرگرمی و اخبار غیرکافی‌نتی (بدون مصرف AI)
EXCLUDE_TITLE_KEYWORDS = [
    "نحوه شارژ", "تست و بررسی", "نقد و بررسی", "مقایسه خودرو", "اینفوگرافی",
    "گالری تصاویر", "کارشناسی خودرو", "بادوام ترین", "پرفروش ترین", "معرفی خودرو",
    "قیمت روز خودرو", "جدول قیمت خودرو", "جشنواره", "همایش", "سمینار",
    "لیگ برتر فوتبال", "نقل و انتقالات فوتبال", "تمدید قرارداد بازیکن", "نتیجه بازی",
    "اکران فیلم", "گیشه سینما", "نقد فیلم",
]

# عبارات عمومی منوها و دکمه‌ها که نباید به عنوان آگهی استخراج شوند (در حالت نرمال‌شده)
GENERIC_NAV_TITLES = {
    "استخدام همدان", "استخدام استان همدان", "استخدام های همدان", "اگهی استخدام همدان",
    "استخدامی های همدان", "مشاهده همه", "ثبت اگهی", "ثبت اگهی استخدام",
    "اخبار استخدامی", "استخدام سراسر کشور", "استخدام امروز", "استخدام دولتی",
    "استخدام بانک ها", "استخدام بخش خصوصی", "استخدام استان ها", "درج اگهی",
    "ورود کارجو", "ورود کارفرما", "ساخت رزومه", "جستجوی شغل", "مشاهده بیشتر",
}

# بخش‌های آدرس URL که مربوط به منو و صفحات غیرآگهی هستند
EXCLUDED_URL_FRAGMENTS = (
    "/tag/", "/category/", "/author/", "/page/", "/login", "/register",
    "/panel", "/cart", "/checkout", "/about", "/contact", "/faq",
    "/privacy", "/terms", "/rss", "/feed", "?s=", "wp-content", "wp-admin",
)

# نشانه‌های شغلی و استخدامی برای تشخیص دقیق آگهی‌ها در اسکرپر صفحات استانی همدان
HAMEDAN_JOB_MARKERS = (
    "استخدام", "دعوت به همکاری", "همکاری", "آزمون", "فراخوان", "جذب",
    "حسابدار", "فروشنده", "بازاریاب", "کارشناس", "منشی", "اداری",
    "انباردار", "راننده", "نگهبان", "اپراتور", "مهندس", "تکنسین",
    "کارگر", "کارمند", "پشتیبان", "صندوقدار", "برنامه نویس", "طراح",
    "همدان", "ملایر", "نهاوند", "تویسرکان", "اسدآباد", "کبودرآهنگ", "رزن", "فامنین",
)

# ۵. کلمات کلیدی مستقیم و تخصصی (تمام کلیدواژه‌های قبلی حفظ شده + سامانه‌های اختصاصی ۲۴ حوزه)
TARGET_KEYWORDS = [
    # ۱. استخدامی‌های عمومی، دولتی، بانکی و بخش خصوصی (سراسری، دورکاری و همدان)
    "استخدام", "استخدامی", "استخدامیها", "آزمون استخدامی", "جذب نیرو",
    "فراخوان استخدام", "دفترچه استخدام", "آگهی استخدام", "کارت ورود به جلسه",
    "اعلام نتایج آزمون", "تامین اجتماعی", "استخدام بانک", "جذب هیئت علمی",
    "استخدام آموزش و پرورش", "آزمون آموزش و پرورش", "استخدام شرکت", "دعوت به همکاری",

    # ۲. استخدامی نیروهای نظامی و انتظامی
    "استخدام ارتش", "استخدام سپاه", "استخدام نیروی انتظامی", "استخدام فراجا",
    "استخدام وزارت دفاع", "استخدام نظامی", "استخدام انتظامی", "استخدام مرزبانی",
    "دانشگاه افسری", "آزمون افسری", "درجه داری",

    # ۳. ثبت‌نام و فروش انواع خودروهای داخلی و خارجی (سواری، وانت، پیکاپ، ون، کامیون، کامیونت و کشنده)
    "ثبت نام خودرو", "ثبت‌نام خودرو", "فروش فوق العاده خودرو", "فروش فوق‌العاده خودرو",
    "پیش فروش خودرو", "پیش‌فروش خودرو", "سامانه یکپارچه خودرو", "خودروهای وارداتی",
    "خودرو وارداتی", "ثبت نام خودرو خارجی", "فروش خودرو خارجی",
    "ثبت نام خودرو برقی", "فروش خودرو برقی", "واردات خودرو برقی",
    "خودروهای فرسوده", "اسقاط خودرو", "طرح جایگزینی", "سامانه نوسازی ناوگان",
    "بخشنامه فروش", "شرایط فروش", "آغاز فروش", "تمدید فروش", "طرح فروش",
    "فروش فوری", "فروش نقدی", "فروش اقساطی", "فروش اعتباری",
    "قرعه کشی خودرو", "قرعه‌کشی خودرو", "قرعه کشی بهمن موتور",
    "قرعه کشی ایران خودرو", "قرعه کشی سایپا",
    "حساب وکالتی", "طرح جوانی جمعیت", "طرح مادران", "خودرو جانبازان", "وارداتی جانبازان",
    "ثبت نام ایران خودرو", "ثبت نام سایپا", "فروش ایران خودرو", "فروش سایپا",
    "فروش پارس خودرو", "ثبت نام پارس خودرو", "فروش بهمن موتور", "ثبت نام بهمن موتور",
    "فروش مدیران خودرو", "ثبت نام مدیران خودرو", "فروش کرمان موتور", "ثبت نام کرمان موتور",
    "فردا موتور", "آرین موتور", "آرین پارس موتور", "ماموت خودرو", "لاماری", "فونیکس",
    "ام وی ام", "تیگارد", "معین خودرو", "نیلان خودرو", "اکستریم",
    # خودروهای سنگین و تجاری (کامیون، کامیونت، کشنده، وانت، پیکاپ، ون، دیزل)
    "ثبت نام کامیون", "فروش کامیون", "ثبت نام کامیونت", "فروش کامیونت",
    "ثبت نام کشنده", "فروش کشنده", "خودرو سنگین", "خودروی سنگین",
    "خودرو تجاری", "خودروی تجاری", "ثبت نام وانت", "فروش وانت",
    "ثبت نام پیکاپ", "فروش پیکاپ", "ثبت نام ون", "فروش ون",
    "زامیاد", "سایپا دیزل", "ایران خودرو دیزل", "بهمن دیزل",
    "ماموت دیزل", "سیبا موتور", "آریا دیزل", "کاریزان خودرو", "پیلسان",

    # ۴. خدمات خودرویی، حمل‌ونقل، کارت سوخت، خلافی، بیمه و تعویض پلاک
    "کارت سوخت", "سهمیه بنزین", "سهمیه سوخت", "نوبت دهی تعویض پلاک", "نوبت‌دهی تعویض پلاک",
    "تعویض پلاک", "خلافی خودرو", "پرداخت خلافی", "جریمه رانندگی",
    "عوارض آزادراهی", "مالیات نقل و انتقال", "بیمه شخص ثالث", "بخشش جریمه بیمه",
    "بخشودگی جریمه", "سامانه سخا", "کارت هوشمند رانندگان", "پلاک موتور", "سامانه باربرگ",

    # ۵. انواع وام، تسهیلات و خدمات بانکی آنلاین
    "وام", "وامها", "تسهیلات", "قرض الحسنه", "قرض‌الحسنه", "وام ازدواج",
    "وام فرزندآوری", "وام ودیعه", "وام مسکن", "وام بازنشستگان", "وام دانشجویی",
    "تسهیلات اصناف", "تسهیلات کشاورزی", "تسهیلات کشاورزان", "فیش حقوقی",
    "چک صیادی", "سامانه صیاد", "سفته الکترونیک", "برات الکترونیک", "اعتبارسنجی", "رتبه اعتباری",
    "املاک و اسکان", "کد پستی", "تاییدیه کد پستی", "گواهی کد پستی", "افتتاح حساب",

    # ۶. یارانه، کالابرگ، دهک‌بندی و سهام عدالت (استثنای مجاز حتی بدون اقدام الکترونیکی)
    "یارانه", "یارانه نقدی", "یارانه معیشتی", "کالابرگ", "کالابرگ الکترونیکی",
    "اعتبار کالابرگ", "شارژ کالابرگ", "دهک", "دهک بندی", "حمایت معیشتی",
    "واریز یارانه", "اعتراض به دهک", "سامانه حمایت", "بسته معیشتی", "سبد کالا",
    "کارت رفاهی", "سهام عدالت", "سود سهام عدالت", "جاماندگان سهام عدالت",
    "ثبت نام یارانه", "ثبت‌نام یارانه",

    # ۷. دانشگاه‌ها، مدارس، کنکور، تمام مقاطع تحصیلی، ترمیم معدل و آزمون‌ها
    "کنکور", "ثبت نام کنکور", "نتایج کنکور", "سازمان سنجش",
    "ثبت نام دانشگاه", "ثبت‌نام دانشگاه", "دانشگاه سراسری", "دانشگاه آزاد",
    "پیام نور", "علمی کاربردی", "فنی و حرفه ای", "فنی و حرفه‌ای", "دانشگاه ملی مهارت",
    "دانشگاه فرهنگیان", "آزمون فرهنگیان", "دانشگاه شاهد",
    "کاردانی", "کاردانی پیوسته", "کاردانی ناپیوسته", "کاردانی به کارشناسی",
    "کارشناسی پیوسته", "کارشناسی ناپیوسته", "کارشناسی ارشد", "کنکور ارشد", "ثبت نام ارشد",
    "آزمون دکتری", "کنکور دکتری", "ثبت نام دکتری", "دکتری تخصصی",
    "پذیرش بدون آزمون", "ثبت نام بدون کنکور", "سوابق تحصیلی", "استعداد درخشان",
    "ترمیم معدل", "ترمیم نمره", "سابقه تحصیلی", "ایجاد سابقه تحصیلی",
    "امتحان نهایی", "امتحانات نهایی", "مای مدیو", "کارت آزمون",
    "ثبت نام کتاب درسی", "سفارش کتاب درسی", "سرویس مدارس", "هدایت تحصیلی",
    "انتخاب رشته", "تکمیل ظرفیت", "تاییدیه تحصیلی", "صندوق رفاه دانشجویان",
    "نقل و انتقالات دانشجویی", "میهمانی دانشگاه",
    "ثبت نام مدارس", "سمپاد", "تیزهوشان", "نمونه دولتی",
    "آزمون وکالت", "آزمون قضاوت", "آزمون سردفتری", "آزمون دفتریاری",
    "آزمون نظام مهندسی", "آزمون کارشناس رسمی", "ارشد بهداشت", "علوم پزشکی",

    # ۸. نظام وظیفه، گذرنامه و خدمات الکترونیک انتظامی
    "نظام وظیفه", "سربازی", "دفترچه اعزام", "امریه", "معافیت تحصیلی",
    "معافیت پزشکی", "کسری خدمت", "خروج از کشور", "گذرنامه", "پاسپورت", "گذرنامه زیارتی",
    "گواهینامه رانندگی", "سوء پیشینه", "سوءپیشینه", "پلیس +10", "پلیس +۱۰", "احراز هویت",

    # ۹. سامانه‌های تخصصی ۲۴ حوزه و ثبت‌نام‌های الکترونیکی عمومی و اصناف خاص
    "ابلاغیه قضایی", "ابلاغیه الکترونیکی", "سامانه ثنا", "ثبت نام ثنا", "ثبت‌نام ثنا",
    "سامانه عدل ایران", "عدل ایران", "پنجره ملی خدمات دولت", "دولت هوشمند",
    "سازمان ثبت احوال", "تعویض شناسنامه", "کارت ملی هوشمند", "تعویض کارت ملی",
    "سامانه سجام", "ثبت نام سجام", "ثبت‌نام سجام",
    "سامانه مودیان", "اظهارنامه مالیاتی", "سامانه خودنویس", "سامانه کاتب", "کد رهگیری اجاره",
    "درگاه ملی مجوزها", "درگاه ملی مجوز", "پروانه کسب", "جواز کسب", "کارت بازرگانی",
    "سامانه جامع تجارت", "سامانه بهین یاب", "سامانه روابط کار", "بیمه بیکاری",
    "بیمه تامین اجتماعی", "بیمه رانندگان", "بیمه کشاورزان", "بیمه روستاییان",
    "بیمه قالیبافان", "بیمه سلامت", "بیمه تکمیلی", "نسخه الکترونیک", "کارت بهداشت",
    "نهضت ملی مسکن", "ثبت نام مسکن", "واگذاری زمین", "ثبت نام زمین", "سند تک برگ",
    "سامانه بازارگاه", "کود یارانه ای", "نهاده دامی", "سوخت کشاورزی",
    "ثبت نام پنل خورشیدی", "پنل خورشیدی", "نیروگاه خورشیدی", "اپلیکیشن برق من", "برق من",
    "ثبت نام حج", "ثبت نام عمره", "ثبت نام عتبات", "سامانه سماح",
    "صندوق اعتباری هنر", "کارت هنر", "بن کتاب", "کارت خبرنگاری", "بیمه ورزشی",
    "ارز مسافرتی", "ارز دانشجویی", "کارت مرزنشینی", "ثبت سفارش کالا",
    "ثبت نام فیبر نوری", "سامانه همتا", "رجیستری", "ترابرد", "ثبت نام سیم کارت", "ثبت‌نام سیم‌کارت",
    "سامانه 124", "سامانه 137", "سامانه 135", "سامانه 195", "طرح ترافیک",
    # عبارات عام اقدام الکترونیکی (شکار هر خدمت جدید برای هر قشر و شغل)
    "ثبت نام آنلاین", "ثبت‌نام آنلاین", "ثبت نام اینترنتی", "ثبت‌نام اینترنتی",
    "ثبت نام الکترونیکی", "ثبت‌نام الکترونیکی", "ثبت نام در سامانه", "ثبت‌نام در سامانه",
    "تمدید در سامانه", "اصلاح در سامانه", "ثبت درخواست در سامانه", "ثبت اطلاعات در سامانه",
    "بارگذاری مدارک", "تکمیل اطلاعات در سامانه", "سامانه ثبت نام", "سامانه ثبت‌نام",
    "ورود به سامانه", "نوبت دهی اینترنتی", "نوبت‌دهی اینترنتی", "استعلام اینترنتی",
    "تمدید مهلت ثبت نام", "تمدید مهلت ثبت‌نام",
]

# موتور ترکیبی ۲۴ حوزه «مرکز دسترسی سریع | کافی‌نت آراد» (فقط در صورت همراهی با فعل/اقدام کافی‌نتی فعال می‌شوند)
BROAD_24_DOMAIN_MARKERS = [
    # ۱ و ۲ و ۳: دولت، قضایی، هویت و ثبت احوال
    "خدمات عمومی", "دولت الکترونیک", "پنجره ملی", "ثبت اسناد", "اسناد رسمی", "ثبت شرکت",
    "قضایی", "دفاتر خدمات قضایی", "دادخواست", "شکواییه", "سردفتری",
    "ثبت احوال", "شناسنامه", "کارت ملی", "گواهی تجرد", "تغییر نام",
    # ۴ و ۵: پلیس، نظام وظیفه، خودرو و حمل‌ونقل
    "پلیس", "فراجا", "مشمولان", "مشمولین", "موتورسیکلت", "تاکسی", "تاکسیرانی",
    "حمل و نقل", "رانندگان", "معاینه فنی", "پلاک خودرو", "گازوئیل", "بلیت قطار", "بلیت هواپیما",
    # ۶ و ۷ و ۸: مالیات، اصناف، اشتغال
    "مالیات", "مالیاتی", "مودیان", "دارایی", "بورس", "کد بورسی", "مالیات بر ارزش افزوده",
    "اصناف", "صنفی", "کسبه", "اتاق اصناف", "اتحادیه", "مجوز کسب و کار", "پروانه فعالیت",
    "اشتغال", "کاریابی", "کارآفرینی", "تعاونی", "اداره کار", "بازنشستگان", "کارگران",
    # ۹ و ۱۰: حمایت، بانک و تسهیلات
    "کمیته امداد", "بهزیستی", "معلولان", "معلولین", "مددجویان", "مستمری بگیران",
    "بانک", "بانکی", "حساب بانکی", "کارت بانکی", "ضامن",
    # ۱۱ و ۱۲: بیمه، سلامت و درمان
    "بیمه", "بیمه ای", "بیماران خاص", "بیماران صعب العلاج", "نظام پزشکی", "پرستاری", "پزشکان", "دارویی",
    # ۱۳ و ۱۴: مدارس و دانشگاه
    "مدارس", "مدرسه", "دانش آموزان", "دانش آموز", "کتاب درسی", "دانشجویان", "دانشجو", "خوابگاه دانشجویی", "معلمان",
    # ۱۵: مسکن و املاک
    "مسکن", "املاک", "مستاجران", "مستاجر", "موجر", "اجاره نامه", "سند مالکیت", "بافت فرسوده", "زمین دولتی",
    # ۱۶: کشاورزی و دامپزشکی
    "کشاورزی", "کشاورزان", "کشاورز", "جهاد کشاورزی", "دامپزشکی", "دامداران", "دامدار",
    "مرغداران", "باغداران", "کود", "بذر", "تراکتور", "ادوات کشاورزی", "پروانه چاه", "گندمکاران", "پهنه بندی",
    # ۱۷: آب و برق و گاز
    "آب و فاضلاب", "توزیع برق", "شرکت برق", "شرکت گاز", "انشعاب آب", "انشعاب برق", "انشعاب گاز",
    "کنتور", "قبض برق", "قبض گاز", "قبض آب", "تغییر تعرفه", "پاداش صرفه جویی",
    # ۱۸: پست و سفر
    "پست", "پستی", "زیارت", "زیارتی", "حج", "عمره", "عتبات", "اربعین", "ویزا", "عوارض خروج",
    # ۱۹: گمرک و تجارت
    "گمرک", "گمرکی", "تجارت", "تجار", "بازرگانی", "صادرات", "واردات", "ثبت سفارش",
    "تخصیص ارز", "مرزنشینان", "انبارها",
    # ۲۰ و ۲۱: ورزش، جوانان، فرهنگی و رسانه
    "ورزش و جوانان", "ورزشکاران", "مربیان", "دوره مربیگری", "دوره داوری", "سازمان های مردم نهاد", "سمن ها",
    "هنرمندان", "رسانه", "خبرنگاران", "مطبوعات", "ناشران", "نمایشگاه کتاب", "مجوز نشر", "یارانه کتاب",
    # ۲۲، ۲۳ و ۲۴: ارتباطات، خدمات شهری، شکایت و خدمات آنلاین
    "اپراتور", "همراه اول", "ایرانسل", "رایتل", "مخابرات", "اینترنت ثابت", "فیبر نوری",
    "شهرداری", "خدمات شهری", "پروانه ساخت", "عوارض شهرداری", "عوارض نوسازی",
    "تعزیرات", "سازمان حمایت", "ثبت شکایت", "خدمات الکترونیک", "خدمات آنلاین", "امضای دیجیتال",
]

# فعل‌ها و نشانه‌های «اقدام الکترونیکی / کافی‌نتی» برای جفت شدن با ۲۴ حوزه بالا
CAFE_NET_ACTION_WORDS = [
    "ثبت نام", "ثبت‌نام", "تمدید", "اصلاح", "ویرایش", "درخواست", "استعلام",
    "نوبت دهی", "نوبت‌دهی", "بارگذاری", "تکمیل اطلاعات", "احراز هویت",
    "دریافت کارت", "صدور کارت", "تعویض کارت", "صدور مجوز", "اخذ مجوز", "تمدید مجوز",
    "سامانه", "درگاه", "فراخوان", "کد رهگیری", "بخشودگی", "بخشش جریمه",
    "ثبت شکایت", "پرداخت آنلاین", "پرداخت اینترنتی", "ثبت اطلاعات", "بروزرسانی", "به‌روزرسانی",
    "ثبت سفارش", "ثبت درخواست", "کارت هوشمند", "آزمون", "دفترچه",
    "انتخاب رشته", "تکمیل ظرفیت", "اعلام نتایج", "وام", "تسهیلات", "سهمیه",
]

MILITARY_ORGS = [
    "ارتش", "سپاه", "فراجا", "نیروی انتظامی", "وزارت دفاع",
    "مرزبانی", "پلیس آگاهی", "پلیس راهور", "نیروهای مسلح", "بسیج", "عقیدتی سیاسی",
]
MILITARY_ACTION_WORDS = [
    "استخدام", "استخدامی", "جذب", "فراخوان", "آزمون", "گزینش",
    "دفترچه", "دانشگاه افسری", "افسری", "درجه داری", "امریه",
    "سربازی", "سرباز", "مشمولان", "مشمولین", "کسری خدمت", "معافیت", "اعزام",
]

# کلمات عمومی و خنثی (نرمال‌سازی خودکار پس از تعریف normalize_persian اعمال می‌شود)
PERSIAN_STOPWORDS = {
    "از", "در", "به", "با", "برای", "که", "این", "آن", "را", "شد", "می", "شود",
    "است", "بود", "تا", "بر", "و", "یا", "های", "ها", "اعلام", "خبر", "داد",
    "گزارش", "جدید", "امروز", "فردا", "جزئیات", "شرایط", "نحوه", "نحوهی",
    "تمام", "کلیه", "مهم", "فوری", "اطلاعیه", "بخشنامه", "طرح", "سامانه",
    "ثبت", "نام", "ثبت‌نام", "آغاز", "زمان", "مهلت", "مربوط", "درباره", "خصوص",
    "استخدام", "استخدامی", "آزمون", "حال", "انتظار", "دریافت", "کارت", "نتایج",
    "شرکت", "سازمان", "وزارت", "بانک", "اداره", "موسسه", "ایران", "کشور",
    "سراسری", "متقاضیان", "بخوانند", "لینک", "ویژه", "فراخوان", "جذب", "نیرو",
    "مرحله", "دوره", "سال", "ماه", "روز"
}

# کلمات کلیدی آپدیت/تمدید (برای اینکه تمدید مهلت یا اعلام نتایج یک آزمون قبلی به اشتباه تکراری رد نشود)
UPDATE_EXCEPTION_KEYWORDS = [
    "تمدید", "اعلام نتایج", "نتایج نهایی", "دریافت کارت",
    "کارت ورود به جلسه", "اصلاحیه", "تغییر زمان", "تکمیل ظرفیت",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "fa-IR,fa;q=0.9,en-US;q=0.8,en;q=0.7",
}

# نشست HTTP مشترک برای سرعت و پایداری بیشتر هنگام دریافت اخبار
HTTP_SESSION = requests.Session()
HTTP_SESSION.headers.update(HEADERS)


def send_admin_alert(alert_key, message_text):
    """ارسال پیام هشدار اضطراری به چت خصوصی ادمین (با مکانیزم ضداسپم ساعتی)"""
    if not ENABLE_ADMIN_ALERTS or not ADMIN_CHAT_ID:
        return
    now = time.time()
    if now - LAST_ALERTS.get(alert_key, 0) < ALERT_COOLDOWN_SECONDS:
        return
    LAST_ALERTS[alert_key] = now
    payload = {
        "chat_id": ADMIN_CHAT_ID,
        "text": f"⚠️ هشدار سیستم ربات @arad2026_net:\n\n{message_text}",
    }
    try:
        requests.post(f"{RUBIKA_BASE_URL}/sendMessage", json=payload, timeout=15)
    except Exception:
        pass


def canonicalize_url(url):
    """استانداردسازی لینک (حذف پارامترهای ردیابی و اسلش اضافه) برای جلوگیری قطعی از تکرار لینک"""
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


# مجموعه نرمال‌شده کلمات خنثی (رفع کامل باگ حروف با کلاه مثل «آزمون» و نیم‌فاصله)
NORMALIZED_STOPWORDS = {
    normalize_persian(w) for w in PERSIAN_STOPWORDS if normalize_persian(w)
}


def has_exact_phrase(padded_text, phrase):
    """بررسی وجود دقیق یک کلمه یا عبارت با مرز کلمه"""
    norm_phrase = normalize_persian(phrase)
    if not norm_phrase:
        return False
    return f" {norm_phrase} " in padded_text


def has_excluded_content(title, summary, source_type):
    """حذف فوری اخبار اتباع خارجی (در تمام منابع) و مطالب غیرکافی‌نتی (بدون مصرف AI)"""
    padded_combined = f" {normalize_persian(f'{title} {summary}')} "
    for kw in EXCLUDED_FOREIGN_NATIONAL_KEYWORDS:
        if has_exact_phrase(padded_combined, kw):
            return "foreign", kw

    if source_type == "rss":
        padded_title = f" {normalize_persian(title)} "
        for kw in EXCLUDE_TITLE_KEYWORDS:
            if has_exact_phrase(padded_title, kw):
                return "excluded", kw

    return None, ""


def is_other_province_only(title, source_type="rss"):
    """لایه اول فیلتر جغرافیایی روی تیتر (بدون مصرف AI): رد کردن اخبار مختص استان‌های غیر از همدان"""
    padded_title = f" {normalize_persian(title)} "

    # ۱. اگر نام همدان یا شهرهای آن در تیتر است (چه تنها و چه در لیست چند استان)، همیشه مجاز است
    for loc in HAMEDAN_LOCATIONS:
        if has_exact_phrase(padded_title, loc):
            return False, ""

    # ۲. اگر تیتر صراحتاً سراسری، دورکاری یا مربوط به نهادها/خودروسازان کشوری است، مجاز است
    for kw in NATIONWIDE_KEYWORDS:
        if has_exact_phrase(padded_title, kw):
            return False, ""

    # ۳. بررسی هوشمند کلمه «فارس» (جلوگیری از تداخل با خبرگزاری فارس)
    if "خبرگزاری فارس" not in padded_title and has_exact_phrase(padded_title, "فارس"):
        return True, "فارس"

    # ۴. بررسی لیست استان‌ها و شهرهای غیر از همدان
    for other_loc in OTHER_PROVINCES_AND_CITIES:
        if has_exact_phrase(padded_title, other_loc):
            return True, other_loc

    # ۵. برای صفحات ویژه همدان، اجازه عبور تا مرحله بررسی متن کامل (جهت کشف سایدبار سایر استان‌ها)
    if source_type == "hamedan_recruitment":
        return False, ""

    # ۶. برای فید عمومی سایت‌های استخدامی: اگر نام همدان نبود، باید نشانه سراسری/دورکاری/چنداستانی/ملی داشته باشد
    if source_type == "recruitment_general":
        has_national_marker = any(
            has_exact_phrase(padded_title, m) for m in NATIONAL_RECRUITMENT_MARKERS
        )
        if not has_national_marker:
            return True, "آگهی خصوصی خارج از همدان"

    return False, ""


def is_full_text_other_province_only(title, full_text):
    """فیلتر قطعی جغرافیایی و شرط «بومی» روی متن کامل صفحه خبر (بدون مصرف AI)"""
    padded_full = f" {normalize_persian(f'{title} {full_text}')} "

    # ۱. اگر نام استان همدان یا شهرهای آن در متن اصلی خبر وجود دارد (چه اختصاصی همدان و چه چنداستانی شامل همدان) -> مجاز
    has_hamedan = any(has_exact_phrase(padded_full, loc) for loc in HAMEDAN_LOCATIONS)
    if has_hamedan:
        return False, ""

    # ۲. وقتی نام همدان در متن نیست، تشخیص صریح شرط «بومی استان/شهر دیگر» (مثل «بومی قم»، «بومی تهران» و...)
    for other_loc in OTHER_PROVINCES_AND_CITIES:
        if other_loc == "استان فارس":
            continue
        if has_exact_phrase(padded_full, f"بومی {other_loc}"):
            return True, f"شرط بومی {other_loc}"

    # ۳. اگر نام همدان در متن نیست، بررسی کنیم آیا خبر صراحتاً کشوری، دورکاری یا سراسری است یا خیر
    has_strong_nationwide = any(
        has_exact_phrase(padded_full, kw) for kw in STRONG_NATIONWIDE_FULLTEXT_MARKERS
    )
    if has_strong_nationwide:
        return False, ""

    # ۴. اگر نه نام همدان در متن بود و نه نشانه قطعی کشوری، وجود نام استان/شهر/شهرک صنعتی دیگر باعث رد می‌شود
    for other_loc in OTHER_PROVINCES_AND_CITIES:
        if other_loc == "استان فارس":
            continue
        if has_exact_phrase(padded_full, other_loc):
            return True, f"محل خدمت خارج از همدان ({other_loc})"

    return False, ""


def extract_core_tokens(title):
    """استخراج نام‌های اختصاصی و اعداد مهم یک تیتر برای سنجش شباهت بین خبرگزاری‌ها"""
    norm = normalize_persian(title)
    words = norm.split()
    tokens = [w for w in words if len(w) >= 2 and w not in NORMALIZED_STOPWORDS]
    return list(dict.fromkeys(tokens))


def is_similar_to_published_news(new_title, published_items):
    """لایه دوم ضدتکرار: مقایسه منحصراً با پست‌های واقعی منتشرشده در کانال (با استثنای تمدید/آپدیت جدید)"""
    new_tokens = set(extract_core_tokens(new_title))
    if len(new_tokens) < 2:
        return False, ""

    padded_new = f" {normalize_persian(new_title)} "
    new_numbers = {t for t in new_tokens if t.isdigit()}

    for item in published_items[-180:]:
        old_title = item.get("title", "")
        old_tokens = set(extract_core_tokens(old_title))
        if len(old_tokens) < 2:
            continue

        common = new_tokens.intersection(old_tokens)
        smaller_len = min(len(new_tokens), len(old_tokens))
        overlap_ratio = len(common) / smaller_len if smaller_len > 0 else 0

        is_match = (overlap_ratio >= 0.65 and len(common) >= 2) or (
            bool(new_numbers.intersection({t for t in old_tokens if t.isdigit()}))
            and len(common) >= 2
            and overlap_ratio >= 0.50
        )

        if is_match:
            padded_old = f" {normalize_persian(old_title)} "
            is_new_update = any(
                has_exact_phrase(padded_new, upd) and not has_exact_phrase(padded_old, upd)
                for upd in UPDATE_EXCEPTION_KEYWORDS
            )
            if is_new_update:
                continue
            return True, old_title

    return False, ""


def load_posted_history():
    """خواندن تاریخچه با تفکیک دقیق «موارد دیده‌شده» از «پست‌های واقعی منتشرشده»"""
    if not os.path.exists(HISTORY_FILE):
        return {"seen_links": [], "seen_titles": [], "published_items": []}
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            seen_links = data.get("seen_links") or data.get("links", [])
            seen_titles = data.get("seen_titles") or data.get("titles", [])
            published_items = data.get("published_items")

            if published_items is None:
                old_items = data.get("items", [])
                if old_items:
                    published_items = old_items[-50:]
                else:
                    published_items = [
                        {
                            "title": t,
                            "source": "آرشیو قبلی",
                            "tokens": extract_core_tokens(t),
                            "time": "",
                        }
                        for t in seen_titles[-50:]
                    ]

            return {
                "seen_links": seen_links,
                "seen_titles": seen_titles,
                "published_items": published_items,
            }
    except Exception:
        return {"seen_links": [], "seen_titles": [], "published_items": []}


def save_posted_history(history):
    """ذخیره‌سازی ایمن و ضدقفل تاریخچه (رفع کامل خطای WinError 5 در ویندوز و سازگار با لینوکس)"""
    history["seen_links"] = history["seen_links"][-3000:]
    history["seen_titles"] = history["seen_titles"][-3000:]
    history["published_items"] = history["published_items"][-300:]

    parent_dir = os.path.dirname(HISTORY_FILE)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    json_payload = json.dumps(history, ensure_ascii=False, indent=2)
    tmp_file = f"{HISTORY_FILE}.tmp"

    for _ in range(5):
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(json_payload)
            os.replace(tmp_file, HISTORY_FILE)
            return
        except PermissionError:
            time.sleep(0.15)
        except Exception:
            break

    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            f.write(json_payload)
    except Exception as e:
        print(f"   ⚠️ هشدار در ذخیره فایل تاریخچه: {e}")
    finally:
        if os.path.exists(tmp_file):
            try:
                os.remove(tmp_file)
            except Exception:
                pass


def register_seen(history, seen_links, seen_titles, link, title):
    """ثبت موارد ردشده صرفاً در لیست دیده‌شده‌ها (بدون آلوده کردن حافظه پست‌های منتشرشده)"""
    canon_link = canonicalize_url(link)
    if canon_link and canon_link not in seen_links:
        history["seen_links"].append(canon_link)
        seen_links.add(canon_link)
    if title and title not in seen_titles:
        history["seen_titles"].append(title)
        seen_titles.add(title)
    save_posted_history(history)


def register_published(history, seen_links, seen_titles, link, title, source_name):
    """ثبت پست‌های واقعی منتشرشده در هر دو حافظه دیده‌شده‌ها و حافظه ضدتکرار کانال"""
    canon_link = canonicalize_url(link)
    if canon_link and canon_link not in seen_links:
        history["seen_links"].append(canon_link)
        seen_links.add(canon_link)
    if title and title not in seen_titles:
        history["seen_titles"].append(title)
        seen_titles.add(title)
    history["published_items"].append(
        {
            "title": title,
            "source": source_name,
            "tokens": extract_core_tokens(title),
            "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    )
    save_posted_history(history)


def clean_html_text(raw_html):
    """حذف کدهای اضافه HTML و مرتب‌سازی فاصله‌ها"""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator=" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def find_matched_keywords(title, summary, source_type="rss"):
    """تطبیق موضوعی دقیق + موتور ترکیبی ۲۴ حوزه کافی‌نت آراد مشروط به اقدام الکترونیکی"""
    padded_text = f" {normalize_persian(f'{title} {summary}')} "
    matched = []

    # ۱. تطبیق با کلیدواژه‌های تخصصی و مستقیم (شامل استثنای یارانه، کالابرگ و سهام عدالت)
    for kw in TARGET_KEYWORDS:
        if has_exact_phrase(padded_text, kw):
            matched.append(kw)

    # ۲. فیلتر ترکیبی اخبار استخدامی و نظام وظیفه نیروهای مسلح
    found_org = next((org for org in MILITARY_ORGS if has_exact_phrase(padded_text, org)), None)
    if found_org:
        found_action = next(
            (act for act in MILITARY_ACTION_WORDS if has_exact_phrase(padded_text, act)),
            None,
        )
        if found_action:
            matched.append(f"{found_org} ({found_action})")

    # ۳. موتور ترکیبی ۲۴ حوزه کافی‌نت آراد: فقط اگر نام حوزه با یک «اقدام الکترونیکی/کافی‌نتی» همراه باشد
    if not matched and source_type == "rss":
        found_domain = next(
            (dom for dom in BROAD_24_DOMAIN_MARKERS if has_exact_phrase(padded_text, dom)),
            None,
        )
        if found_domain:
            found_cafe_action = next(
                (act for act in CAFE_NET_ACTION_WORDS if has_exact_phrase(padded_text, act)),
                None,
            )
            if found_cafe_action:
                matched.append(f"{found_domain} ({found_cafe_action})")

    if not matched and source_type == "hamedan_recruitment" and len(title) >= 10:
        matched.append("آگهی استخدامی همدان")
    elif not matched and source_type == "recruitment_general" and len(title) >= 16:
        matched.append("آگهی استخدامی")

    return list(dict.fromkeys(matched))


def extract_web_entries_from_soup(soup, web_url, base_domain, source_type):
    """استخراج دومرحله‌ای لینک‌های واقعی آگهی از بدنه اصلی صفحه وب (با حذف سایدبار و ویجت‌های جانبی)"""
    for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
        tag.decompose()

    for widget in soup.select(".sidebar, #sidebar, .widget, .widgets, .related-posts, .side-bar"):
        widget.decompose()

    clean_web_url = canonicalize_url(web_url)
    min_len = 10 if source_type == "hamedan_recruitment" else 18
    general_job_markers = ("استخدام", "دعوت به همکاری", "همکاری", "آزمون", "فراخوان", "جذب")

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
            if any(frag in lower_href for frag in EXCLUDED_URL_FRAGMENTS):
                continue

            txt = re.sub(r"\s+", " ", a_tag.get_text(" ", strip=True)).strip()
            norm_txt = normalize_persian(txt)

            if len(txt) < min_len or len(txt) > 180 or norm_txt in GENERIC_NAV_TITLES:
                continue

            if norm_txt.startswith(("استخدام استان", "استخدام های ", "اگهی های ", "صفحه ", "مشاهده ")):
                continue

            if source_type == "hamedan_recruitment":
                has_job_id = bool(re.search(r"/\d{4,}", href))
                has_marker = any(m in txt for m in HAMEDAN_JOB_MARKERS)
                in_article_header = bool(a_tag.find_parent(["article", "h2", "h3", "h4"]))
                if has_marker or has_job_id or in_article_header:
                    seen_urls.add(clean_href)
                    entries.append({"title": txt, "summary": txt, "link": href})
            else:
                if any(m in txt for m in general_job_markers):
                    seen_urls.add(clean_href)
                    entries.append({"title": txt, "summary": txt, "link": href})

            if len(entries) >= 20:
                break

    priority_tags = soup.select(
        "article a[href], main a[href], h2 a[href], h3 a[href], h4 a[href], .entry-title a[href]"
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
            resp = HTTP_SESSION.get(feed_url, timeout=15)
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
                        entries.append({"title": title, "summary": summary, "link": link})
                if entries:
                    return entries, f"RSS ({len(entries)} مورد)"
        except Exception as e:
            last_status = str(e)[:60]
            continue

    for web_url in source.get("fallback_webs", []):
        try:
            resp = HTTP_SESSION.get(web_url, timeout=15)
            last_status = resp.status_code
            if resp.status_code != 200:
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


def fetch_full_article_text(url, fallback_summary):
    """باز کردن صفحه اصلی خبر و استخراج متن کامل بدنه اصلی (بدون سایدبار و ویجت‌های مزاحم)"""
    if not url:
        return fallback_summary
    try:
        response = HTTP_SESSION.get(url, timeout=15)
        if response.status_code != 200:
            return fallback_summary

        soup = BeautifulSoup(response.content, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "aside"]):
            tag.decompose()
        for widget in soup.select(".sidebar, #sidebar, .widget, .widgets, .related-posts, .side-bar"):
            widget.decompose()

        paragraphs = []
        for p in soup.find_all(["p", "li"]):
            txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            if (
                len(txt) >= 35
                and "کلیه حقوق" not in txt
                and "بازنشر" not in txt
                and "انتهای پیام" not in txt
            ):
                paragraphs.append(txt)

        unique_paragraphs = list(dict.fromkeys(paragraphs))
        full_text = "\n".join(unique_paragraphs)

        if len(full_text) > len(fallback_summary):
            return full_text[:2800]
        return fallback_summary
    except Exception:
        return fallback_summary


def generate_channel_post(title, article_text, published_titles):
    """ارسال خبر به گپ‌جی‌پی‌تی با قانون طلایی اقدام کافی‌نتی روی ۲۴ حوزه + استثنای یارانه/کالابرگ/سهام عدالت"""
    headers = {
        "Authorization": f"Bearer {GAPGPT_API_KEY}",
        "Content-Type": "application/json",
    }

    recent_list_str = (
        "\n".join(f"- {t}" for t in published_titles[-50:])
        or "هنوز پستی در کانال منتشر نشده است."
    )

    prompt = f"""
تو ادمین فوق‌العاده دقیق و سخت‌گیر یک «کانال تخصصی جذب مشتری کافی‌نت» (کافی‌نت آراد در استان همدان) هستی.
توجه حیاتی: ما یک کانال خبری معمولی نیستیم! هدف ما انتشار اخباری است که **باعث مراجعه حضوری یا غیرحضوری مشتری به کافی‌نت آراد** شود.

۲۴ حوزه خدمات کافی‌نت آراد عبارت‌اند از:
(۱) دولت و خدمات عمومی، (۲) قضایی و حقوقی (الکترونیکی)، (۳) هویت و ثبت احوال، (۴) پلیس و نظام وظیفه، (۵) خودرو و حمل‌ونقل (انواع سواری، وانت، کامیون، کامیونت و کشنده داخلی و خارجی)، (۶) مالیات و امور مالی، (۷) مجوز و اصناف، (۸) اشتغال و استخدام (دولتی، نظامی و خصوصی)، (۹) یارانه و حمایت، (۱۰) بانک و تسهیلات، (۱۱) بیمه و درمان، (۱۲) سلامت و درمان، (۱۳) آموزش و مدارس (از جمله ترمیم معدل و کتاب درسی)، (۱۴) آموزش و دانشگاه (کاردانی، کارشناسی، ارشد، دکتری، کنکور و بدون کنکور)، (۱۵) مسکن و املاک، (۱۶) کشاورزی و دامپزشکی، (۱۷) آب و برق و گاز، (۱۸) پست و سفر (حج، عمره، عتبات، سماح، کد پستی)، (۱۹) گمرک و تجارت، (۲۰) ورزش و جوانان، (۲۱) فرهنگی و رسانه، (۲۲) ارتباطات و اپراتورها، (۲۳) خدمات شهری و شکایت، (۲۴) خدمات آنلاین و عمومی.

قبل از نوشتن هر پستی، این ۴ فیلتر را با دقت مطلق اجرا کن:

مرحله ۱ — بررسی تکراری نبودن موضوع (چه از یک منبع و چه از دو منبع مختلف):
لیست ۵۰ تیتر واقعی اخیری که قبلاً در کانال ما منتشر شده‌اند را ببین:
{recent_list_str}

اگر خبر جدید زیر در اصل درباره **همان رویداد، همان بخشنامه یا همان اطلاعیه‌ای** است که قبلاً در لیست بالا منتشر شده (حتی با تیتر متفاوت یا از خبرگزاری دیگر):
- فقط و فقط کلمه DUPLICATE را بنویس و هیچ متن دیگری تولید نکن.
- استثنا: اگر خبر جدید حاوی یک **تغییر یا آپدیت قطعی و جدید** نسبت به خبر قبلی است (مثل «تمدید مهلت ثبت‌نام»، «اعلام نتایج»، «شروع دریافت کارت» یا «اصلاحیه جدید»)، آن را تکراری در نظر نگیر و با تیتر «اطلاعیه تکمیلی / آپدیت» منتشر کن.

مرحله ۲ — ممنوعیت مطلق اخبار اتباع خارجی:
اگر مخاطب اصلی این خبر، خدمات حقوقی، ثبت‌نام، آموزش، کارت آمایش، دفاتر کفالت یا اطلاعیه زیر **«اتباع خارجی / مهاجرین / پناهندگان»** هستند (حتی اگر کلمه «ثنا»، «ثبت‌نام» یا «بانک» در آن ذکر شده باشد):
- فقط و فقط کلمه SKIP_FOREIGN را بنویس و هیچ متن دیگری تولید نکن.

مرحله ۳ — فیلتر جغرافیایی دقیق (سراسری/دورکاری یا شامل استان همدان مجاز است):
1. حتماً **محل کارخانه، محل خدمت، لیست استان‌های مورد نیاز و شرط «بومی بودن»** را در متن کامل زیر به دقت بخوان.
2. چه برای استخدام‌های **دولتی** و چه **شرکت‌های خصوصی** و چه خدمات محلی:
   - اگر **سراسری (کل کشور / بدون محدودیت استانی)** یا **دورکاری** است ⬅️ مجاز است.
   - اگر **مختص استان همدان یا شهرستان‌های آن** (همدان، ملایر، نهاوند، تویسرکان، اسدآباد، کبودرآهنگ، بهار، رزن، فامنین، درگزین، لالجین، قهاوند) است ⬅️ مجاز است.
   - اگر **مختص چند استان خاص است و نام استان همدان در لیست آن‌ها وجود دارد** ⬅️ مجاز است.
   - اگر **مختص یک یا چند استان/شهر خاص است و نام استان همدان در آن‌ها نیست** (مثلاً فقط قم، فقط تهران، یا فقط اصفهان و یزد بدون همدان) ⬅️ **حتماً کلمه SKIP_LOCAL را بنویس.**
3. تمام اخبار ثبت‌نام و فروش خودروهای داخلی و خارجی (سواری، کامیون، کامیونت، کشنده و وانت)، دانشگاه‌ها و مدارس و ترمیم معدل، یارانه، کالابرگ، سهام عدالت و سامانه‌های ملی ۲۴ حوزه **ذاتاً سراسری هستند**؛ حتی اگر در متن خبر نام دفتر مرکزی تهران یا نمایندگی‌ها ذکر شده باشد، هرگز آن‌ها را با `SKIP_LOCAL` رد نکن.

مرحله ۴ — قانون طلایی و بسیار مهم: «شرط ختم شدن به اقدام الکترونیکی / کافی‌نتی» + «تنها استثنای مجاز»:
این مرحله حیاتی‌ترین فیلتر ربات ماست:

الف) **تنها استثنای مجاز (یارانه، کالابرگ و سهام عدالت):**
- اگر خبر یک اطلاعیه رسمی و معتبر درباره **یارانه، کالابرگ یا سهام عدالت** است (مثل زمان واریز، شارژ اعتبار، مبلغ، سود سهام عدالت، دهک‌بندی یا مصوبه رسمی)، **نیازی نیست که حتماً به یک اقدام الکترونیکی کافی‌نتی ختم شود** ⬅️ آن را منتشر کن (البته اگر صرفاً تیتر زرد بدون اطلاعیه واقعی یا تحلیل تورمی کلی بود SKIP کن).

ب) **قانون اجباری برای تمام ۲۳ حوزه دیگر (برای هر قشر و هر شغلی که باشد):**
- مهم نیست مخاطب خبر چه قشر یا شغلی است (کشاورز، راننده، هنرمند، خبرنگار، ورزشکار، مغازه‌دار، تاجر، دانش‌آموز، دانشجو، بیمار، مستأجر، کارگر، بازنشسته یا عموم مردم).
- از خودت این سؤال قاطع را بپرس:
  **«آیا این خبر به یک اقدام الکترونیکی و کافی‌نتی مشخص ختم می‌شود — یعنی آیا مردم یا آن قشر خاص باید برای انجام یک کار آنلاین مثل ثبت‌نام، تمدید، اصلاح/ویرایش اطلاعات، ثبت درخواست، استعلام، نوبت‌دهی، بارگذاری مدارک، دریافت کارت/مجوز/کد رهگیری، پرداخت/بخشودگی آنلاین یا ثبت شکایت در یک سامانه، به کافی‌نت مراجعه کنند؟»**
- اگر پاسخ **بله** است (شامل تمام استخدامی‌های معتبر، تمام طرح‌های فروش و ثبت‌نام خودروهای سواری/کامیون/کامیونت/وانت، تمام ثبت‌نام‌ها/انتخاب رشته/نتایج/ترمیم معدل مدارس و دانشگاه‌ها، بخشودگی جریمه بیمه و هر ثبت‌نام/تمدید/اصلاح/درخواست الکترونیکی در ۲۴ حوزه بالا) ⬅️ برو به مرحله ۵ و منتشرش کن.
- اگر پاسخ **خیر** است — یعنی خبر فقط یک خبر عادی، گزارش آماری، سخنرانی مسئولین، قطعی آب/برق، حادثه، نتیجه ورزشی، معرفی فیلم، خبر عمومی قوه قضائیه، مشاوره حضوری، همایش/جشنواره، تست و مقایسه خودرو یا تحلیل اقتصادی است و **هیچ اقدام الکترونیکی و کافی‌نتی خاصی ندارد** ⬅️ **حتماً و بدون تردید فقط کلمه SKIP را بنویس.**

مرحله ۵ — نگارش پست حرفه‌ای، مشتری‌محور و بدون ذکر منبع (فقط اگر خبر از هر ۴ مرحله بالا عبور کرد):
1. خط اول (بسیار مهم): **هرگز خط اول را با هشتگ (#) شروع نکن!** در خط اول یک تیتر کامل، گویا و دقیق همراه با ایموجی مرتبط بنویس که **نام دقیق طرح، آزمون، سامانه، سازمان، شرکت یا خودرو** و **اقدام/وضعیت فعلی** (مثلاً: آغاز ثبت‌نام، تمدید مهلت، اصلاح اطلاعات، شرایط فروش، زمان واریز، دریافت کارت یا اعلام نتایج) را صراحتاً مشخص کند.
2. خط دوم: موضوع خبر را تشخیص بده و دقیقاً یکی از این هشتگ‌ها را قرار بده (اگر خبر اختصاصی استان همدان است، هشتگ #اخبار_همدان را هم در کنار هشتگ موضوعی اضافه کن):
   #استخدامی | #استخدام_نظامی_انتظامی | #ثبت_نام_خودرو | #خدمات_خودرو_و_پلاک | #وام_و_خدمات_بانکی | #یارانه_و_کالابرگ | #دانشگاه_و_آزمون | #مدارس_و_آموزش | #نظام_وظیفه_و_انتظامی | #خدمات_الکترونیک_و_ثنا | #بیمه_و_درمان | #مالیات_و_اصناف | #مسکن_و_املاک | #کشاورزی_و_دامپزشکی | #آب_برق_گاز | #پست_سفر_و_زیارت | #گمرک_و_تجارت | #فرهنگی_ورزشی_و_رسانه | #خدمات_شهری_و_عمومی
3. اولین خط بدنه پست (بولت‌پوینت اول): همیشه با علامت 🔹 **موضوع دقیق، مشمولان (عموم مردم یا قشر/صنف خاص) و اقدام الکترونیکی مشخصی که باید انجام شود** (مثلاً ثبت‌نام، تمدید، اصلاح، درخواست، دریافت کارت، یا برای استثنای یارانه/کالابرگ/سهام عدالت جزئیات دقیق واریز) را کاملاً شفاف بنویس.
4. سایر خطوط بدنه پست: تمام جزئیات عملی و کلیدی مثل شرایط، مهلت زمانی، تاریخ‌های دقیق، مبالغ، مدارک لازم و نام سامانه رسمی (در صورتی که در متن خبر وجود دارد) را به‌صورت بولت‌پوینت (با علامت 🔹) بنویس.
5. وفاداری کامل به متن: هیچ عدد، تاریخ، مبلغ یا شرطی را از خودت حدس نزن و اضافه نکن؛ فقط بر اساس اطلاعات موجود در متن زیر بنویس.
6. ممنوعیت مطلق درج منبع و لینک خبری: هرگز نام خبرگزاری، نام سایت منتشرکننده خبر (مانند ایران استخدام، ای استخدام، ایسنا، مهر، اقتصادآنلاین، تجارت‌نیوز، پدال و...)، عباراتی مثل «به گزارش...» یا «منبع:...» و هیچ لینک سایت خبری را در پست ننویس.
7. لحن نگارش: رسمی، محترمانه، روان و کاربردی برای مراجعین کافی‌نت باشد. در انتهای متن نیز آدرس، شماره تماس یا آیدی کانال ننویس (فوتر اختصاصی کافی‌نت آراد به‌صورت خودکار در پایین پست اضافه می‌شود).

تیتر خبر: {title}
متن کامل خبر:
{article_text}
"""

    for model_name in MODELS_TO_TRY:
        payload = {
            "model": model_name,
            "messages": [
                {
                    "role": "system",
                    "content": "تو یک سردبیر فوق‌العاده دقیق و ادمین کانال تخصصی کافی‌نت آراد در استان همدان هستی. فقط اخباری از ۲۴ حوزه خدماتی را منتشر می‌کنی که به یک اقدام الکترونیکی و کافی‌نتی مشخص (ثبت‌نام، تمدید، اصلاح، درخواست، استعلام و...) برای جذب مشتری ختم شوند؛ تنها استثنا اخبار معتبر یارانه، کالابرگ و سهام عدالت است. اخبار عمومی بدون اقدام کافی‌نتی، اخبار اتباع خارجی، اخبار سایر استان‌ها بدون همدان و اخبار تکراری را قاطعانه رد می‌کنی و هرگز نام یا لینک منبع خبر را نمی‌نویسی.",
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.2,
            "max_tokens": 800,
        }

        try:
            response = requests.post(GAPGPT_URL, headers=headers, json=payload, timeout=35)
            if response.status_code == 200:
                data = response.json()
                ai_output = data["choices"][0]["message"]["content"].strip()
                upper_out = ai_output.upper()

                if upper_out == "DUPLICATE" or upper_out.startswith("DUPLICATE"):
                    return "DUPLICATE"
                if upper_out == "SKIP_FOREIGN" or upper_out.startswith("SKIP_FOREIGN"):
                    return "SKIP_FOREIGN"
                if upper_out == "SKIP_LOCAL" or upper_out.startswith("SKIP_LOCAL"):
                    return "SKIP_LOCAL"
                if upper_out == "SKIP" or upper_out.startswith("SKIP"):
                    return "SKIP"

                # پاک‌سازی احتیاطی در صورت درج ناخواسته خط منبع توسط هوش مصنوعی
                cleaned_lines = [
                    line for line in ai_output.splitlines()
                    if not re.match(r"^\s*(📰\s*)?منبع\s*[:：]", line.strip())
                ]
                ai_output = "\n".join(cleaned_lines).strip()

                footer_block = f"\n\n{CAFENET_FOOTER}" if CAFENET_FOOTER.strip() else ""
                final_post = (
                    f"{ai_output}"
                    f"{footer_block}\n\n"
                    f"🆔 @arad2026_net"
                )
                return final_post
            else:
                print(f"   ⚠️ خطا از مدل {model_name} (کد {response.status_code}): {response.text}")
                if response.status_code in (401, 402, 403, 429):
                    send_admin_alert(
                        "gapgpt_auth_or_quota",
                        f"خطای سرویس هوش مصنوعی گپ‌جی‌پی‌تی (کد {response.status_code}).\n"
                        f"لطفاً اعتبار کیف پول API یا وضعیت کلید را در پنل گپ‌جی‌پی‌تی بررسی کنید.",
                    )
        except Exception as e:
            print(f"   ⚠️ خطا در ارتباط با گپ‌جی‌پی‌تی ({model_name}): {e}")

    return None


def send_to_rubika(text):
    """ارسال پست نهایی به کانال روبیکا"""
    payload = {
        "chat_id": RUBIKA_CHANNEL_ID,
        "text": text,
    }
    try:
        response = requests.post(f"{RUBIKA_BASE_URL}/sendMessage", json=payload, timeout=20)
        if response.status_code == 200:
            res_json = response.json()
            if res_json.get("status") == "OK":
                return True
        err_msg = f"کد {response.status_code} - {response.text[:200]}"
        print(f"   ❌ خطا در ارسال به روبیکا: {err_msg}")
        send_admin_alert("rubika_send_error", f"خطا در انتشار پست در کانال:\n{err_msg}")
        return False
    except Exception as e:
        print(f"   ❌ خطای شبکه‌ای هنگام ارسال به روبیکا: {e}")
        return False


def run_single_cycle():
    """اجرای یک دور کامل بررسی منابع با گزارش آماری دقیق و بهینه‌سازی حداکثری مصرف API"""
    print("\n" + "=" * 72)
    print(f"🕒 شروع دور جدید بررسی اخبار و آگهی‌ها در ساعت: {time.strftime('%H:%M:%S')}")
    print("=" * 72)

    history = load_posted_history()
    seen_links = {canonicalize_url(l) for l in history["seen_links"]}
    seen_titles = set(history["seen_titles"])
    published_titles = [item.get("title", "") for item in history["published_items"]]

    stats = {
        "published": 0,
        "ai_calls": 0,
        "filtered_local_free": 0,
        "filtered_foreign_free": 0,
        "filtered_dup_free": 0,
        "filtered_excluded_free": 0,
    }

    for source in SOURCES:
        if stats["published"] >= MAX_POSTS_PER_RUN:
            print(f"\n⏸️ سقف انتشار این نوبت ({MAX_POSTS_PER_RUN} پست) پر شد. بقیه موارد در دور بعدی بررسی می‌شوند.")
            break

        source_name = source["name"]
        source_type = source.get("type", "rss")
        print(f"📡 بررسی منبع: {source_name} ...", end=" ")

        try:
            entries, status_note = fetch_entries_from_source(source)
            print(f"[{status_note}]")
        except Exception as e:
            print(f"[خطای غیرمنتظره: {str(e)[:60]}]")
            continue

        if not entries:
            continue

        published_from_this_source = 0

        for entry in entries:
            if stats["published"] >= MAX_POSTS_PER_RUN:
                break
            if published_from_this_source >= MAX_POSTS_PER_SOURCE:
                break

            title = entry["title"]
            summary = entry["summary"]
            link = entry["link"]
            canon_link = canonicalize_url(link)

            # لایه ۱: رد فوری لینک استانداردشده یا تیتر قبلاً بررسی‌شده
            if canon_link in seen_links or title in seen_titles:
                continue

            # لایه ۲: رد فوری اخبار اتباع خارجی و مطالب غیرکافی‌نتی (بدون مصرف AI)
            excl_type, excl_kw = has_excluded_content(title, summary, source_type)
            if excl_type == "foreign":
                print(f"\n🚫 خبر مرتبط با اتباع ({excl_kw}) رد شد [صفر مصرف AI]: {title}")
                stats["filtered_foreign_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue
            if excl_type == "excluded":
                stats["filtered_excluded_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            # لایه ۳: تطبیق موضوعی دقیق + موتور ترکیبی ۲۴ حوزه مشروط به اقدام الکترونیکی
            matched_kws = find_matched_keywords(title, summary, source_type)
            if not matched_kws:
                continue

            # لایه ۴: فیلتر جغرافیایی سریع روی تیتر (بدون مصرف AI)
            is_other_loc, detected_loc = is_other_province_only(title, source_type)
            if is_other_loc:
                print(f"\n📍 خارج از محدوده ({detected_loc}) رد شد [صفر مصرف AI]: {title}")
                stats["filtered_local_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            # لایه ۵: فیلتر ضدتکرار ریاضی منحصراً در برابر پست‌های واقعی منتشرشده (بدون مصرف AI)
            is_dup, similar_old_title = is_similar_to_published_news(title, history["published_items"])
            if is_dup:
                print(f"\n🔁 خبر تکراری با پست قبلی کانال رد شد [صفر مصرف AI]:")
                print(f"   • تیتر جدید ({source_name}): {title}")
                print(f"   • مشابه با پست منتشرشده: {similar_old_title}")
                stats["filtered_dup_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            print(f"\n🔎 مورد مرتبط جدید پیدا شد [{source_name}]: {title}")
            print(f"   🏷️ کلمات کلیدی: {', '.join(matched_kws[:6])}")
            print("   📄 در حال دریافت متن کامل از صفحه مرجع...")
            full_text = fetch_full_article_text(link, summary)

            # لایه ۶: بررسی قطعی شرط «بومی» و «مکان خدمت» روی متن کامل صفحه (بدون مصرف AI)
            is_full_other_loc, full_loc_reason = is_full_text_other_province_only(title, full_text)
            if is_full_other_loc:
                print(f"   📍 پس از بررسی متن کامل رد شد ({full_loc_reason}) [صفر مصرف AI].")
                stats["filtered_local_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            print("   🤖 در حال بررسی شرط اقدام الکترونیکی/کافی‌نتی، جغرافیایی و نگارش با گپ‌جی‌پی‌تی...")
            stats["ai_calls"] += 1
            final_post = generate_channel_post(
                title, full_text, published_titles
            )

            if final_post == "DUPLICATE":
                print("   🔁 هوش مصنوعی تشخیص داد این موضوع قبلاً در کانال منتشر شده است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "SKIP_FOREIGN":
                print("   🚫 هوش مصنوعی پس از خواندن متن کامل تشخیص داد این خبر مربوط به اتباع خارجی است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "SKIP_LOCAL":
                print("   📍 هوش مصنوعی پس از خواندن متن کامل تشخیص داد این خبر مختص استان دیگری است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "SKIP":
                print("   ⏭️ هوش مصنوعی تشخیص داد این خبر به اقدام الکترونیکی/کافی‌نتی ختم نمی‌شود (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post:
                print("   📤 در حال ارسال پست به کانال روبیکا...")
                if send_to_rubika(final_post):
                    print("   ✅ پست با موفقیت در کانال @arad2026_net منتشر شد!")
                    register_published(history, seen_links, seen_titles, link, title, source_name)
                    published_titles.append(title)
                    stats["published"] += 1
                    published_from_this_source += 1
                    time.sleep(5)

    print("\n" + "-" * 72)
    print(
        f"🏁 پایان این دور | منتشرشده: {stats['published']} | درخواست به AI: {stats['ai_calls']} | "
        f"ردشده رایگان (استانی: {stats['filtered_local_free']}، اتباع: {stats['filtered_foreign_free']}، "
        f"تکراری: {stats['filtered_dup_free']}، غیرکافی‌نتی: {stats['filtered_excluded_free']})"
    )


def main():
    if not all([RUBIKA_BOT_TOKEN, RUBIKA_CHANNEL_ID, GAPGPT_API_KEY]):
        print("❌ خطا: یکی از کلیدهای RUBIKA_BOT_TOKEN یا RUBIKA_CHANNEL_ID یا GAPGPT_API_KEY خالی است!")
        return

    print("🚀 نسخه کامل ۲۴ حوزه‌ای و آماده گیت‌هاب ربات کافی‌نت آراد (@arad2026_net) راه‌اندازی شد!")
    print(f"📚 تعداد منابع فعال: {len(SOURCES)} منبع (پوشش ۲۴ حوزه مشروط به اقدام الکترونیکی + استثنای یارانه/کالابرگ/سهام عدالت)")
    print(f"📝 وضعیت فوتر اختصاصی: {'خوانده‌شده از فایل .env' if _raw_footer else 'متن پیش‌فرض عمومی (در .env تنظیم نشده)'}")
    print(f"💾 مسیر فایل تاریخچه: {HISTORY_FILE}")
    print(f"🔔 سیستم هشدار اضطراری به چت خصوصی ادمین: {'فعال' if (ENABLE_ADMIN_ALERTS and ADMIN_CHAT_ID) else 'غیرفعال (در .env تنظیم نشده)'}")
    print(f"⏱️ بازه زمانی بررسی خودکار: هر {CHECK_INTERVAL_MINUTES} دقیقه یک‌بار")
    print("💡 برای متوقف کردن ربات در هر زمان، کلیدهای Ctrl + C را فشار دهید.")

    try:
        while True:
            try:
                run_single_cycle()
            except Exception as cycle_err:
                print(f"\n❌ خطای غیرمنتظره در چرخه اجرا: {cycle_err}")
                send_admin_alert("cycle_crash", f"خطای غیرمنتظره در یک چرخه ربات رخ داد (ربات همچنان فعال است):\n{cycle_err}")
            print(f"💤 در حال انتظار به مدت {CHECK_INTERVAL_MINUTES} دقیقه تا بررسی بعدی...")
            time.sleep(CHECK_INTERVAL_MINUTES * 60)
    except KeyboardInterrupt:
        print("\n🛑 ربات با دستور شما (Ctrl + C) به‌صورت ایمن متوقف شد.")


if __name__ == "__main__":
    main()