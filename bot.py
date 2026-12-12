import os
import sys
import re
import json
import time
from datetime import datetime
import requests
import config
from scraper import (
    MAX_NEWS_AGE_DAYS,
    JALALI_MONTH_NAMES,
    get_today_jalali_info,
    format_jalali_date,
    is_news_outdated,
    canonicalize_url,
    normalize_persian,
    fetch_entries_from_source,
    fetch_article_details,
)
from media_rubika import (
    send_admin_alert,
    collect_verified_circular_images,
    send_post_to_rubika,
)
from car_prices import (
    ENABLE_DAILY_CAR_PRICES,
    CAR_PRICE_POST_HOUR,
    CAR_PRICE_POST_MINUTE,
    generate_daily_car_price_post,
)

try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass

CAR_PRICE_DAILY_ATTEMPTS = {}
MAX_CAR_PRICE_ATTEMPTS_PER_DAY = 3

NORMALIZED_STOPWORDS = {
    normalize_persian(w) for w in config.PERSIAN_STOPWORDS if normalize_persian(w)
}

VALID_CHANNEL_HASHTAGS = [
    "#استخدامی",
    "#استخدام_نظامی_انتظامی",
    "#ثبت_نام_خودرو",
    "#خدمات_خودرو_و_پلاک",
    "#وام_و_خدمات_بانکی",
    "#یارانه_و_کالابرگ",
    "#دانشگاه_و_آزمون",
    "#مدارس_و_آموزش",
    "#نظام_وظیفه_و_انتظامی",
    "#خدمات_الکترونیک_و_ثنا",
    "#بیمه_و_درمان",
    "#مالیات_و_اصناف",
    "#مسکن_و_املاک",
    "#کشاورزی_و_دامپزشکی",
    "#آب_برق_گاز",
    "#پست_سفر_و_زیارت",
    "#گمرک_و_تجارت",
    "#فرهنگی_ورزشی_و_رسانه",
    "#خدمات_شهری_و_عمومی",
    "#اخبار_همدان",
]

# حروف ربط و اضافه‌ای که یک جمله کامل فارسی هرگز با آن‌ها به پایان نمی‌رسد (تشخیص قطعی بریدگی)
DANGLING_PERSIAN_END_WORDS = {
    "و", "یا", "از", "در", "به", "با", "بر", "تا", "که", "برای", "جهت",
    "بابت", "طی", "ضمن", "بدون", "مگر", "اما", "ولی", "چون", "زیرا", "اگر",
    "روی", "زیر", "بین", "نزد", "پیش", "پس", "همچون", "مانند",
}

COMMON_YEAR_NUMBERS = {"1399", "1400", "1401", "1402", "1403", "1404", "1405", "1406", "1407"}

# محدوده مجاز استان همدان: فقط شهر همدان (و عنوان کلی استان) + شهرستان اسدآباد
ALLOWED_HAMEDAN_LOCATIONS = (
    "همدان",
    "استان همدان",
    "شهر همدان",
    "شهرستان همدان",
    "اسدآباد",
    "اسداباد",
    "شهر اسدآباد",
    "شهر اسداباد",
    "شهرستان اسدآباد",
    "شهرستان اسداباد",
)

EXPLICIT_CORE_HAMEDAN_OR_ASADABAD = (
    "اسدآباد",
    "اسداباد",
    "شهر همدان",
    "شهرستان همدان",
    "مرکز استان همدان",
    "سراسر استان همدان",
    "کل استان همدان",
    "تمام شهرستان های استان همدان",
    "کلیه شهرستان های استان همدان",
)

# سایر شهرها و شهرستان‌های استان همدان که نباید در کانال منتشر شوند (واژه «بهار» تنها اضافه نشده تا فصل بهار رد نشود)
EXCLUDED_HAMEDAN_SUBCITIES = (
    "ملایر", "نهاوند", "تویسرکان", "رزن", "کبودرآهنگ", "کبودراهنگ",
    "فامنین", "درگزین", "قهاوند", "لالجین", "سامن", "ازندریان",
    "جوکار", "گیان", "برزول", "فیروزان", "شیرین سو", "شیرین‌سو",
    "دمق", "گل تپه", "گل‌تپه", "سرکان", "فرسفج", "زنگنه",
    "شهرستان بهار", "شهر بهار", "بهار همدان", "صالح آباد همدان", "مهاجران همدان",
    "مریانج", "جورقان",
)

EXPLICIT_TEHRAN_LOCAL_CUES = (
    "استان تهران",
    "شهر تهران",
    "شهرستان تهران",
    "شهرداری تهران",
    "استانداری تهران",
    "ساکنان تهران",
    "ساکنین تهران",
    "شهروندان تهرانی",
    "ویژه تهران",
    "مختص تهران",
    "فقط در تهران",
    "تنها در تهران",
    "طرح ترافیک تهران",
    "آلودگی هوای تهران",
    "مدارس تهران",
    "مدارس استان تهران",
    "دانشگاه های استان تهران",
    "محل کار تهران",
    "محل خدمت تهران",
    "بومی تهران",
    "محدوده تهران",
)

# -------------------------------------------------------------------------
# فیلتر سخت‌گیرانه رایگان (صفر مصرف AI): مسدودسازی اخبار نامرتبط با کافی‌نت
# -------------------------------------------------------------------------
STRICT_NON_CAFENET_TITLE_KEYWORDS = (
    # بورس، سهام و بازارهای کالا/ارز/طلا
    "شاخص بورس", "شاخص کل بورس", "بورس تهران", "فرابورس", "بازار سرمایه", "بازار سهام", "بورس کالا",
    "بازار پیاز", "قیمت پیاز", "قیمت سیب زمینی", "قیمت گوجه", "قیمت مرغ", "قیمت تخم مرغ",
    "بازار میوه", "میادین میوه", "قیمت برنج", "قیمت گوشت", "قیمت نان",
    "قیمت طلا", "قیمت سکه", "قیمت دلار", "نرخ دلار", "قیمت ارز", "نرخ ارز", "ارز دیجیتال", "بیت کوین", "تتر",
    # افتتاح، کلنگ‌زنی، پروژه‌های عمرانی و اورژانس
    "پایگاه اورژانس", "اورژانس همدان", "بهره برداری", "افتتاح شد", "افتتاح می شود", "کلنگ زنی",
    "احداث", "آسفالت", "تجهیز بیمارستان", "تخت بیمارستانی",
    # حوادث، آب‌وهوا، ورزش، فرهنگ، سیاست و پزشکی عمومی
    "تصادف", "واژگونی", "کشته و مصدوم", "مصدوم", "آتش سوزی", "زلزله", "سیل", "غرق شد",
    "هواشناسی", "بارش برف", "بارش باران", "یخ زدگی", "آلودگی هوا", "گرد و غبار",
    "تئاتر", "سینما", "جشنواره فیلم", "نمایشگاه", "موسیقی", "کنسرت",
    "فوتبال", "والیبال", "کشتی", "تکواندو", "پرسپولیس", "استقلال", "تیم ملی", "المپیک",
    "امام جمعه", "نماینده مجلس", "وزیر امور خارجه", "ترامپ", "اسرائیل", "غزه", "یمن", "اوکراین", "تجاوز علیه",
    "اضافه وزن", "داروهای چاقی", "آنفلوآنزا", "کرونا", "مادران باردار", "سرطان", "دیابت",
    "تورم", "نقدینگی", "رشد اقتصادی", "صادرات غیرنفتی", "کرایه تاکسی", "تاکسی های اینترنتی",
    "قتل", "سرقت", "دستگیری", "سارق", "مواد مخدر", "قاچاق سوخت",
    "گلایه", "انتقاد شدید", "درخواست نماینده", "هشدار اضافه‌وزن",
)

# اگر تیتری صراحتاً یکی از این عبارات اقدام کافی‌نتی را داشت، توسط لیست مسدود بالا رد نمی‌شود
# (مثلاً «استخدام تکنسین پایگاه اورژانس» یا «ثبت‌نام آزمون بورس» همچنان عبور می‌کند)
ACTION_OVERRIDE_KEYWORDS = (
    "استخدام", "استخدامی", "جذب نیرو", "جذب بهورز", "فراخوان جذب", "فراخوان استخدام",
    "دعوت به همکاری", "آزمون استخدامی", "آزمون سراسری", "آزمون ارشد", "آزمون کارشناسی", "آزمون دکتری", "آزمون نظام مهندسی", "آزمون وکالت", "آزمون زبان", "آزمون msrt", "آزمون تولیمو", "زمان برگزاری آزمون", "تاریخ برگزاری آزمون", "تغییر زمان آزمون", "تغییر زمان برگزاری", "تغییر تاریخ آزمون", "تعویق آزمون", "لغو آزمون", "امتحانات نهایی", "امتحانات دانشگاه", "کنکور", "سازمان سنجش", "ثبت نام", "ثبت‌نام", "اعلام نتایج", "نتایج آزمون",
    "کارت ورود به جلسه", "کارت آزمون", "منابع آزمون", "انتخاب واحد", "حذف و اضافه",
    "شرایط فروش", "فروش فوری", "پیش فروش", "فروش فوق العاده", "قرعه کشی خودرو", "برندگان ایران خودرو",
    "کالابرگ", "سود سهام عدالت", "اعتراض به دهک",
)

# کلیدواژه‌های قطعی منتهی به عمل کافی‌نتی (بدون نیاز به جفت‌شدن با کلمه دوم)
STRONG_CAFENET_ACTION_KEYWORDS = (
    # استخدام و جذب
    "استخدام", "استخدامی", "جذب نیرو", "جذب بهورز", "استخدام بهورز", "بهورز", "بهورزی",
    "فراخوان جذب", "فراخوان استخدام", "استخدام پیمانی", "استخدام قراردادی", "دعوت به همکاری",
    "آزمون استخدامی", "جهاد دانشگاهی", "مرکز آزمون جهاد دانشگاهی",
    # آزمون، نتایج، منابع و دانشگاه
    "اعلام نتایج", "نتایج آزمون", "نتایج اولیه", "نتایج نهایی", "کارنامه آزمون",
    "منابع آزمون", "مواد امتحانی", "دفترچه راهنما", "دفترچه آزمون",
    "کارت ورود به جلسه", "کارت آزمون", "زمان برگزاری آزمون", "تاریخ برگزاری آزمون", "زمان آزمون", "تغییر زمان آزمون", "تغییر زمان برگزاری", "تغییر تاریخ آزمون", "تعویق آزمون", "لغو آزمون", "تمدید مهلت ثبت نام", "تمدید ثبت نام", "آغاز ثبت نام", "شروع ثبت نام",
    "ثبت نام دانشگاه", "ثبت نام کنکور", "ثبت نام آزمون", "انتخاب رشته", "انتخاب واحد", "حذف و اضافه",
    "گزارش 428", "سیستم گلستان", "سامانه گلستان", "آموزشیار", "منادا", "سازمان سنجش",
    "ترمیم معدل", "کتاب درسی", "سمپاد", "نمونه دولتی", "آزمون وکالت", "آزمون تولیمو", "آزمون msrt",
    # خودرو (فروش و خدمات اینترنتی)
    "ثبت نام خودرو", "فروش خودرو", "شرایط فروش", "فروش فوری", "پیش فروش", "فروش فوق العاده",
    "حساب وکالتی", "برندگان ایران خودرو", "نتایج قرعه کشی", "خودرو وارداتی", "تعویض پلاک", "کارت سوخت",
    # وام، یارانه، کالابرگ، سهام عدالت و مسکن
    "وام ازدواج", "وام فرزنداوری", "وام فرزندآوری", "وام ودیعه", "ثبت نام وام", "تسهیلات قرض الحسنه",
    "نهضت ملی مسکن", "ثبت نام مسکن", "مسکن ملی",
    "کالابرگ", "یارانه نقدی", "واریز یارانه", "ثبت نام یارانه", "اعتراض به دهک", "دهک بندی",
    "سهام عدالت", "سود سهام عدالت", "سامانه سجام", "سجام",
    # بیمه، مالیات و خدمات الکترونیک دولت
    "بیمه تکمیلی", "بیمه سلامت", "بیمه تامین اجتماعی", "بخشودگی جرایم بیمه", "ثبت نام بیمه",
    "اظهارنامه مالیاتی", "مالیات مشاغل", "سامانه مودیان",
    "سامانه ثنا", "ابلاغیه قضایی", "سامانه سخا", "گذرنامه", "سماح", "ثبت نام حج", "حج تمتع", "عتبات",
    "نظام وظیفه", "اعزام به خدمت", "کد پستی", "کارت ملی هوشمند", "ثبت احوال",
)

# کلمات بیش‌ازحد عمومی که به تنهایی (بدون کلمه عمل کافی‌نتی) نباید باعث ارسال خبر به AI شوند
OVERBROAD_SINGLE_KEYWORDS = {
    "همدان", "اسداباد", "اسدآباد", "کشاورزی", "بازار", "بورس", "اورژانس", "بهداشت", "سلامت",
    "خودرو", "بانک", "مسکن", "بیمه", "دانشگاه", "مدرسه", "پلیس", "مالیات", "سفر", "پست",
    "حقوق", "بودجه", "یارانه", "اقتصاد", "تسهیلات", "وام", "معلمان", "کارمندان", "بازنشستگان",
    "ایران خودرو", "سایپا", "فونیکس", "بهمن موتور", "مدیران خودرو", "تامین اجتماعی", "پیام نور",
}

# کلمات عمل کافی‌نتی که باید در کنار کلمات عمومی بالا وجود داشته باشند تا خبر به AI برود
STRICT_ACTION_PAIR_WORDS = (
    "ثبت نام", "ثبت‌نام", "استخدام", "جذب", "فراخوان", "آزمون", "ازمون",
    "نتایج", "کارنامه", "کارت ورود", "کارت ازمون", "منابع ازمون", "دفترچه",
    "تمدید مهلت", "مهلت", "تغییر زمان", "تغییر تاریخ", "تعویق", "به تعویق", "زمان برگزاری", "تاریخ برگزاری", "سامانه", "درگاه", "استعلام", "نوبت دهی", "نوبت‌دهی",
    "شرایط فروش", "فروش فوری", "پیش فروش", "فروش فوق العاده", "وکالتی", "قرعه کشی", "برندگان",
    "واریز", "شارژ", "دهک", "اعتراض", "بخشودگی", "تکمیلی", "انتخاب واحد", "حذف و اضافه", "انتخاب رشته",
    "درخواست آنلاین", "الکترونیکی", "کد ملی", "احکام", "فیش حقوقی",
)

# امتیازدهی برای اولویت دادن به استخدام، نتایج، منابع آزمون، دانشگاه، خودرو و بیمه
HIGH_PRIORITY_ACTION_CUES = (
    "استخدام", "جذب", "فراخوان", "بهورز", "بهورزی", "دعوت به همکاری",
    "اعلام نتایج", "نتایج", "کارنامه", "منابع آزمون", "دفترچه", "کارت ورود به جلسه", "کارت آزمون",
    "ثبت نام", "ثبت‌نام", "تمدید مهلت", "انتخاب واحد", "حذف و اضافه", "انتخاب رشته",
    "بیمه تکمیلی", "بیمه سلامت", "بخشودگی جرایم",
    "ثبت نام خودرو", "فروش خودرو", "شرایط فروش", "فروش فوری", "پیش فروش", "فروش فوق العاده",
    "حساب وکالتی", "برندگان ایران خودرو", "نتایج قرعه کشی",
    "وام ازدواج", "وام فرزنداوری", "وام ودیعه", "نهضت ملی مسکن",
    "کالابرگ", "واریز یارانه", "سود سهام عدالت", "سجام", "ثنا", "سخا", "گذرنامه", "سماح",
)

MULTI_PROVINCE_RESTRICTION_CUES = (
    "استان های منتخب", "استانهای منتخب", "استان های خاص", "استانهای خاص",
    "برخی استان", "چند استان", "به صورت پایلوت", "بصورت پایلوت", "پایلوت در",
    "ازمایشی در", "فقط در استان", "تنها در استان", "مختص استان",
    "ویژه استان", "شامل استان های", "شامل استانهای", "در این استان ها", "در این استانها",
    "استان های زیر", "استانهای زیر", "فهرست استان های", "لیست استان های",
    "استان های شمالی", "استان های جنوبی", "استان های مرزی", "استان های غربی",
    "استان های شرقی", "استان های هدف", "تعدادی از استان",
)

PROVINCE_COUNT_REGEX = re.compile(
    r"\b(?:[2-9]|1[0-9]|2[0-5]|دو|سه|چهار|پنج|شش|هفت|هشت|نه|ده|یازده|دوازده|پانزده)\s+استان\b"
)

ALL_IRAN_ROLLOUT_MARKERS = (
    "سراسر کشور", "کل کشور", "تمام استان", "کلیه استان",
    "همه استان", "31 استان", "سی و یک استان", "سراسر ایران",
    "دانشگاه های علوم پزشکی کشور", "علوم پزشکی کشور",
)

NEUTRAL_GEO_PHRASES = (
    "خبرگزاری فارس",
    "خلیج فارس",
    "به وقت تهران",
    "ساعت رسمی تهران",
    "افق تهران",
    "بازار تهران",
    "بورس تهران",
    "تهران ایرنا",
    "تهران ایسنا",
    "تهران مهر",
    "تهران تسنیم",
    "تهران ایلنا",
    "تهران میزان",
    "تهران باشگاه خبرنگاران",
    "سیستم گلستان",
    "سامانه گلستان",
    "سایت گلستان",
    "پرتال گلستان",
    "پورتال گلستان",
    "درگاه گلستان",
    "سیستم جامع گلستان",
    "سامانه جامع گلستان",
    "اموزش گلستان",
    "آموزش گلستان",
    "گلستان پیام نور",
    "پیام نور و گلستان",
    "نرم افزار گلستان",
    "ورود به گلستان",
    "از طریق گلستان",
)

NEUTRAL_GEO_REGEXES = (
    re.compile(r"(?:سیستم|سامانه|سایت|پرتال|پورتال|درگاه)\s+(?:جامع\s+)?(?:اموزشی\s+)?گلستان"),
    re.compile(r"گلستان\s+(?:دانشگاه\s+)?پیام\s+نور"),
    re.compile(r"گزارش\s+\d+\s+(?:در\s+)?(?:سیستم\s+|سامانه\s+)?گلستان"),
    re.compile(r"\bتهران\s+(?:خبرگزاری\s+)?(?:ایرنا|ایسنا|مهر|تسنیم|فارس|ایلنا|میزان|خبرآنلاین|خبرانلاین|تجارت\s+نیوز|اقتصادآنلاین|اقتصادانلاین|باشگاه\s+خبرنگاران)\b"),
    re.compile(r"\b(?:به\s+گزارش|گزارش)\s+(?:خبرنگار\s+)?(?:\S+\s+){0,4}(?:ایرنا|ایسنا|مهر|تسنیم|فارس|ایلنا|باشگاه\s+خبرنگاران|خبرگزاری)\s+(?:از\s+)?تهران\b"),
)

# الگوی حذف پیشوندهای زرد و کلیشه‌ای از خط اول در صورت لغزش احتمالی مدل
CLICKBAIT_PREFIX_REGEX = re.compile(
    r"^([^\w\u0600-\u06FF]*)(?:خبر\s+(?:خوش|مهم|فوری|داغ|عالی|جدید)\s+(?:برای|به)\s+[^:؛/|\n]{2,45}|مژده\s+(?:به|برای)\s+[^:؛/|\n]{2,45}|سوپرایز\s+[^:؛/|\n]{2,45})\s*[:؛/|—\-]\s*"
)

UNAMBIGUOUS_MONTH_NUMS = {
    "فروردین": 1,
    "اردیبهشت": 2,
    "خرداد": 3,
    "مرداد": 5,
    "شهریور": 6,
    "ابان": 8,
    "اذر": 9,
    "بهمن": 11,
    "اسفند": 12,
}

AMBIGUOUS_MONTH_NUMS = {
    "تیر": 4,
    "مهر": 7,
    "دی": 10,
}

PAST_PERIOD_EXEMPT_WORDS = (
    "امتحان", "امتحانات", "نتایج", "اعلام نتایج", "کارنامه",
    "کارت ورود به جلسه", "کارت ازمون", "گزارش 428", "پاسخنامه", "اعتراض به نمره",
)

ACTIVE_DEADLINE_TITLE_WORDS = (
    "انتخاب واحد", "حذف و اضافه", "تمدید", "ثبت نام", "پذیرش",
    "شرایط فروش", "طرح فروش", "پیش فروش", "فروش فوری", "فروش ویژه",
    "واریز یارانه", "شارژ کالابرگ", "آغاز فروش", "اغاز فروش",
)


def get_economy_model_order():
    """اولویت دادن به gpt-4o-mini (ارزان‌تر و بدون توکن‌های پنهان Thinking) برای صرفه‌جویی شدید در هزینه API"""
    configured = list(getattr(config, "MODELS_TO_TRY", ["gpt-4o-mini", "gemini-2.5-flash"]))
    preferred = [m for m in configured if "gpt-4o-mini" in m.lower()]
    others = [m for m in configured if m not in preferred]
    return preferred + others if preferred else configured


def repair_post_hashtags(text):
    """ترمیم قطعی هشتگ‌های ناقص پیش از انتشار"""
    if not text:
        return text

    def replace_broken_tag(match):
        raw_tag = match.group(0).rstrip("_")
        if raw_tag in VALID_CHANNEL_HASHTAGS:
            return raw_tag
        for valid_tag in VALID_CHANNEL_HASHTAGS:
            if valid_tag.startswith(raw_tag) and len(raw_tag) >= 4:
                return valid_tag
        return raw_tag

    lines = text.splitlines()
    repaired_lines = []
    for line in lines:
        fixed_line = re.sub(r"#[\w\u0600-\u06FF_]+", replace_broken_tag, line)
        repaired_lines.append(fixed_line)

    return "\n".join(repaired_lines).strip()


def clean_clickbait_headline(text):
    """حذف پیشوندهای کلیشه‌ای و زرد مانند «خبر خوش برای...؛» از خط اول در صورت لغزش مدل"""
    if not text:
        return text
    lines = text.splitlines()
    for idx, ln in enumerate(lines):
        if ln.strip() and not ln.strip().startswith("#"):
            cleaned_first = CLICKBAIT_PREFIX_REGEX.sub(r"\1", ln.strip())
            if len(cleaned_first.strip()) >= 12:
                lines[idx] = cleaned_first.strip()
            break
    return "\n".join(lines).strip()


def clean_markdown_for_rubika(text):
    """پاک‌سازی کامل نشانه‌های خام Markdown (مانند ** و * و ##) که در روبیکا رندر نمی‌شوند"""
    if not text:
        return ""

    text = text.replace("**", "").replace("__", "")
    text = text.replace("```", "")

    cleaned_lines = []
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        line = re.sub(r"^\s*#{1,6}\s+", "", line)
        line = re.sub(r"^\s*[\*\-•]\s+", "▫️ ", line)

        if re.match(r"^\s*(📰\s*)?منبع\s*[:：]", line.strip()):
            continue

        line = re.sub(r"[ \t]{2,}", " ", line).strip()
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines)
    result = re.sub(r"\n{3,}", "\n\n", result).strip()
    return result


def is_truncated_output(ai_output, finish_reason=""):
    """تشخیص قطعی بریدگی وسط جمله"""
    if finish_reason == "length":
        return True, "برخورد به سقف توکن (finish_reason=length)"

    if not ai_output:
        return True, "خروجی خالی"

    non_empty_lines = [ln.strip() for ln in ai_output.splitlines() if ln.strip()]
    if not non_empty_lines:
        return True, "خروجی خالی"

    last_line = non_empty_lines[-1]

    if last_line.endswith((":", "：", "،", ",", "(", "«", "[", "-", "—", "/")):
        return True, f"پایان ناتمام با علامت «{last_line[-1]}»"

    words = last_line.split()
    if words:
        last_word_clean = re.sub(r"^[^\w\u0600-\u06FF]+|[^\w\u0600-\u06FF]+$", "", words[-1])
        if len(last_word_clean) == 1 and ("\u0600" <= last_word_clean <= "\u06FF"):
            return True, f"بریدگی روی تک‌حرف فارسی «{last_word_clean}»"
        if normalize_persian(last_word_clean) in DANGLING_PERSIAN_END_WORDS:
            return True, f"پایان ناتمام با کلمه ربط «{last_word_clean}»"

    return False, ""


def is_hollow_teaser_output(ai_output):
    """جلوگیری از انتشار پست‌های تیزر خالی (سازگار با سبک جدید خلاصه‌نویسی)"""
    if not ai_output:
        return True
    non_empty_lines = [ln.strip() for ln in ai_output.splitlines() if ln.strip()]
    body_lines = [ln for ln in non_empty_lines[1:] if not ln.startswith("#")]
    body_text = " ".join(body_lines).strip()
    if len(body_text) < 65:
        return True
    if len(body_lines) == 1 and any(
        phrase in body_text for phrase in ("در این گزارش", "در ادامه بخوانید", "متن کامل را بخوانید")
    ):
        return True
    return False


def extract_channel_headline(final_post):
    """استخراج تیتر واقعی خط اول پست ساخته‌شده توسط ربات برای تقویت ضدتکرار بین منابع"""
    if not final_post:
        return ""
    for ln in final_post.splitlines():
        cleaned = ln.strip()
        if cleaned and not cleaned.startswith("#"):
            cleaned = re.sub(r"^[^\w\u0600-\u06FF]+", "", cleaned).strip()
            return cleaned[:180]
    return ""


def format_published_entry_for_ai(item):
    """ترکیب تیتر منبع و تیتر واقعی منتشرشده در کانال برای ضدتکرار AI"""
    raw_t = (item.get("title") or "").strip()
    ch_t = (item.get("channel_headline") or "").strip()
    if ch_t and normalize_persian(ch_t) != normalize_persian(raw_t):
        return f"{raw_t} | کانال: {ch_t}"
    return raw_t


def has_exact_phrase(padded_text, phrase):
    norm_phrase = normalize_persian(phrase)
    if not norm_phrase:
        return False
    return f" {norm_phrase} " in padded_text


def _clean_text_for_geo_scan(text):
    """نرمال‌سازی متن و حذف عبارت‌های خنثی (مبدأ خبر «تهران- ایرنا»، سیستم گلستان، خبرگزاری فارس و...)"""
    norm = normalize_persian(text)
    for ph in NEUTRAL_GEO_PHRASES:
        norm = norm.replace(normalize_persian(ph), " ")
    for rx in NEUTRAL_GEO_REGEXES:
        norm = rx.sub(" ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return f" {norm} "


def _find_excluded_hamedan_subcities(padded_text):
    found = []
    for city in EXCLUDED_HAMEDAN_SUBCITIES:
        if has_exact_phrase(padded_text, city):
            if city not in found:
                found.append(city)
    return found


def _has_explicit_core_hamedan_or_asadabad(padded_text):
    return any(has_exact_phrase(padded_text, loc) for loc in EXPLICIT_CORE_HAMEDAN_OR_ASADABAD)


def _find_other_provinces_in_padded(padded_text):
    found = []
    seen_canonical = set()

    def _add_loc(loc_name):
        canon = normalize_persian(loc_name)
        if canon.startswith("استان "):
            canon = canon[len("استان "):].strip()
        if canon and canon not in seen_canonical:
            seen_canonical.add(canon)
            found.append(loc_name)

    if has_exact_phrase(padded_text, "فارس"):
        _add_loc("فارس")
    for other_loc in config.OTHER_PROVINCES_AND_CITIES:
        if has_exact_phrase(padded_text, other_loc):
            _add_loc(other_loc)
    return found


def _has_multi_province_restriction_cue(padded_text):
    if any(has_exact_phrase(padded_text, cue) for cue in MULTI_PROVINCE_RESTRICTION_CUES):
        return True
    if PROVINCE_COUNT_REGEX.search(padded_text):
        return True
    return False


def compute_action_priority_score(entry):
    """امتیازدهی برای اولویت دادن به خبرهای منتهی به عمل کافی‌نتی"""
    padded = f" {normalize_persian(entry.get('title', ''))} "
    score = 0
    for cue in HIGH_PRIORITY_ACTION_CUES:
        if has_exact_phrase(padded, cue):
            score += 20
    return score


def sort_entries_by_action_priority(entries):
    if not entries or len(entries) <= 1:
        return entries
    indexed = list(enumerate(entries))
    indexed.sort(key=lambda pair: (-compute_action_priority_score(pair[1]), pair[0]))
    return [pair[1] for pair in indexed]


def has_expired_date_in_title(title):
    """تشخیص سریع سال یا ماه منقضی‌شده در تیتر (صفر مصرف AI)"""
    today_info = get_today_jalali_info()
    cur_jy = today_info["jy"]
    cur_jm = today_info["jm"]
    cur_jd = today_info["jd"]

    norm_title = normalize_persian(title)
    padded_title = f" {norm_title} "

    years = [int(y) for y in re.findall(r"\b(139\d|140\d|141\d)\b", norm_title)]
    if years and max(years) < cur_jy:
        return True, f"سال گذشته ({max(years)})"

    if (cur_jy + 1) in years:
        return False, ""

    if any(has_exact_phrase(padded_title, w) for w in PAST_PERIOD_EXEMPT_WORDS):
        return False, ""

    mentioned_months = set()

    for m_name, m_num in UNAMBIGUOUS_MONTH_NUMS.items():
        if re.search(rf"(?:^|\s){m_name}(?:ماه)?(?:\s|$)", norm_title):
            mentioned_months.add(m_num)

    for m_name, m_num in AMBIGUOUS_MONTH_NUMS.items():
        calendar_context_pattern = (
            rf"(?:{m_name}\s*ماه|"
            rf"ماه\s+{m_name}|"
            rf"\b\d{{1,2}}\s+{m_name}\b|"
            rf"\b{m_name}\s+14\d{{2}}\b|"
            rf"(?:انتخاب واحد|حذف و اضافه|ثبت نام|پذیرش|تمدید|ترم|نیمسال|ورودی|فروش|یارانه|کالابرگ|آزمون|ازمون)\s+{m_name}\b)"
        )
        if re.search(calendar_context_pattern, norm_title):
            mentioned_months.add(m_num)

    if not mentioned_months:
        return False, ""

    max_month = max(mentioned_months)
    is_action_title = any(has_exact_phrase(padded_title, w) for w in ACTIVE_DEADLINE_TITLE_WORDS)
    if is_action_title:
        if max_month <= cur_jm - 2 or (max_month == cur_jm - 1 and cur_jd >= 5):
            return True, f"مربوط به ماه گذشته ({JALALI_MONTH_NAMES[max_month - 1]})"

    return False, ""


def has_excluded_content(title, summary, source_type):
    """فیلتر رایگان و سخت‌گیرانه (صفر مصرف AI) برای حذف اتباع، بورس، بازار پیاز/طلا، افتتاح اورژانس و اخبار غیرکافی‌نتی"""
    padded_combined = f" {normalize_persian(f'{title} {summary}')} "
    for kw in config.EXCLUDED_FOREIGN_NATIONAL_KEYWORDS:
        if has_exact_phrase(padded_combined, kw):
            return "foreign", kw

    padded_title = f" {normalize_persian(title)} "

    # اگر تیتر صراحتاً استخدام/ثبت‌نام/آزمون/اعلام نتایج داشت، به خاطر کلمات حاشیه‌ای مسدود نشود
    has_action_override = any(has_exact_phrase(padded_title, kw) for kw in ACTION_OVERRIDE_KEYWORDS)

    if source_type in ("rss", "university", "university_hamedan", "cafenet_news"):
        if not has_action_override:
            for kw in STRICT_NON_CAFENET_TITLE_KEYWORDS:
                if has_exact_phrase(padded_title, kw):
                    return "excluded", kw
            for kw in config.EXCLUDE_TITLE_KEYWORDS:
                if has_exact_phrase(padded_title, kw):
                    return "excluded", kw

    return None, ""


def find_matched_keywords(title, summary, source_type="rss"):
    """تطبیق سخت‌گیرانه کلیدواژه‌ها: عبور رایگان فقط برای خبرهای دارای نشانه واقعی «عمل کافی‌نتی» (کاهش شدید مصرف API)"""
    # در منابع اختصاصی استخدامی، خود آگهی شغلی ذاتاً مرتبط است
    if source_type == "hamedan_recruitment" and len(title) >= 10:
        return ["آگهی استخدامی همدان/اسدآباد"]
    if source_type == "national_recruitment" and len(title) >= 14:
        return ["استخدام دولتی و سازمانی سراسری"]
    if source_type == "recruitment_general" and len(title) >= 16:
        return ["آگهی استخدامی"]

    padded_title = f" {normalize_persian(title)} "
    padded_text = f" {normalize_persian(f'{title} {summary}')} "
    matched = []

    # ۱. کلیدواژه‌های قطعی و بی‌ابهام منتهی به عمل کافی‌نتی (در تیتر یا خلاصه)
    for kw in STRONG_CAFENET_ACTION_KEYWORDS:
        if has_exact_phrase(padded_text, kw):
            matched.append(kw)

    # ۲. کلیدواژه‌های نظامی همراه با کلمه عمل (استخدام/ثبت‌نام/آزمون)
    found_org = next((org for org in config.MILITARY_ORGS if has_exact_phrase(padded_text, org)), None)
    if found_org:
        found_action = next(
            (act for act in config.MILITARY_ACTION_WORDS if has_exact_phrase(padded_text, act)),
            None,
        )
        if found_action:
            matched.append(f"{found_org} ({found_action})")

    # ۳. کلیدواژه‌های config.TARGET_KEYWORDS (به شرط اینکه کلمه عام غیرعملی مثل «همدان» یا «بازار» نباشد؛ مگر همراه با کلمه عمل)
    has_action_pair = any(has_exact_phrase(padded_text, act) for act in STRICT_ACTION_PAIR_WORDS)
    for kw in config.TARGET_KEYWORDS:
        norm_kw = normalize_persian(kw)
        if not norm_kw:
            continue
        if norm_kw in OVERBROAD_SINGLE_KEYWORDS:
            if has_action_pair and has_exact_phrase(padded_title, kw):
                matched.append(f"{kw} (اقدام)")
        else:
            if has_exact_phrase(padded_title, kw):
                matched.append(kw)

    # ۴. ترکیب حوزه‌های ۲۴گانه + کلمه عمل صریح در تیتر (جلوگیری از ورود اخبار عمومی مثل «بازار پیاز» یا «پایگاه اورژانس»)
    if not matched and has_action_pair:
        found_domain = next(
            (dom for dom in config.BROAD_24_DOMAIN_MARKERS if has_exact_phrase(padded_title, dom)),
            None,
        )
        if found_domain:
            matched.append(f"{found_domain} (اقدام کافی‌نتی)")

    return list(dict.fromkeys(matched))


def is_other_province_only(title, source_type="rss"):
    """فیلتر سریع جغرافیایی تیتر: فقط سراسری، شهر همدان و اسدآباد مجازند؛ سایر شهرهای استان همدان و سایر استان‌ها مسدود می‌شوند"""
    padded_title = _clean_text_for_geo_scan(title)

    excluded_subcities = _find_excluded_hamedan_subcities(padded_title)
    has_all_iran = any(has_exact_phrase(padded_title, ph) for ph in ALL_IRAN_ROLLOUT_MARKERS)
    if excluded_subcities and not _has_explicit_core_hamedan_or_asadabad(padded_title) and not has_all_iran:
        return True, f"سایر شهرهای استان همدان به‌جز اسدآباد ({'، '.join(excluded_subcities[:3])})"

    for loc in ALLOWED_HAMEDAN_LOCATIONS:
        if has_exact_phrase(padded_title, loc):
            return False, ""

    other_locs = _find_other_provinces_in_padded(padded_title)
    has_restricted_cue = _has_multi_province_restriction_cue(padded_title)

    if len(other_locs) >= 2:
        return True, f"مختص چند استان غیر از همدان ({'، '.join(other_locs[:3])})"
    if other_locs and has_restricted_cue:
        return True, f"مختص استان‌های خاص بدون همدان ({'، '.join(other_locs[:3])})"

    for kw in config.NATIONWIDE_KEYWORDS:
        if has_exact_phrase(padded_title, kw):
            return False, ""

    if other_locs:
        return True, other_locs[0]

    if source_type in ("hamedan_recruitment", "university_hamedan", "national_recruitment"):
        return False, ""

    if source_type == "recruitment_general":
        has_national_marker = any(
            has_exact_phrase(padded_title, m) for m in config.NATIONAL_RECRUITMENT_MARKERS
        )
        if not has_national_marker:
            return True, "آگهی خصوصی خارج از شهر همدان و اسدآباد"

    return False, ""


def is_full_text_other_province_only(title, full_text, source_type="rss"):
    """فیلتر جغرافیایی متن کامل: رد سایر شهرهای استان همدان به‌جز اسدآباد و سایر استان‌ها، بدون کشتن اخبار سراسری به‌خاطر «تهران- ایرنا»"""
    padded_full = _clean_text_for_geo_scan(f"{title} {full_text}")
    has_all_iran_cue = any(has_exact_phrase(padded_full, ph) for ph in ALL_IRAN_ROLLOUT_MARKERS)

    excluded_subcities = _find_excluded_hamedan_subcities(padded_full)
    if excluded_subcities and not _has_explicit_core_hamedan_or_asadabad(padded_full) and not has_all_iran_cue:
        return True, f"مختص سایر شهرهای استان همدان به‌جز اسدآباد ({'، '.join(excluded_subcities[:3])})"

    if source_type == "university_hamedan":
        return False, ""

    has_allowed_hamedan = any(has_exact_phrase(padded_full, loc) for loc in ALLOWED_HAMEDAN_LOCATIONS)
    if has_allowed_hamedan:
        return False, ""

    for other_loc in config.OTHER_PROVINCES_AND_CITIES:
        if other_loc == "استان فارس":
            continue
        if has_exact_phrase(padded_full, f"بومی {other_loc}"):
            return True, f"شرط بومی {other_loc}"

    other_locs = _find_other_provinces_in_padded(padded_full)
    has_restricted_cue = _has_multi_province_restriction_cue(padded_full)

    if has_restricted_cue and other_locs and not has_all_iran_cue:
        return True, f"طرح محدود به استان‌های خاص بدون همدان ({'، '.join(other_locs[:4])})"

    has_strong_nationwide = any(
        has_exact_phrase(padded_full, kw) for kw in config.STRONG_NATIONWIDE_FULLTEXT_MARKERS
    )
    if has_strong_nationwide or has_all_iran_cue:
        return False, ""

    if len(other_locs) >= 2:
        return True, f"مختص چند استان خارج از همدان ({'، '.join(other_locs[:4])})"

    if other_locs:
        if (
            len(other_locs) == 1
            and normalize_persian(other_locs[0]) == "تهران"
            and source_type not in ("recruitment_general", "hamedan_recruitment")
        ):
            has_explicit_tehran_local = any(
                has_exact_phrase(padded_full, cue) for cue in EXPLICIT_TEHRAN_LOCAL_CUES
            )
            if not has_explicit_tehran_local:
                return False, ""

        return True, f"محل اجرا/خدمت خارج از همدان ({other_locs[0]})"

    return False, ""


def extract_core_tokens(title):
    norm = normalize_persian(title)
    words = norm.split()
    tokens = [w for w in words if len(w) >= 2 and w not in NORMALIZED_STOPWORDS]
    return list(dict.fromkeys(tokens))


def is_similar_to_published_news(new_title, published_items):
    """لایه ضدتکرار رایگان با Jaccard + مقایسه هم‌زمان با تیتر منبع و تیتر واقعی منتشرشده در کانال"""
    new_tokens = set(extract_core_tokens(new_title))
    if len(new_tokens) < 2:
        return False, ""

    padded_new = f" {normalize_persian(new_title)} "
    new_distinct_nums = {t for t in new_tokens if t.isdigit()} - COMMON_YEAR_NUMBERS

    for item in published_items[-180:]:
        raw_old_title = (item.get("title") or "").strip()
        ch_old_headline = (item.get("channel_headline") or "").strip()

        candidate_texts = [t for t in (raw_old_title, ch_old_headline) if t]
        for cand_title in candidate_texts:
            old_tokens = set(extract_core_tokens(cand_title))
            if len(old_tokens) < 2:
                continue

            common = new_tokens.intersection(old_tokens)
            common_cnt = len(common)
            if common_cnt < 2:
                continue

            smaller_len = min(len(new_tokens), len(old_tokens))
            larger_len = max(len(new_tokens), len(old_tokens))
            union_len = len(new_tokens.union(old_tokens))
            overlap_min = common_cnt / smaller_len if smaller_len > 0 else 0.0
            jaccard = common_cnt / union_len if union_len > 0 else 0.0

            old_distinct_nums = {t for t in old_tokens if t.isdigit()} - COMMON_YEAR_NUMBERS
            has_shared_distinct_num = bool(new_distinct_nums.intersection(old_distinct_nums))

            if common_cnt == 2:
                is_match = (larger_len <= 3 and jaccard >= 0.66)
            else:
                is_match = (
                    (overlap_min >= 0.72 and jaccard >= 0.42)
                    or (common_cnt >= 4 and overlap_min >= 0.65 and jaccard >= 0.35)
                    or (has_shared_distinct_num and common_cnt >= 3 and overlap_min >= 0.60 and jaccard >= 0.30)
                    or (has_shared_distinct_num and common_cnt >= 4 and overlap_min >= 0.55)
                )

            if is_match:
                padded_old = f" {normalize_persian(cand_title)} "
                is_new_update = any(
                    has_exact_phrase(padded_new, upd) and not has_exact_phrase(padded_old, upd)
                    for upd in config.UPDATE_EXCEPTION_KEYWORDS
                )
                if is_new_update:
                    continue
                return True, cand_title

    return False, ""


def load_posted_history():
    if not os.path.exists(config.HISTORY_FILE):
        return {
            "seen_links": [],
            "seen_titles": [],
            "published_items": [],
            "last_car_price_date": "",
        }
    try:
        with open(config.HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            seen_links = data.get("seen_links") or data.get("links", [])
            seen_titles = data.get("seen_titles") or data.get("titles", [])
            published_items = data.get("published_items")
            last_car_price_date = data.get("last_car_price_date", "")

            if published_items is None:
                old_items = data.get("items", [])
                if old_items:
                    published_items = old_items[-50:]
                else:
                    published_items = [
                        {
                            "title": t,
                            "channel_headline": "",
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
                "last_car_price_date": last_car_price_date,
            }
    except Exception:
        return {
            "seen_links": [],
            "seen_titles": [],
            "published_items": [],
            "last_car_price_date": "",
        }


def save_posted_history(history):
    history["seen_links"] = history["seen_links"][-3000:]
    history["seen_titles"] = history["seen_titles"][-3000:]
    history["published_items"] = history["published_items"][-300:]
    history.setdefault("last_car_price_date", "")

    parent_dir = os.path.dirname(config.HISTORY_FILE)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)

    json_payload = json.dumps(history, ensure_ascii=False, indent=2)
    tmp_file = f"{config.HISTORY_FILE}.tmp"

    for _ in range(5):
        try:
            with open(tmp_file, "w", encoding="utf-8") as f:
                f.write(json_payload)
            os.replace(tmp_file, config.HISTORY_FILE)
            return
        except PermissionError:
            time.sleep(0.15)
        except Exception:
            break

    try:
        with open(config.HISTORY_FILE, "w", encoding="utf-8") as f:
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
    canon_link = canonicalize_url(link)
    if canon_link and canon_link not in seen_links:
        history["seen_links"].append(canon_link)
        seen_links.add(canon_link)
    if title and title not in seen_titles:
        history["seen_titles"].append(title)
        seen_titles.add(title)
    save_posted_history(history)


def register_published(history, seen_links, seen_titles, link, title, source_name, channel_headline=""):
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
            "channel_headline": channel_headline,
            "source": source_name,
            "tokens": extract_core_tokens(title),
            "time": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    )
    save_posted_history(history)


def maybe_publish_daily_car_prices(history):
    if not ENABLE_DAILY_CAR_PRICES:
        return False

    today_info = get_today_jalali_info()
    now_iran = today_info["now_iran"]
    today_key = today_info["jalali_numeric"]

    if history.get("last_car_price_date") == today_key:
        return False

    current_minutes = now_iran.hour * 60 + now_iran.minute
    target_minutes = CAR_PRICE_POST_HOUR * 60 + CAR_PRICE_POST_MINUTE
    max_window_minutes = 23 * 60 + 45

    if current_minutes < target_minutes or current_minutes > max_window_minutes:
        return False

    attempts = CAR_PRICE_DAILY_ATTEMPTS.get(today_key, 0)
    if attempts >= MAX_CAR_PRICE_ATTEMPTS_PER_DAY:
        return False

    CAR_PRICE_DAILY_ATTEMPTS[today_key] = attempts + 1
    print(f"\n🚗 زمان انتشار شبانه قیمت بازار، کارخانه و اختلاف خودروها فرا رسید ({today_info['jalali_str']})...")
    print("   📊 در حال دریافت زنده جداول قیمت از ایران‌جیب و همراه مکانیک و محاسبه اختلاف دقیق...")

    price_post, _ = generate_daily_car_price_post(verbose=False)
    if not price_post:
        print("   ⚠️ دریافت یا ساخت لیست قیمت شبانه در این تلاش ناموفق بود (در دور بعدی مجدداً تلاش می‌شود).")
        return False

    print("   📤 در حال انتشار لیست شبانه قیمت خودرو در کانال روبیکا...")
    if send_post_to_rubika(price_post):
        history["last_car_price_date"] = today_key
        save_posted_history(history)
        print(f"   ✅ لیست شبانه قیمت خودرو ({today_info['jalali_str']}) با موفقیت در کانال منتشر شد!")
        time.sleep(3)
        return True

    return False


def compute_smart_sleep_seconds():
    default_sleep = config.CHECK_INTERVAL_MINUTES * 60
    if not ENABLE_DAILY_CAR_PRICES:
        return default_sleep

    try:
        history = load_posted_history()
        today_info = get_today_jalali_info()
        if history.get("last_car_price_date") == today_info["jalali_numeric"]:
            return default_sleep

        now_iran = today_info["now_iran"]
        target_dt = now_iran.replace(
            hour=CAR_PRICE_POST_HOUR,
            minute=CAR_PRICE_POST_MINUTE,
            second=5,
            microsecond=0,
        )
        diff = (target_dt - now_iran).total_seconds()
        if 10 < diff < default_sleep:
            return int(diff)
    except Exception:
        pass
    return default_sleep


def generate_channel_post(title, article_text, published_titles, source_type="rss", pub_date_str="نامشخص"):
    """داوری کم‌مصرف و فوق‌سخت‌گیرانه: فقط خبرهای منتهی به مراجعه کافی‌نت + متن خلاصه و حرفه‌ای بدون تیترهای زرد"""
    headers = {
        "Authorization": f"Bearer {config.GAPGPT_API_KEY}",
        "Content-Type": "application/json",
    }

    today_info = get_today_jalali_info()
    today_full_str = f"{today_info['jalali_str']} ({today_info['gregorian_str']})"
    today_short_jalali = f"{today_info['jd']} {today_info['month_fa']} {today_info['jy']}"

    # کوتاه‌سازی هوشمند ورودی برای کاهش ~۵۰٪ مصرف توکن API بدون افت اطلاعات مهم
    compact_article = (article_text or "")[:2800]
    recent_list_str = (
        "\n".join(f"- {t}" for t in published_titles[-35:])
        or "هنوز پستی منتشر نشده است."
    )

    prompt = f"""امروز: {today_full_str} | تاریخ صفحه: {pub_date_str}
تو سردبیر کانال «کافی‌نت آراد» (شهر همدان) هستی. قوانین زیر را با سخت‌گیری کامل اجرا کن:

۱) اتباع و خارج: خبر ثبت‌نام/خدمات اتباع خارجی مقیم ایران -> فقط SKIP_FOREIGN. خبر کشورهای خارجی -> فقط SKIP.
۲) تیزر خالی: اگر متن جزئیات واقعی (زمان، شرایط، سامانه، شماره تماس یا منابع) ندارد -> فقط SKIP.
۳) قانون قطعی «مراجعه به کافی‌نت» (بسیار مهم):
   فقط زمانی خبر را منتشر کن که مخاطب بتواند برای انجام آن به کافی‌نت مراجعه کند (ثبت‌نام، استعلام، بارگذاری مدارک، اعتراض، نوبت‌دهی یا ارسال رزومه):
   - استخدام دولتی/بانکی/نظامی/بهداشت/بهورز/جهاد دانشگاهی + اعلام نتایج، کارت و منابع آزمون؛
   - آگهی استخدام (دولتی یا خصوصی، حتی فقط با شماره تماس/واتساپ/لینک پیام‌رسان) مخصوص شهر همدان یا اسدآباد؛
   - اعلام زمان برگزاری، هرگونه تغییر یا تعویق زمان، ثبت‌نام، انتخاب واحد، حذف و اضافه، کارت امتحان، منابع آزمون و اعلام نتایج تمامی آزمون‌ها، دانشگاه‌ها و مدارس (سراسری، آزاد، پیام نور/گلستان، استخدامی، نظام مهندسی، MSRT، وکالت و...)؛
   - طرح ثبت‌نام و فروش خودرو، حساب وکالتی، نتایج قرعه‌کشی، تعویض پلاک و کارت سوخت؛
   - ثبت‌نام و امور اینترنتی وام، بیمه (تکمیلی/سلامت/تأمین اجتماعی/بخشودگی)، مالیات، مسکن، ثنا، سخا، گذرنامه، حج/سماح، کالابرگ، یارانه و سهام عدالت/سجام.
   - در تمام موارد زیر حتماً فقط SKIP بنویس: شاخص بورس و سهام، بازار پیاز/میوه/طلا/دلار، افتتاح یا فعال‌شدن پایگاه اورژانس/بیمارستان/ساختمان، آمار تورم و صادرات، تصادف، هواشناسی، ورزش، مصاحبه و توضیح کلی مسئولان، گلایه‌ها و خبر «آزمون برگزار شد» بدون اعلام نتایج.
۴) جغرافیا: فقط سراسری کل کشور، شهر همدان، یا شهرستان اسدآباد مجازند (سیستم گلستان نام سامانه پیام نور است و مبدأ خبر تهران-ایرنا نشانه محلی بودن نیست). هر خبر مختص سایر استان‌ها یا سایر شهرهای استان همدان به‌جز اسدآباد (ملایر، نهاوند، تویسرکان، رزن، کبودرآهنگ، فامنین، بهار و...) -> فقط SKIP_LOCAL.
۵) تازگی: فقط اگر مهلت اقدام صراحتاً در گذشته تمام شده -> فقط SKIP_EXPIRED.
۶) ضدتکرار (۳۵ پست اخیر کانال):
{recent_list_str}
   اگر دقیقاً همین رویداد قبلاً منتشر شده (بدون تمدید/نتایج/مرحله جدید) -> فقط DUPLICATE.

۷) سبک نگارش خلاصه، شیک و بدون تیتر زرد (فقط در صورت تایید خبر):
   - هرگز از Markdown (بدون ** یا __ یا ## یا *) استفاده نکن.
   - ممنوعیت مطلق تیتر زرد و کلیشه‌ای: هرگز از «خبر خوش برای...»، «خبر مهم برای...»، «مژده به...»، «سوپرایز...» یا «خبر فوری برای...» استفاده نکن! خط اول را مستقیم، دقیق و حرفه‌ای با یک ایموجی مرتبط بنویس (مثل: «📌 آغاز ثبت‌نام استخدام پیمانی بهورز در دانشگاه‌های علوم پزشکی»).
   - خط دوم: فقط یکی از این هشتگ‌ها کامل (و برای همدان/اسدآباد کنارش #اخبار_همدان):
     #استخدامی | #استخدام_نظامی_انتظامی | #ثبت_نام_خودرو | #خدمات_خودرو_و_پلاک | #وام_و_خدمات_بانکی | #یارانه_و_کالابرگ | #دانشگاه_و_آزمون | #مدارس_و_آموزش | #نظام_وظیفه_و_انتظامی | #خدمات_الکترونیک_و_ثنا | #بیمه_و_درمان | #مالیات_و_اصناف | #مسکن_و_املاک | #کشاورزی_و_دامپزشکی | #آب_برق_گاز | #پست_سفر_و_زیارت | #گمرک_و_تجارت | #فرهنگی_ورزشی_و_رسانه | #خدمات_شهری_و_عمومی
   - متن خلاصه و مفید: بعد از یک خط خالی، فقط ۱ جمله کوتاه درباره اصل خبر بنویس و زیرش ۳ تا ۶ بولت کوتاه، دقیق و بدون پرگویی با ایموجی (در استخدامی‌ها و آزمون‌ها تمام شرط و شروط اصلی، زمان برگزاری یا تغییر زمان آزمون، منابع آزمون و سامانه یا شماره تماس/لینک پیام‌رسان را کامل اما فشرده بیاور) (📅 زمان/مهلت، 📌 شرایط اصلی، 📋 مدارک/منابع آزمون یا سامانه، 📞 شماره تماس/لینک در آگهی همدان و اسدآباد، 💰 مبلغ با معادل تومانی). از پرگویی و تکرار پرهیز کن و هیچ عددی از خودت نساز.
   - خط آخر بدنه: یک جمله کوتاه با 💡 که بگوید برای انجام ثبت‌نام، استعلام یا پیگیری این مورد می‌توانید به‌صورت حضوری به کافی‌نت آراد مراجعه کنید یا غیرحضوری پیام بدهید (بدون نوشتن آدرس/شماره/آیدی و بدون ذکر نام هیچ سایت منبع خبری).

تیتر: {title}
متن خبر:
{compact_article}"""

    for model_name in get_economy_model_order():
        payload = {
            "model": model_name,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        f"ادمین کانال کافی‌نت آراد در شهر همدان هستی. امروز {today_full_str}. "
                        "فقط خبرهایی را منتشر کن که مخاطب برای انجام آن به کافی‌نت مراجعه کند و بقیه (بورس، بازار کالا، افتتاح/اورژانس، گزارش عمومی) را SKIP بده. "
                        "متن بسیار خلاصه، بدون Markdown و بدون تیترهای زرد مثل «خبر خوش برای...» بنویس و نام سایت منبع را نیاور."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            "temperature": 0.25,
            "max_tokens": 1400,
        }

        try:
            response = requests.post(config.GAPGPT_URL, headers=headers, json=payload, timeout=50)
            if response.status_code == 200:
                data = response.json()
                choice = data["choices"][0]
                finish_reason = choice.get("finish_reason") or ""
                ai_output = (choice.get("message", {}).get("content") or "").strip()
                upper_out = ai_output.upper()

                if upper_out == "SKIP_EXPIRED" or upper_out.startswith("SKIP_EXPIRED"):
                    return "SKIP_EXPIRED"
                if upper_out == "DUPLICATE" or upper_out.startswith("DUPLICATE"):
                    return "DUPLICATE"
                if upper_out == "SKIP_FOREIGN" or upper_out.startswith("SKIP_FOREIGN"):
                    return "SKIP_FOREIGN"
                if upper_out == "SKIP_LOCAL" or upper_out.startswith("SKIP_LOCAL"):
                    return "SKIP_LOCAL"
                if upper_out == "SKIP" or upper_out.startswith("SKIP"):
                    return "SKIP"

                ai_output = clean_markdown_for_rubika(ai_output)
                ai_output = clean_clickbait_headline(ai_output)
                ai_output = repair_post_hashtags(ai_output)

                truncated, trunc_reason = is_truncated_output(ai_output, finish_reason=finish_reason)
                if truncated:
                    print(f"   ⚠️ خروجی مدل {model_name} ناتمام تشخیص داده شد ({trunc_reason})؛ در حال تلاش با مدل جایگزین...")
                    continue

                if is_hollow_teaser_output(ai_output):
                    return "SKIP_INCOMPLETE"

                footer_block = f"\n\n{config.CAFENET_FOOTER}" if config.CAFENET_FOOTER.strip() else ""
                final_post = (
                    f"{ai_output}"
                    f"{footer_block}\n\n"
                    f"🆔 {config.CHANNEL_DISPLAY_ID}"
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
                    if response.status_code in (402, 403):
                        return "QUOTA_EXHAUSTED"
        except Exception as e:
            print(f"   ⚠️ خطا در ارتباط با گپ‌جی‌پی‌تی ({model_name}): {e}")

    return None


def run_single_cycle():
    today_info = get_today_jalali_info()
    print("\n" + "=" * 72)
    print(
        f"🕒 شروع دور جدید بررسی اخبار | امروز: {today_info['jalali_str']} "
        f"| ساعت: {time.strftime('%H:%M:%S')}"
    )
    print("=" * 72)

    history = load_posted_history()

    maybe_publish_daily_car_prices(history)

    seen_links = {canonicalize_url(l) for l in history["seen_links"]}
    seen_titles = set(history["seen_titles"])
    published_titles = [
        format_published_entry_for_ai(item)
        for item in history["published_items"]
        if item.get("title")
    ]

    quota_exhausted = False

    stats = {
        "published": 0,
        "published_with_images": 0,
        "ai_calls": 0,
        "filtered_old_free": 0,
        "filtered_local_free": 0,
        "filtered_foreign_free": 0,
        "filtered_dup_free": 0,
        "filtered_excluded_free": 0,
    }

    for source in config.SOURCES:
        if quota_exhausted:
            break
        if stats["published"] >= config.MAX_POSTS_PER_RUN:
            print(
                f"\n⏸️ سقف انتشار این نوبت ({config.MAX_POSTS_PER_RUN} پست) پر شد. "
                "بقیه موارد در دور بعدی بررسی می‌شوند."
            )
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

        entries = sort_entries_by_action_priority(entries)

        published_from_this_source = 0

        for entry in entries:
            if quota_exhausted:
                break
            if stats["published"] >= config.MAX_POSTS_PER_RUN:
                break
            if published_from_this_source >= config.MAX_POSTS_PER_SOURCE:
                break

            title = entry["title"]
            summary = entry["summary"]
            link = entry["link"]
            pub_dt = entry.get("published_at")
            has_time = entry.get("has_time", True)
            canon_link = canonicalize_url(link)

            if canon_link in seen_links or title in seen_titles:
                continue

            is_old, old_reason = is_news_outdated(pub_dt, has_time=has_time)
            if is_old:
                stats["filtered_old_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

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

            is_expired_title, expired_title_reason = has_expired_date_in_title(title)
            if is_expired_title:
                print(f"\n📅 خبر منقضی در تیتر ({expired_title_reason}) رد شد [صفر مصرف AI]: {title}")
                stats["filtered_old_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            matched_kws = find_matched_keywords(title, summary, source_type)
            if not matched_kws:
                continue

            is_other_loc, detected_loc = is_other_province_only(title, source_type)
            if is_other_loc:
                print(f"\n📍 خارج از محدوده ({detected_loc}) رد شد [صفر مصرف AI]: {title}")
                stats["filtered_local_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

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
            print("   📄 در حال دریافت تاریخ انتشار، متن کامل، جداول HTML و لیست تصاویر از صفحه مرجع...")
            details = fetch_article_details(link, summary)
            full_text = details["text"]
            image_urls = details["image_urls"]

            page_pub_dt = details.get("published_at") or pub_dt
            page_has_time = details.get("has_time", False) if details.get("published_at") else has_time
            is_page_old, page_old_reason = is_news_outdated(page_pub_dt, has_time=page_has_time)
            if is_page_old:
                print(f"   📅 پس از بررسی تاریخ صفحه رد شد ({page_old_reason}) [صفر مصرف AI].")
                stats["filtered_old_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            pub_date_label = format_jalali_date(page_pub_dt) if page_pub_dt else "نامشخص (در صفحه درج نشده بود)"

            is_full_other_loc, full_loc_reason = is_full_text_other_province_only(
                title, full_text, source_type
            )
            if is_full_other_loc:
                print(f"   📍 پس از بررسی متن کامل رد شد ({full_loc_reason}) [صفر مصرف AI].")
                stats["filtered_local_free"] += 1
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            print(f"   🤖 در حال بررسی تاریخ ({pub_date_label})، اقدام کافی‌نتی و نگارش خلاصه با گپ‌جی‌پی‌تی...")
            stats["ai_calls"] += 1
            final_post = generate_channel_post(
                title,
                full_text,
                published_titles,
                source_type=source_type,
                pub_date_str=pub_date_label,
            )

            if final_post == "QUOTA_EXHAUSTED":
                print("\n🛑 اعتبار کیف پول گپ‌جی‌پی‌تی به پایان رسیده است؛ ادامه بررسی AI در این دور متوقف شد.")
                quota_exhausted = True
                break

            if final_post == "SKIP_EXPIRED":
                print("   ⏳ هوش مصنوعی تشخیص داد این خبر قدیمی یا مهلت اقدام آن منقضی شده است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "DUPLICATE":
                print("   🔁 هوش مصنوعی تشخیص داد این موضوع قبلاً در کانال منتشر شده است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "SKIP_FOREIGN":
                print("   🚫 هوش مصنوعی پس از خواندن متن کامل تشخیص داد این خبر مربوط به اتباع خارجی است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post == "SKIP_LOCAL":
                print("   📍 هوش مصنوعی پس از خواندن متن کامل تشخیص داد این خبر خارج از شهر همدان و اسدآباد است (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post in ("SKIP", "SKIP_INCOMPLETE"):
                print("   ⏭️ خبر به اقدام کافی‌نتی ختم نمی‌شد یا صرفاً تیزر بود (رد شد).")
                register_seen(history, seen_links, seen_titles, link, title)
                continue

            if final_post:
                verified_images = []
                if config.ENABLE_CIRCULAR_IMAGES and image_urls:
                    print(f"   🖼️ در حال بررسی {min(len(image_urls), config.MAX_CANDIDATE_IMAGES)} تصویر کاندید برای یافتن عکس بخشنامه/جدول...")
                    verified_images = collect_verified_circular_images(image_urls, link, final_post)
                    if verified_images:
                        print(f"   ✅ {len(verified_images)} تصویر دقیق بخشنامه/جدول تایید شد!")
                    else:
                        print("   📝 تصویر جدول/بخشنامه در صفحه نبود؛ پست به‌صورت متنی ارسال می‌شود.")

                print("   📤 در حال ارسال پست به کانال روبیکا...")
                if send_post_to_rubika(final_post, verified_images=verified_images):
                    mode_label = f"همراه با {len(verified_images)} تصویر بخشنامه" if verified_images else "به‌صورت متنی"
                    print(f"   ✅ پست با موفقیت ({mode_label}) در کانال {config.CHANNEL_DISPLAY_ID} منتشر شد!")
                    ch_headline = extract_channel_headline(final_post)
                    register_published(
                        history,
                        seen_links,
                        seen_titles,
                        link,
                        title,
                        source_name,
                        channel_headline=ch_headline,
                    )
                    published_titles.append(
                        format_published_entry_for_ai({"title": title, "channel_headline": ch_headline})
                    )
                    stats["published"] += 1
                    if verified_images:
                        stats["published_with_images"] += 1
                    published_from_this_source += 1
                    time.sleep(5)

    print("\n" + "-" * 72)
    print(
        f"🏁 پایان این دور | منتشرشده: {stats['published']} (با تصویر بخشنامه: {stats['published_with_images']}) | "
        f"درخواست متنی AI: {stats['ai_calls']} | "
        f"ردشده رایگان (قدیمی/منقضی: {stats['filtered_old_free']}، استانی: {stats['filtered_local_free']}، "
        f"اتباع: {stats['filtered_foreign_free']}، تکراری: {stats['filtered_dup_free']}، "
        f"غیرکافی‌نتی: {stats['filtered_excluded_free']})"
    )


def main():
    if not all([config.RUBIKA_BOT_TOKEN, config.RUBIKA_CHANNEL_ID, config.GAPGPT_API_KEY]):
        print("❌ خطا: یکی از کلیدهای RUBIKA_BOT_TOKEN یا RUBIKA_CHANNEL_ID یا GAPGPT_API_KEY در .env خالی است!")
        return

    today_info = get_today_jalali_info()
    freshness_label = (
        "فقط اخبار تاریخ امروز (به وقت ایران)"
        if MAX_NEWS_AGE_DAYS == 0
        else f"حداکثر تا {MAX_NEWS_AGE_DAYS} روز گذشته"
    )

    print(f"🚀 نسخه کم‌مصرف، خلاصه‌نویس و فوق‌سخت‌گیرانه کافی‌نت آراد ({config.CHANNEL_DISPLAY_ID}) راه‌اندازی شد!")
    print(f"📅 تاریخ امروز سیستم (ایران): {today_info['jalali_str']} | فیلتر تازگی: {freshness_label}")
    print(f"⚡ ترتیب اقتصادی مدل‌های AI: {', '.join(get_economy_model_order())}")
    print(f"🚗 گزارش شبانه قیمت بازار و کارخانه خودرو: {'فعال (رأس ساعت ' + f'{CAR_PRICE_POST_HOUR:02d}:{CAR_PRICE_POST_MINUTE:02d}' + ' هر شب به وقت ایران)' if ENABLE_DAILY_CAR_PRICES else 'غیرفعال'}")
    print(f"📚 تعداد منابع فعال: {len(config.SOURCES)} منبع")
    print(
        f"🖼️ سیستم شکار تصاویر بخشنامه و جدول: "
        f"{'فعال (' + ('همه بخشنامه‌ها' if config.IMAGE_SCOPE == 'all' else 'فقط خودرو') + ' | Vision: ' + ('فعال' if config.USE_VISION_VERIFICATION else 'غیرفعال') + ')' if config.ENABLE_CIRCULAR_IMAGES else 'غیرفعال'}"
    )
    print(f"📝 وضعیت فوتر اختصاصی: {'خوانده‌شده از فایل .env' if config.RAW_FOOTER else 'متن پیش‌فرض عمومی'}")
    print(f"💾 مسیر فایل تاریخچه: {config.HISTORY_FILE}")
    print(f"🔔 سیستم هشدار اضطراری به چت خصوصی ادمین: {'فعال' if (config.ENABLE_ADMIN_ALERTS and config.ADMIN_CHAT_ID) else 'غیرفعال'}")
    print(f"⏱️ بازه زمانی بررسی خودکار: هر {config.CHECK_INTERVAL_MINUTES} دقیقه یک‌بار")
    print("💡 برای متوقف کردن ربات در هر زمان، کلیدهای Ctrl + C را فشار دهید.")

    try:
        while True:
            try:
                run_single_cycle()
            except Exception as cycle_err:
                print(f"\n❌ خطای غیرمنتظره در چرخه اجرا: {cycle_err}")
                send_admin_alert(
                    "cycle_crash",
                    f"خطای غیرمنتظره در یک چرخه ربات رخ داد (ربات همچنان فعال است):\n{cycle_err}",
                )
            sleep_sec = compute_smart_sleep_seconds()
            mins = sleep_sec // 60
            secs = sleep_sec % 60
            if sleep_sec < config.CHECK_INTERVAL_MINUTES * 60:
                print(f"💤 بیدارباش هوشمند تنظیم شد: انتظار {mins} دقیقه و {secs} ثانیه تا رأس ساعت {CAR_PRICE_POST_HOUR:02d}:{CAR_PRICE_POST_MINUTE:02d} شب...")
            else:
                print(f"💤 در حال انتظار به مدت {config.CHECK_INTERVAL_MINUTES} دقیقه تا بررسی بعدی...")
            time.sleep(sleep_sec)
    except KeyboardInterrupt:
        print("\n🛑 ربات با دستور شما (Ctrl + C) به‌صورت ایمن متوقف شد.")


if __name__ == "__main__":
    main()
