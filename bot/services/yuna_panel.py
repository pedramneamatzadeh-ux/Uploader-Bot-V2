"""فاز ب: پنل کاربر یونا.

ورود: کاربر در چت خصوصی دقیقاً «یونا» می‌نویسد (تصمیم مالک).
پنل روی یک پیام عکس (آواتار) زندگی می‌کند و زیرصفحه‌ها با ویرایش
کپشن همان پیام جابه‌جا می‌شوند — همان الگوی پنل فصل، با این تفاوت
که پنل یونا تایمر حذف خودکار ندارد و دکمه‌ی بستن دارد.

این هندلر باید در application.py «بعد از» مکالمه‌ها ثبت شود تا
کلمه‌ی یونا وسط یک فلو (مثلاً متن گزارش) پنل را باز نکند.
"""

import asyncio
import logging
import os
import random
import time
from typing import Any, Dict, List, Optional, Tuple

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InputMediaPhoto,
    Update,
)
from telegram.error import Forbidden, TelegramError
from telegram.ext import ContextTypes

from ..config import config
from ..constants import AIRING_DAYS, BOT_VERSION, Msg, format_quality  # R52: نمایش بریسی کیفیت
from ..database import db
from ..keyboards import ib
from ..utils import fmt_tehran, format_anime_title, parse_id_list, track_user
from ..yuna_texts import pick_text
from .group_panel import deliver_group_panel, send_episode_files

logger = logging.getLogger(__name__)

PANEL_KEY = "yuna_panel"
HISTORY_PAGE_SIZE = 4
FAVORITES_PAGE_SIZE = 4
FAMILY_PAGE_SIZE = 5  # ۲.۰.۵: درخواست مالک — صفحهٔ خانوادگی ۵ انیمه در هر صفحه
TIPS_PAGE_SIZE = 6  # ۲.۰.۶: فهرست «بدونید خوبه» — ۶ موضوع در هر صفحه (مهم‌ها اول)
REQUEST_PAGE_SIZE = 4
SEASON_PAGE_SIZE = 8  # فاز ۳: عنوان‌های هر روز در «انیمه‌های این فصل»
# فاز ب۳: عمر پرامپت ثبت درخواست (ثانیه) — بعدش متن‌های کاربر آزادند
REQ_PENDING_TTL = 300
SUP_PENDING_TTL = 300  # فاز ب۴: عمر پرامپت پیام پشتیبانی
PANEL_START_ARG = "yuna"  # لینک مستقیم پنل: ?start=yuna

# بخش «💡 بدونید خوبه» (۲.۰.۵): فهرست موضوع‌های آموزشی با صدای یونا —
# هر موضوع یک صفحهٔ کوتاه (در حد سقف کپشن عکس پنل). درخواست مالک.
GUIDE_TOPICS = [
    (
        "quality",
        "🎬 راهنمای انتخاب کیفیت تصویر",
        "🎬 راهنمای انتخاب کیفیت تصویر 🌿\n\n"
        "• نسخهٔ 480p: سبک‌ترین حجم؛ برای موبایل و اینترنت ضعیف خوبه، روی تلویزیون بزرگ کمی تار دیده می‌شه.\n\n"
        "• نسخهٔ 720p: تعادل خوب حجم و وضوح؛ برای گوشی و لپ‌تاپ عالیه.\n\n"
        "• نسخهٔ 1080p: وضوح کامل (Full HD)؛ برای تلویزیون و مانیتور بزرگ بهترین انتخابه، ولی حجمش بیشتره.\n\n"
        "• کیفیت‌های بالاتر (1440p/4K): فقط وقتی ارزش داره که صفحه‌ات بزرگ و واقعاً 4K باشه؛ وگرنه بیشترش حجم هدررفته‌ست.\n\n"
        "🐾 قانون ساده: کیفیت رو به اندازهٔ صفحه‌ای انتخاب کن که روش می‌بینی؛ بزرگ‌تر همیشه بهتر نیست!",
    ),
    (
        "codecs",
        "🎞️ آشنایی با انکودها و فرمت‌ها",
        "🎞️ آشنایی با انکودها 🌿\n\n"
        "• کدک H.264 (AVC): سازگارترین؛ تقریباً روی همهٔ دستگاه‌ها و پلیرها بدون دردسر اجرا می‌شه.\n\n"
        "• کدک x265 (HEVC): حجم کمتر با کیفیت مشابه (گاهی تا نصف!)؛ ولی روی دستگاه‌های خیلی قدیمی ممکنه سنگین باشه.\n\n"
        "• کدک AV1: جدیدترین و کم‌حجم‌ترین؛ کیفیت عالی در حجم کم، اما روی بعضی گوشی‌ها و لپ‌تاپ‌های قدیمی کند یا هنگ اجرا می‌شه.\n\n"
        "🐾 پیشنهاد یونا: اگه دستگاهت جدیده x265 یا AV1 بگیر و حجم کمتر دانلود کن؛ اگه قدیمیه H.264 مطمئن‌ترینه.",
    ),
    (
        "subs",
        "💬 راهنمای زیرنویس و صدا",
        "💬 راهنمای زیرنویس و صدا 🌿\n\n"
        "• زیرنویس چسبیده (HardSub): جزو خود فایله؛ همه‌جا نشون داده می‌شه ولی نمی‌تونی خاموشش کنی یا فونتش رو عوض کنی.\n\n"
        "• زیرنویس جداگانه (SoftSub): می‌تونی روشن/خاموش کنی، فونت و اندازه رو تغییر بدی و حتی زیرنویس دلخواهت رو اضافه کنی.\n\n"
        "• زبان زیرنویس: اگه انگلیسی‌ات خوبه نسخهٔ اصلی لذت‌بخش‌تره؛ وگرنه زیرنویس فارسیِ خوب هم عالیه.\n\n"
        "• صدای دوبله یا اصلی؟ دوبله برای بچه‌ها و خانواده راحت‌تره؛ صدای اصلی ژاپنی حس واقعی انیمه رو می‌ده.\n\n"
        "🐾 من خودم SoftSub رو بیشتر دوست دارم؛ دستت بازتره 🌿",
    ),
    (
        "types",
        "📺 فصل‌ها و قسمت‌های ویژه",
        "📺 فصل‌ها و قسمت‌های ویژه 🌿\n\n"
        "• فصل (Season): ادامهٔ داستان؛ مثل فصل ۲ یک انیمه.\n\n"
        "• پارت (Part/کور): یک فصل که به دو بخش تقسیم شده؛ پارت ۲ ادامهٔ مستقیم پارت ۱ئه.\n\n"
        "• سینمایی (Movie): قسمت بلند سینماییِ جدا از سریال.\n\n"
        "• قسمت اضافه (OVA): قسمت‌هایی که مستقیم برای بازار خانگی ساخته شدن.\n\n"
        "• قسمت آنلاین (ONA): قسمت‌هایی که اول آنلاین پخش شدن.\n\n"
        "• قسمت ویژه (Special): قسمت‌های فرعی و خنده‌دار بین فصل‌ها.\n\n"
        "🐾 توی پنل فصل همه مرتب چیده شدن؛ فقط کافیه نگاه کنی.",
    ),
    (
        "panel",
        "🌿 راهنمای پنل یونا",
        "🌿 راهنمای پنل یونا 🐾\n\n"
        "• بخش «📺 انیمه‌های این فصل»: انیمه‌های درحال پخشِ هر روز هفته، با دکمهٔ «خبرم کن» برای قسمت جدید.\n\n"
        "• بخش «👨‍👩‍👧 خانوادگی»: انیمه‌هایی که با خیال راحت می‌تونی با خانواده ببینی.\n\n"
        "• دکمهٔ «🎲 یه انیمه انتخاب کن»: شانسی یه فصل اول خوب برات میاره؛ وقتی نمی‌دونی چی ببینی معجزه‌ست!\n\n"
        "• علامت «⭐» کنار هر اثر یعنی علاقه‌مندی؛ نگهش می‌دارم تا بعداً راحت پیداش کنی.\n\n"
        "• انیمه‌ای توی ربات نیست؟ از بخش «📥 درخواست انیمه» بگو تا بررسیش کنیم؛ سؤالی هم داری پشتیبانی اینجاست 🌿\n\n🐾 خوشحالم که اینجایی رفیق 🌿",
    ),
    (
        "broken",
        "🔴 اگه فایلی خراب بود چیکار کنم؟",
        "🔴 اگه فایلی خراب بود چیکار کنم؟ 🐾\n\n"
        "• اول مطمئن شو دانلود کامل شده؛ گاهی دانلود ناقصه و فایل خراب به نظر می‌رسه.\n\n"
        "• با یه پلیر دیگه هم امتحان کن (مثلاً VLC)؛ شاید مشکل از پخش‌کننده‌ست نه فایل.\n\n"
        "• اگه باز هم خراب بود، روی دکمهٔ «🔴 گزارش خرابی فایل‌ها» زیر پیام تحویل بزن و مشکل رو بنویس.\n\n"
        "• ما گزارش‌ها رو می‌بینیم و درستش می‌کنیم؛ نترس، فقط بگو 🌿\n\n🐾 مرسی که گفتی؛ با هم درستش می‌کنیم 🌿",
    ),
    (
        "players",
        "📱 پخش در دستگاه‌ها و پلیرها",
        "📱 پخش انیمه روی دستگاه تو 🌿\n\n"
        "• پلیرهای خوب: VLC (همه‌کاره و رایگان)، MX Player (موبایل)، mpv و PotPlayer (ویندوز).\n\n"
        "• مشکل اجرا: فایل AV1 یا x265 اجرا نمی‌شه؟ اون نسخه رو با H.264 بگیر، یا پلیرت رو آپدیت کن.\n\n"
        "• مشکل تصویر: صدا می‌آد تصویر هنگه؟ احتمالاً پردازندهٔ دستگاه ضعیفه؛ نسخهٔ سبک‌تر (720p/H.264) رو امتحان کن.\n\n"
        "• مشکل زیرنویس: نشون داده نمی‌شه؟ توی تنظیمات پلیر، زیرنویس جداگانه (SoftSub) رو فعال کن.\n\n"
        "🐾 VLC تقریباً همه‌چیز رو پخش می‌کنه؛ اولین انتخاب من همینه 🌿",
    ),
    (
        "names",
        "🏷️ راهنمای نام‌گذاری فایل‌ها",
        "🏷️ راهنمای نام‌گذاری فایل‌ها 🌿\n\n"
        "• الگوی S01E05 یعنی فصل ۱ قسمت ۵ (Season 1, Episode 5).\n\n"
        "• عدد وضوح مثل 1080p یعنی وضوح تصویر فایل.\n\n"
        "• عبارت WEB-DL یعنی نسخه از سرویس آنلاین با کیفیت بالا دانلود شده.\n\n"
        "• عبارت BluRay یعنی از دیسک بلوری برداشته شده؛ معمولاً بهترین کیفیت صدا و تصویر رو داره.\n\n"
        "• عبارت Batch یعنی همهٔ قسمت‌ها توی یک فایل (پک کامل)؛ دانلودش راحت‌تره ولی حجمش بیشتره.\n\n"
        "• اسم داخل کروشه [گروه] اول اسم فایل معمولاً اسم گروه منتشرکننده‌ست.\n\n"
        "🐾 اینا رو که یاد بگیری، اسم‌های عجیب دیگه ترسناک نیستن.",
    ),
    (
        "sizes",
        "⚖️ چرا حجم نسخه‌ها متفاوته؟",
        "⚖️ چرا حجم نسخه‌ها متفاوته؟ 🌿\n\n"
        "دو فایل 1080p لزوماً هم‌حجم نیستن! حجم به اینا بستگی داره:\n\n"
        "• نوع انکود: AV1 و x265 با حجم خیلی کمتر، همون کیفیت رو می‌دن.\n\n"
        "• صحنه و حرکت: سکانس‌های پرجنب‌وجوش و پرجزئیات حجم بیشتری می‌خوان.\n\n"
        "• صدا و زیرنویس: کیفیت صدا و تعداد ترک‌های صوتی/زیرنویس هم حجم رو بالا می‌بره.\n\n"
        "• مدت قسمت: قسمت بلندتر، سنگین‌تره.\n\n"
        "🐾 پس حجم کمتر همیشه یعنی کیفیت بدتر نیست؛ انکود خوب یعنی همون کیفیت، حجم کمتر.",
    ),
    (
        "sources",
        "💿 WEB-DL، WEBRip و Blu-ray",
        "💿 WEB-DL، WEBRip و Blu-ray 🌿\n\n"
        "• نسخهٔ Blu-ray: از دیسک بلوری؛ معمولاً بالاترین کیفیت تصویر و صدا رو داره و برای آرشیو بهترینه.\n\n"
        "• نسخهٔ WEB-DL: از سرویس‌های آنلاین گرفته شده؛ کیفیت بالا و تمیز.\n\n"
        "• نسخهٔ WEBRip: نسخهٔ ضبط‌شده از پخش آنلاین؛ ممکنه کیفیتش کمی پایین‌تر باشه ولی سریع‌تر منتشر می‌شه.\n\n"
        "🐾 ترتیب ساده: Blu-ray ← WEB-DL ← WEBRip؛ برای تماشای معمولی WEB-DL عالیه.",
    ),
    (
        "audio",
        "🔊 راهنمای کیفیت صدا",
        "🔊 راهنمای کیفیت صدا 🌿\n\n"
        "• فرمت AAC: رایج‌ترینِ مدرن؛ روی همهٔ دستگاه‌ها خوب اجرا می‌شه و کیفیتش برای بیشتر کارا کافیه.\n\n"
        "• فرمت Opus: توی حجم کم صدای خیلی خوبی می‌ده؛ جدید و کارآمد.\n\n"
        "• فرمت AC3 (Dolby Digital): صدای چندکاناله برای سیستم‌های خانگی و تلویزیون.\n\n"
        "• فرمت FLAC: بدون افت کیفیت؛ بهترین صدا ولی حجیم‌ترین گزینه.\n\n"
        "🐾 برای موبایل و هدفون معمولی AAC یا Opus کاملاً کافیه؛ FLAC وقتی می‌ارزه که سیستم صوتی خوب داشته باشی.",
    ),
    (
        "terms",
        "📚 اصطلاحات دنیای انیمه",
        "📚 اصطلاحات دنیای انیمه 🌿\n\n"
        "• دنباله (Sequel): ادامهٔ مستقیم اثر قبلی (مثلاً فصل ۲).\n\n"
        "• پیش‌درآمد (Prequel): داستانی که قبل از اثر اصلی اتفاق افتاده رو تعریف می‌کنه.\n\n"
        "• شروع تازه (Reboot): آغاز دوبارهٔ مجموعه از صفر، معمولاً با طراحی و داستان نو.\n\n"
        "• بازسازی (Remake): نسخهٔ جدیدِ یک اثر قدیمی با کیفیت و امکانات تازه.\n\n"
        "• داستان فرعی (Spin-off): روایتی جدا دربارهٔ یک شخصیت یا دنیای دیگه از همون مجموعه.\n\n"
        "• تقاطع (Crossover): حضور شخصیت‌های دو مجموعهٔ مختلف کنار هم!\n\n"
        "🐾 این کلمه‌ها رو که بلد باشی، اسم انیمه‌ها دیگه پیچیده نیست.",
    ),
]

# فاز ب۴: سؤالات پرتکرار صفحه‌ی پشتیبانی (خودیاری قبل از تیکت — طراحی ۴.۴)
SUPPORT_FAQ = (
    (
        "چرا باید عضو کانال بشم؟",
        "هوم، سؤال خوبیه 🌿 عضویت توی کانال‌های الزامی شرط گرفتن "
        "فایله؛ این‌طوری ربات فقط مال اعضای کاناله و پست‌های تازه هم "
        "از دستت درنمی‌ره. اگه عضو شدی و باز ارور داد، چک کن با همون "
        "اکانتی وارد شدی که عضو کانال‌هاست؛ شیرو رو این چیزا حساسه 🐾",
    ),
    (
        "چرا فایل‌ها خودکار حذف می‌شن؟",
        "دلیلش ساده‌ست: فایل بعد از مدت تنظیم‌شده از چت ربات پاک "
        "می‌شه تا حافظه‌ی ربات زود پر نشه. نگران نباش، اصل فایل همیشه "
        "توی پست کاناله؛ هر وقت خواستی برگرد همون پست و دوباره "
        "بگیرش 📚",
    ),
    (
        "فایلم خرابه یا دانلود نمی‌شه، چیکار کنم؟",
        "اوه، این یکی رو باید از زیر همون فایل گزارش کنی 🌿 اونجا "
        "دکمه‌ی گزارش خرابی هست و تیم دقیقاً همون فایل رو بررسی "
        "می‌کنه؛ اینجا برای سؤال‌های کلیه. اگه گزارش دادی و خبری "
        "نشد، همینجا بهم بگو.",
    ),
    (
        "درخواست انیمه چطور بدم؟",
        "از دکمه‌ی «📥 درخواست انیمه» توی همین پنل ثبتش کن 📥 من "
        "یادداشتش می‌کنم می‌دم دست تیم؛ نتیجه‌ش رو هم از «🗂️ "
        "درخواست‌های من» همینجا می‌بینی. قول فوری نمی‌دم، ولی حتماً "
        "بررسی می‌شه 🌿",
    ),
)

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
# عکس پنل یونا افقی و اختصاصیِ همین پنل است (نه عکس پروفایل مربعی
# ربات و نه بنر کانال) — درخواست مالک.
_PANEL_PHOTO_PATH = os.path.join(
    _PROJECT_ROOT, "assets", "images", "yuna", "yuna_panel_wide_banner.jpg"
)
_AVATAR_PATH = _PANEL_PHOTO_PATH
# ۲.۰.۵: هر بار پنل تازه باز می‌شود یکی از این سه بنر افقی رندوم می‌آید
_PANEL_PHOTO_DIR = os.path.join(_PROJECT_ROOT, "assets", "images", "yuna")
_PANEL_PHOTOS = [
    _PANEL_PHOTO_PATH,
    os.path.join(_PANEL_PHOTO_DIR, "yuna_panel_wide_banner_2.jpg"),
    os.path.join(_PANEL_PHOTO_DIR, "yuna_panel_wide_banner_3.jpg"),
]
# ۲.۰.۵: بنر فصلی صفحهٔ «انیمه‌های این فصل» (بهار/تابستان/پاییز/زمستان)
_SEASON_PHOTOS = {
    key: os.path.join(_PANEL_PHOTO_DIR, f"yuna_season_{key}.jpg")
    for key in ("spring", "summer", "autumn", "winter")
}


def _current_season_key() -> str:
    """کلید فصل جاری سال بر اساس تاریخ تهران (برای بنر فصلی پنل)."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Tehran"))
    except Exception:  # noqa: BLE001
        from datetime import datetime

        now = datetime.now()
    md = (now.month, now.day)
    if (3, 21) <= md < (6, 21):
        return "spring"
    if (6, 21) <= md < (9, 21):
        return "summer"
    if (9, 21) <= md < (12, 21):
        return "autumn"
    return "winter"


def _season_banner_path() -> Optional[str]:
    path = _SEASON_PHOTOS.get(_current_season_key())
    return path if path and os.path.isfile(path) else None

_TRIGGER_WORDS = {"یونا", "yuna"}
_TRIGGER_STRIP_CHARS = " .!؟?،؛:\"'«»()[]{}"


def _is_yuna_trigger(text: Optional[str]) -> bool:
    """فقط خودِ کلمه‌ی یونا (با اختلاف‌های جزئی) تریگر است."""
    if not text:
        return False
    cleaned = text.strip().strip(_TRIGGER_STRIP_CHARS).strip().lower()
    return cleaned in _TRIGGER_WORDS


def _fit(text: str, limit: int = 1000) -> str:
    """برش امن برای سقف کپشن عکس تلگرام (۱۰۲۴)."""
    text = text or ""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip() + "…"


def _state(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    try:
        state = context.user_data.get(PANEL_KEY)
    except (AttributeError, TypeError):
        return {}
    return state if isinstance(state, dict) else {}


def _set_state(context: ContextTypes.DEFAULT_TYPE, state: Dict[str, Any]) -> None:
    try:
        context.user_data[PANEL_KEY] = state
    except (AttributeError, TypeError):
        pass


def _title(row: Dict[str, Any]) -> str:
    """عنوان یکدست فصل (همان قواعد پنل فصل)."""
    anime_name = row.get("anime_name") or ""
    anime_type = row.get("anime_type") or ""
    display = db.get_display_for(
        anime_name,
        row.get("season_num") or "",
        row.get("part_num") or "",
    ) or anime_name
    # برخلاف پنل فصل، در پنل یونا شماره‌ی سینمایی هم می‌آید («سینمایی شماره ۱»)
    # تا چند فیلمِ یک انیمه در لیست آثار دیگر با هم اشتباه نشوند.
    return format_anime_title(
        display,
        row.get("season_num") or "",
        row.get("part_num") or "",
        anime_type,
        None,
    )


def _short_title(row: Dict[str, Any], limit: int = 32) -> str:
    title = _title(row)
    if len(title) > limit:
        title = title[: limit - 1].rstrip() + "…"
    return title


# ---------------------------------------------------------------------------
# کیبوردها (سازنده‌های خالص — بدون تماس با تلگرام)
# ---------------------------------------------------------------------------
async def panel_link_url(
    context: ContextTypes.DEFAULT_TYPE,
) -> Optional[str]:
    """لینک مستقیم پنل یونا: کلیک = ورود به ربات + بازشدن مستقیم پنل."""
    try:
        username = getattr(context.bot, "username", None) or (
            await context.bot.get_me()
        ).username
    except Exception:  # noqa: BLE001 — لینک نبودن نباید پنل را بشکند
        logger.debug("ساخت لینک مستقیم پنل یونا ممکن نشد", exc_info=True)
        return None
    if not username:
        return None
    return f"https://t.me/{username}?start={PANEL_START_ARG}"


def home_keyboard(
    proactive_enabled: bool,
    continue_label: Optional[str] = None,
) -> InlineKeyboardMarkup:
    """چیدمان دوتایی: دکمه‌های مرتبط کنار هم.

    ردیف‌ها: کتابخانه‌ی من (تاریخچه+علاقه‌مندی‌ها)، گرفتن انیمه
    (درخواست+غافلگیری)، انیمه‌های این فصل، «لایت ناول یونا» تکی و
    توی چشم بالای ردیف خانوادگی+بازی حدس (۲.۰.۸، درخواست مالک)،
    «آمار من»+«بدونید خوبه» کنار هم بالای پشتیبانی، و در انتها —
    همیشه پایین، بالای دکمه‌ی بستن — پشتیبانی کنار کلید پیام
    گاه‌به‌گاه یونا.

    لینک مستقیم پنل دکمه‌ی کاربر نیست؛ در پنل ادمین است تا مالک کپی‌اش کند.

    رنگ‌ها (قاعده‌ی مالک): گزینه‌ها آبی‌اند؛ استثناها: دکمه‌ی
    «🌿 پنل یونا» (بدون استایل صریح)، دکمه‌های بستن/لغو/حذف (قرمز)،
    و در همین خانه‌ی پنل فقط دو دکمه‌ی «🛟 پشتیبانی» و «🔔 پیام یونا»
    سبزند (اصلاحیه‌ی مالک: توضیح اول ناقص بود؛ جای دیگر تغییری نیست).
    """
    pro_label = (
        "🔔 پیام یونا: روشن" if proactive_enabled else "🔕 پیام یونا: خاموش"
    )
    rows: List[List[Any]] = [
        [
            ib("🕘 تاریخچه من", callback_data="yuna:hist:0", style="primary"),
            ib("⭐ علاقه‌مندی‌ها", callback_data="yuna:favs:0", style="primary"),
        ],
        [
            ib("📥 درخواست انیمه", callback_data="yuna:req", style="primary"),
            ib("🎲 یه انیمه انتخاب کن", callback_data="yuna:surprise", style="primary"),
        ],
        # فاز ۳/۴: «انیمه‌های این فصل» کنار «اعلان‌های من» (درخواست مالک؛
        # راست‌به‌چپ: فصل سمت راست) — بالای پشتیبانی/پیام یونا می‌ماند
        [
            ib("🔔 اعلان‌های من", callback_data="yuna:subs:0", style="primary"),
            ib("📺 انیمه‌های این فصل", callback_data="yuna:season", style="primary"),
        ],
        # ۲.۰.۸: لایت ناول یونا — دکمهٔ مهم، تکی و توی چشم، بالای خانوادگی
        [ib("📚 لایت ناول یونا", callback_data="yuna:lnovel", style="primary")],
        # فاز ۵: خانوادگی + بازی حدس کنار هم
        [
            ib("🎮 بازی حدس", callback_data="yuna:game", style="primary"),
            ib("👨‍👩‍👧 خانوادگی", callback_data="yuna:family:0", style="primary"),
        ],
    ]
    # فاز ۴: «ادامه بده هوشمند» — فقط وقتی قسمت بعدِ انیمهٔ درحال پخش هست
    if continue_label:
        rows.append(
            [ib(f"▶️ قسمت بعد: {continue_label}",
                callback_data="yuna:continue", style="primary")]
        )
    rows += [
        # ۲.۰.۸: آمار من + بدونید خوبه کنار هم، بالای پشتیبانی (درخواست مالک)
        [
            ib("📊 آمار من", callback_data="yuna:stats", style="primary"),
            ib("💡 بدونید خوبه", callback_data="yuna:tips", style="primary"),
        ],
        [
            ib("🛟 پشتیبانی", callback_data="yuna:sup", style="success"),  # سبز (فقط این دو دکمه‌ی خانه)
            ib(pro_label, callback_data="yuna:pro", style="success"),  # سبز
        ],
        [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
    ]
    return InlineKeyboardMarkup(rows)


def _back_rows() -> List[List[Any]]:
    # قاعده‌ی رنگ مالک: دکمه‌ی «🌿 پنل یونا» و «❌ بستن پنل» استثنا هستند
    # (اولی بدون استایل صریح می‌ماند)؛ بقیه‌ی گزینه‌ها آبی‌اند.
    return [
        [
            ib("🌿 پنل یونا", callback_data="yuna:home"),
            ib("❌ بستن پنل", callback_data="yuna:close", style="danger"),
        ]
    ]


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(_back_rows())


def _nav_rows(page: int, total_pages: int, prefix: str) -> List[List[Any]]:
    if total_pages <= 1:
        return []
    nav = []
    if page > 0:
        nav.append(ib("⬅️ صفحه قبل", callback_data=f"{prefix}:{page - 1}", style="primary"))
    if page + 1 < total_pages:
        nav.append(ib("صفحه بعد ➡️", callback_data=f"{prefix}:{page + 1}", style="primary"))
    return [nav] if nav else []


def history_keyboard(
    items: List[Tuple[Dict[str, Any], bool]],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    # ۲.۰.۷: برگشت آزمایشی به چیدمان کنارهم مثل قبل؛ روی ۲.۰.۸ (بدون تغییر
    # شماره نسخه، درخواست مالک): اسم روی دکمه کوتاه‌تر (۲۰ ← ۱۴) و روی
    # دکمهٔ کنار به‌جای ستارهٔ تنها، متن «افزودن به علاقه‌مندی».
    rows = []
    for idx, (row, is_fav) in enumerate(items):
        rows.append(
            [
                ib(
                    f"🎬 {_short_title(row, 14)}",
                    callback_data=f"yuna:hist_open:{idx}",
                    style="primary",
                ),
                ib(
                    "⭐ برداشتن از علاقه‌مندی" if is_fav else "☆ افزودن به علاقه‌مندی",
                    callback_data=f"yuna:hist_fav:{idx}",
                    style="primary",  # آبی (درخواست مالک) — نه سبز پیش‌فرض
                ),
            ]
        )
    rows += _nav_rows(page, total_pages, "yuna:hist")
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def favorites_keyboard(
    items: List[Dict[str, Any]],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    # ۲.۰.۷/۲.۰.۸: مثل تاریخچه — کنارهم (اسم کوتاه‌تر ۱۴ + متن «حذف» روی دکمهٔ کنار).
    rows = []
    for idx, row in enumerate(items):
        rows.append(
            [
                ib(
                    f"🎬 {_short_title(row, 14)}",
                    callback_data=f"yuna:fav_open:{idx}",
                    style="primary",
                ),
                ib("🗑️ حذف", callback_data=f"yuna:fav_del:{idx}", style="danger"),
            ]
        )
    rows += _nav_rows(page, total_pages, "yuna:favs")
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def surprise_keyboard(sent: bool = False) -> InlineKeyboardMarkup:
    """کیبورد غافلگیری در دو حالت.

    قبل از ارسال (sent=False): «بفرستش» هست و انیمه فقط پیشنهاد شده —
    ارسال واقعی فقط وقتی است که کاربر همین دکمه را بزند (درخواست مالک).
    بعد از ارسال: دکمه‌ی ارسال حذف می‌شود تا دوباره فرستاده نشود.
    """
    if sent:
        return InlineKeyboardMarkup(
            [
                [
                    ib("🎲 یکی دیگه", callback_data="yuna:surprise", style="primary"),
                    ib("🌿 پنل یونا", callback_data="yuna:home"),
                ],
                [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
            ]
        )
    return InlineKeyboardMarkup(
        [
            [
                ib("📤 بفرستش", callback_data="yuna:surprise_send", style="primary"),  # آبی
                ib("🎲 یکی دیگه", callback_data="yuna:surprise", style="primary"),
            ],
            [
                ib("🌿 پنل یونا", callback_data="yuna:home"),
                ib("❌ بستن پنل", callback_data="yuna:close", style="danger"),
            ],
        ]
    )


# ---------------------------------------------------------------------------
# متن صفحات (سازنده‌های خالص)
# ---------------------------------------------------------------------------
def home_text(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> str:
    line = pick_text("panel_welcome", context) or "🌿 سلام!"
    choose = pick_text("home_choose", context) or "یه گزینه انتخاب کن:"
    # ۲.۰.۳: خط «آخرین دانلود» حذف شد (از دکمهٔ تاریخچه معلوم است) و
    # جایش نسخهٔ ربات می‌آید تا کاربر همیشه بداند روی چه نسخه‌ای است.
    text = f"{line}\n\n{choose}\n\n📦 نسخهٔ ربات: {BOT_VERSION}"
    return _fit(text)


def history_text(
    rows: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    totals: Dict[str, Any],
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
) -> str:
    # ۲.۰.۳: بین عنوان و خط شمارش، و بین هر دو آیتم، خط خالی (درخواست مالک)
    lines = [
        pick_text("history_title", context) or "🕘 تاریخچه دانلود تو",
        "",
        f"📥 {totals.get('total', 0)} فایل • 🎬 {totals.get('groups', 0)} فصل",
    ]
    for offset, row in enumerate(rows):
        lines.append("")
        quality = format_quality(row.get("last_quality") or "—")
        lines.append(f"🎬 {_title(row)} • {quality}")
        lines.append(f"🕐 {fmt_tehran(row.get('last_at'))}")
    if total_pages > 1:
        lines += ["", f"صفحه {page + 1}/{total_pages}"]
    hint = pick_text("history_hint", context) or "⭐ = افزودن به علاقه‌مندی‌ها"
    lines += ["", hint]
    return _fit("\n".join(lines))


def favorites_text(
    rows: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
) -> str:
    title = pick_text("favorites_title", context) or "⭐ انیمه‌های موردعلاقه‌ات"
    lines = [title, "─" * 26]
    start = page * FAVORITES_PAGE_SIZE
    for offset, row in enumerate(rows):
        if offset:
            lines.append("")  # فاصله‌ی خالی بین آیتم‌ها (درخواست مالک)
        lines.append(f"{start + offset + 1}. 🎬 {_title(row)}")
        if row.get("created_at"):
            lines.append(f"   🕘 از {fmt_tehran(row.get('created_at'))}")
    if total_pages > 1:
        lines.append("")
        lines.append(f"📄 صفحه {page + 1}/{total_pages}")
    return _fit("\n".join(lines))


def surprise_text(
    group: Dict[str, Any],
    others: List[Dict[str, Any]],
    context: ContextTypes.DEFAULT_TYPE,
) -> str:
    """متن غافلگیری: پیشنهاد فصل اول + آثار دیگر همان انیمه (متنی)."""
    lines = [
        pick_text("surprise_pick", context) or "🎲",
        "",
        f"🎬 {_title(group)}",
    ]
    if others:
        lines.append("")
        lines.append(pick_text("surprise_others_title", context) or "📚 آثار دیگه‌ش:")
        shown = others[:8]
        for row in shown:
            lines.append("")
            lines.append(f"• {_title(row)}")
        if len(others) > len(shown):
            lines.append("")
            lines.append(f"… و {len(others) - len(shown)} اثر دیگه هم هست")
    elif (group.get("anime_type") or "") == "سینمایی":
        # انیمه‌ی تک‌سینماییِ بی‌فصل: «فصل» گفتن درست نیست.
        lines.append("")
        lines.append(
            pick_text("surprise_only_movie", context)
            or "فعلاً فقط همین سینمایی رو داریم 🎬"
        )
    else:
        lines.append("")
        lines.append(pick_text("surprise_only", context))
    return _fit("\n".join(lines))


def request_home_keyboard() -> InlineKeyboardMarkup:
    """صفحه‌ی آغاز درخواست انیمه: ثبت تازه یا درخواست‌های من."""
    return InlineKeyboardMarkup(
        [
            [
                ib("📥 ثبت درخواست تازه", callback_data="yuna:req_new", style="primary"),
                ib("🗂️ درخواست‌های من", callback_data="yuna:reqs:0", style="primary"),
            ],
            *_back_rows(),
        ]
    )


def request_prompt_keyboard(with_skip: bool) -> InlineKeyboardMarkup:
    """کیبورد پرامپت‌های ثبت درخواست (نام / یادداشت)."""
    if with_skip:
        return InlineKeyboardMarkup(
            [
                [
                    ib("⏭️ بدون توضیح", callback_data="yuna:req_skip", style="primary"),
                    ib("❌ لغو", callback_data="yuna:req_cancel", style="danger"),
                ]
            ]
        )
    return InlineKeyboardMarkup(
        [[ib("❌ لغو درخواست", callback_data="yuna:req_cancel", style="danger")]]
    )


def my_requests_keyboard(page: int, total_pages: int) -> InlineKeyboardMarkup:
    rows = []
    rows += _nav_rows(page, total_pages, "yuna:reqs")
    rows.append(
        [
            ib("📥 درخواست تازه", callback_data="yuna:req_new", style="primary"),
            ib("🌿 پنل یونا", callback_data="yuna:home"),
        ]
    )
    rows.append([ib("❌ بستن پنل", callback_data="yuna:close", style="danger")])
    return InlineKeyboardMarkup(rows)


def my_requests_text(
    rows: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> str:
    if not rows:
        return pick_text("request_empty", context) or "📥 هنوز درخواستی ثبت نکردی."
    labels = {
        "pending": "⏳ در بررسی",
        "done": "✅ آماده شد",
        "rejected": "❌ این بار نشد",
    }
    title = pick_text("my_requests_title", context) or "🗂️ درخواست‌های من"
    lines = [title, ""]
    for row in rows:
        status = str(row.get("status") or "pending")
        lines.append(f"{labels.get(status, status)} • 🎬 «{row.get('anime_name') or ''}»")
        if row.get("note"):
            lines.append(f"📝 {row.get('note')}")
        lines.append(f"🕐 {fmt_tehran(row.get('created_at'))}")
    if total_pages > 1:
        lines.append(f"\nصفحه {page + 1}/{total_pages}")
    return _fit("\n".join(lines))


def support_keyboard() -> InlineKeyboardMarkup:
    """صفحه‌ی پشتیبانی: سؤالات پرتکرار + دکمه‌ی پیام به تیم.

    رنگ‌ها (قاعده‌ی مالک): سؤال‌ها و «پیام به تیم» آبی‌اند؛ فقط
    «🌿 پنل یونا» و «❌ بستن پنل» در ردیف بازگشت استثنا هستند.
    """
    rows = [
        [
            ib(
                f"❓ {question}",
                callback_data=f"yuna:sup_faq:{idx}",
                style="primary",
            )
        ]
        for idx, (question, _answer) in enumerate(SUPPORT_FAQ)
    ]
    rows.append(
        [ib("💬 پیام به تیم POP", callback_data="yuna:sup_new", style="primary")]
    )
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def support_faq_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                ib("💬 پیام به تیم POP", callback_data="yuna:sup_new", style="primary"),
                ib("🛟 همه سؤال‌ها", callback_data="yuna:sup", style="primary"),
            ],
            *_back_rows(),
        ]
    )


def support_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    intro = pick_text("support_open", context) or "🛟 پشتیبانی"
    faq_title = pick_text("support_faq_title", context) or "سؤال‌های پرتکرار:"
    return _fit(f"{intro}\n\n{faq_title}")


def support_faq_text(
    idx: int, context: Optional[ContextTypes.DEFAULT_TYPE] = None
) -> str:
    question, answer = SUPPORT_FAQ[idx]
    lead = pick_text("support_faq_open", context)
    prefix = f"{lead}\n\n" if lead else ""
    return _fit(f"{prefix}❓ {question}\n\n💡 {answer}")


def tips_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    """صفحهٔ فهرست «بدونید خوبه»: آغاز چرخان یونا + دعوت به انتخاب موضوع."""
    lead = pick_text("guide_open", context)
    intro = "💡 یه موضوع انتخاب کن تا ساده و خودمونی توضیحش بدم 🌿"
    return _fit(f"{lead}\n\n{intro}") if lead else _fit(intro)


def tips_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    """فهرست موضوع‌های «بدونید خوبه» — ۶ تا در هر صفحه (۲.۰.۶)."""
    total_pages = max(
        1, (len(GUIDE_TOPICS) + TIPS_PAGE_SIZE - 1) // TIPS_PAGE_SIZE
    )
    page = min(max(0, page), total_pages - 1)
    start = page * TIPS_PAGE_SIZE
    visible = GUIDE_TOPICS[start:start + TIPS_PAGE_SIZE]
    rows = [
        [
            ib(
                label,
                callback_data=f"yuna:tip:{page}:{key}",
                style="primary",
            )
        ]
        for key, label, _body in visible
    ]
    rows += _nav_rows(page, total_pages, "yuna:tips")
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def tip_topic_text(key: str) -> str:
    """متن یک موضوع از «بدونید خوبه» (یا فهرست اگر کلید نامعتبر بود)."""
    for topic_key, _label, body in GUIDE_TOPICS:
        if topic_key == key:
            return _fit(body)
    return tips_text(None)


def tip_topic_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    """بازگشت از صفحهٔ موضوع به همان صفحهٔ فهرست «بدونید خوبه»."""
    rows = [
        [
            ib(
                "💡 بدونید خوبه",
                callback_data=f"yuna:tips:{page}",
                style="primary",
            )
        ]
    ]
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


# ---------------------------------------------------------------------------
# لایت ناول یونا (۲.۰.۸): فعلاً صفحهٔ توضیحات + رأی علاقه‌مندی
# ---------------------------------------------------------------------------

# کلید رأی، برچسب دکمه و برچسب متنی (فارسی اول) هر انتخاب
LIGHT_NOVEL_VOTE_OPTIONS = (
    ("love_soon", "🔥 زودتر بیاد", "زودتر بیاد، خیلی دوست دارم"),
    ("like", "💚 دوست دارم بیاد", "دوست دارم بیاد"),
    ("idc", "😐 برام مهم نیست", "برام مهم نیست"),
    ("dislike", "🙅 دوست ندارم بیاد", "دوست ندارم بیاد"),
)
LIGHT_NOVEL_VOTE_KEYS = {key for key, _btn, _txt in LIGHT_NOVEL_VOTE_OPTIONS}
LIGHT_NOVEL_VOTE_LABELS = {key: txt for key, _btn, txt in LIGHT_NOVEL_VOTE_OPTIONS}


def light_novel_text(
    vote: Optional[str] = None,
    counts: Optional[Dict[str, int]] = None,
) -> str:
    """متن صفحهٔ لایت ناول: توضیح + رأی تو + شمارش رأی‌ها (با فاصله)."""
    counts = counts or {}
    lines = [
        "📚 لایت ناول یونا 🐾",
        "",
        "لایت ناول یونا هنوز آماده نشده رفیق 🌿",
        "",
        "• لایت ناول نسخهٔ نوشتاری داستان انیمه‌ست و تصویرهایش گاه‌به‌گاه میان صفحه‌ها می‌آیند.",
        "",
        "• فهرست سایت‌ها و فایل‌های هر چپتر و ولوم وقتی آماده شد همین‌جا می‌آید تا راحت پیداشان کنی.",
        "",
        "• نظرت رو با دکمه‌های پایین بگو؛ رأیت رو هر وقت خواستی می‌تونی عوض کنی.",
    ]
    if vote in LIGHT_NOVEL_VOTE_LABELS:
        lines += ["", f"• رأی تو: {LIGHT_NOVEL_VOTE_LABELS[vote]} ✅"]
    lines += ["", "📊 رأی‌های تا اینجا:"]
    for key, _btn, txt in LIGHT_NOVEL_VOTE_OPTIONS:
        lines += ["", f"• {txt}: {int(counts.get(key, 0))} نفر"]
    lines += ["", "🐾 مرسی که نظرت رو گفتی رفیق 🌿"]
    return _fit("\n".join(lines))


def light_novel_keyboard(vote: Optional[str] = None) -> InlineKeyboardMarkup:
    """دکمه‌های رأی لایت ناول — هر انتخاب در ردیف خودش؛ رأی فعلی با ✅."""
    rows = [
        [
            ib(
                f"✅ {btn}" if vote == key else btn,
                callback_data=f"yuna:lnovel_vote:{key}",
                style="primary",
            )
        ]
        for key, btn, _txt in LIGHT_NOVEL_VOTE_OPTIONS
    ]
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


async def _render_light_novel(update: Update, context, user_id: int) -> None:
    """صفحهٔ لایت ناول با رأی فعلی کاربر و شمارش رأی‌ها."""
    try:
        vote = db.get_light_novel_vote(user_id)
        counts = db.get_light_novel_vote_counts()
    except Exception:  # noqa: BLE001 — رأی نباید پنل را بشکند
        vote, counts = None, {}
    await _show(
        update, context, light_novel_text(vote, counts), light_novel_keyboard(vote)
    )


# ---------------------------------------------------------------------------
# نمایش پنل (یک پیام: عکس + کپشن، ویرایش درجا)
# ---------------------------------------------------------------------------
async def _show(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    markup: Optional[InlineKeyboardMarkup],
) -> bool:
    state = _state(context)
    chat = update.effective_chat
    query = update.callback_query
    if chat is None and query is not None and query.message is not None:
        chat = query.message.chat
    if chat is None:
        return False
    chat_id = chat.id

    msg_ref = state.get("msg")
    if msg_ref:
        cid, mid = msg_ref
        try:
            if state.get("is_photo"):
                await context.bot.edit_message_caption(
                    chat_id=cid,
                    message_id=mid,
                    caption=_fit(text),
                    reply_markup=markup,
                )
            else:
                await context.bot.edit_message_text(
                    chat_id=cid,
                    message_id=mid,
                    text=_fit(text, 4096),
                    reply_markup=markup,
                )
            return True
        except TelegramError as err:
            logger.info("ویرایش پیام پنل یونا ممکن نشد: %s", err)

    sent = None
    # ۲.۰.۵: بنر پنل از بین عکس‌های موجود رندوم انتخاب می‌شود
    _photo_choices = [p for p in _PANEL_PHOTOS if os.path.isfile(p)]
    _banner_path = random.choice(_photo_choices) if _photo_choices else None
    if not msg_ref and _banner_path:
        try:
            with open(_banner_path, "rb") as photo_file:
                sent = await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=photo_file,
                    caption=_fit(text),
                    reply_markup=markup,
                )
        except TelegramError as err:
            logger.info("ارسال عکس پنل یونا ناموفق بود: %s", err)
            sent = None
    if sent is None:
        sent = await context.bot.send_message(
            chat_id=chat_id,
            text=_fit(text, 4096),
            reply_markup=markup,
        )

    state["msg"] = (chat_id, sent.message_id)
    state["is_photo"] = bool(getattr(sent, "photo", None))
    _set_state(context, state)
    return True


async def _show_with_banner(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    markup: Optional[InlineKeyboardMarkup],
    photo_path: Optional[str],
) -> bool:
    """۲.۰.۵: مثل `_show` ولی عکس پیام پنل با بنر داده‌شده عوض می‌شود
    (برای صفحهٔ فصلی «انیمه‌های این فصل»). اگر ویرایش مدیا ممکن نبود،
    رفتار عادی `_show` (ویرایش کپشن/ارسال تازه) ادامه پیدا می‌کند."""
    if not photo_path or not os.path.isfile(photo_path):
        return await _show(update, context, text, markup)
    state = _state(context)
    msg_ref = state.get("msg")
    if msg_ref and state.get("is_photo"):
        chat_id, message_id = msg_ref
        try:
            with open(photo_path, "rb") as photo_file:
                await context.bot.edit_message_media(
                    chat_id=chat_id,
                    message_id=message_id,
                    media=InputMediaPhoto(
                        media=photo_file, caption=_fit(text)
                    ),
                    reply_markup=markup,
                )
            return True
        except TelegramError as err:
            logger.info("تعویض بنر پیام پنل یونا ممکن نشد: %s", err)
    if not msg_ref:
        chat = update.effective_chat
        query = update.callback_query
        if chat is None and query is not None and query.message is not None:
            chat = query.message.chat
        if chat is not None:
            try:
                with open(photo_path, "rb") as photo_file:
                    sent = await context.bot.send_photo(
                        chat_id=chat.id,
                        photo=photo_file,
                        caption=_fit(text),
                        reply_markup=markup,
                    )
                state["msg"] = (chat.id, sent.message_id)
                state["is_photo"] = True
                _set_state(context, state)
                return True
            except TelegramError as err:
                logger.info("ارسال بنر پنل یونا ناموفق بود: %s", err)
    return await _show(update, context, text, markup)


async def open_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """خانه‌ی پنل یونا را نشان می‌دهد (ویرایش اگر باز است، وگرنه عکس تازه)."""
    user = update.effective_user
    if not user:
        return
    track_user(update)
    text = home_text(user.id, context)
    try:
        proactive = db.get_yuna_proactive(user.id)
    except Exception:  # noqa: BLE001
        proactive = True
    # فاز ۴: دکمهٔ «▶️ قسمت بعد» فقط وقتی کاندید هوشمند هست
    continue_label = None
    candidate = _continue_candidate(user.id)
    if candidate:
        continue_label = _trim_label(candidate["anime_name"], 28)
    await _show(
        update, context, text, home_keyboard(proactive, continue_label)
    )


async def _close_panel_message(
    context: ContextTypes.DEFAULT_TYPE,
    msg_ref: Any,
    is_photo: bool,
) -> None:
    """بستن واقعی یک پیام پنل قبلی (دکمه‌ها حذف و متن بسته‌شدن می‌آید)."""
    try:
        chat_id, message_id = msg_ref
    except (TypeError, ValueError):
        return
    text = pick_text("panel_closed", context) or "🌿 پنل بسته شد."
    try:
        if is_photo:
            await context.bot.edit_message_caption(
                chat_id=chat_id, message_id=message_id,
                caption=_fit(text), reply_markup=None,
            )
        else:
            await context.bot.edit_message_text(
                chat_id=chat_id, message_id=message_id,
                text=_fit(text, 4096), reply_markup=None,
            )
    except TelegramError as err:
        # پیام قدیمی/حذف‌شده: بازشدن پنل تازه نباید جلویش گرفته شود
        logger.info("بستن پنل قبلی یونا ممکن نشد: %s", err)


async def open_fresh_panel(
    update: Update, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """بازشدن تازه‌ی پنل (تریگر اسم یا لینک مستقیم): پنل قبلی بسته می‌شود.

    فقط یک پنل یونا در هر لحظه زنده است؛ هر بار که کاربر اسم یونا را
    می‌نویسد یا روی لینک مستقیم می‌زند، پنل قبلی بسته و پنل تازه‌ای
    با عکس/خوشامد چرخان ساخته می‌شود.
    """
    old_state = _state(context)
    old_ref = old_state.get("msg")
    old_is_photo = bool(old_state.get("is_photo"))
    try:
        context.user_data.pop(PANEL_KEY, None)
        context.user_data.pop("group_panel", None)
    except Exception:  # noqa: BLE001
        pass
    if old_ref:
        await _close_panel_message(context, old_ref, old_is_photo)
    await open_panel(update, context)


async def yuna_trigger(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """تریگر متنی «یونا» — بعد از مکالمه‌ها ثبت می‌شود (رجوع به application)."""
    message = update.effective_message
    if not message or not update.effective_user:
        return
    if not _is_yuna_trigger(message.text or ""):
        return
    await open_fresh_panel(update, context)


def _item(state: Dict[str, Any], key: str, raw_idx: str) -> Optional[Dict[str, Any]]:
    try:
        idx = int(raw_idx)
    except (TypeError, ValueError):
        return None
    items = state.get(key) or []
    if 0 <= idx < len(items) and isinstance(items[idx], dict):
        return items[idx]
    return None


def _continue_candidate(user_id: int) -> Optional[Dict[str, Any]]:
    """فاز ۴ «ادامه بده هوشمند»: اگر آخرین دانلود کاربر انیمهٔ درحال پخشِ
    فعالی باشد و قسمت بعدی‌اش در همان فصل موجود باشد، کاندید برمی‌گردد:
    {ongoing_id, anime_name, season_num, part_num, anime_type, quality,
    next_episode}."""
    try:
        last = db.get_last_download(user_id)
    except Exception:  # noqa: BLE001 — خانهٔ پنل نباید بشکند
        logger.debug("خواندن آخرین دانلود ناموفق بود", exc_info=True)
        return None
    if not last or not last.get("ongoing_anime_id"):
        return None
    ongoing_id = int(last["ongoing_anime_id"])
    try:
        ongoing = db.get_ongoing_anime(ongoing_id)
        if not ongoing or (ongoing.get("status") or "active") != "active":
            return None
        eps = parse_id_list(last.get("episode_range") or "", allow_zero=True) or []
        if not eps:
            return None
        next_ep = max(eps) + 1
        group = {
            "anime_name": last.get("anime_name") or "",
            "season_num": last.get("season_num") or "",
            "part_num": last.get("part_num") or "",
            "anime_type": last.get("anime_type") or "",
        }
        qualities_ok = []
        for q in db.get_group_qualities(group) or []:
            quality = q.get("quality") or ""
            for item in db.get_group_episodes(group, quality) or []:
                ep_ids = (
                    parse_id_list(item.get("episode_range") or "", allow_zero=True)
                    or []
                )
                if next_ep in ep_ids:
                    qualities_ok.append(quality)
                    break
        if not qualities_ok:
            return None
        last_quality = last.get("quality") or ""
        quality = last_quality if last_quality in qualities_ok else qualities_ok[0]
    except Exception:  # noqa: BLE001
        logger.debug("محاسبهٔ قسمت بعد ناموفق بود", exc_info=True)
        return None
    return {
        "ongoing_id": ongoing_id,
        "anime_name": group["anime_name"],
        "season_num": group["season_num"],
        "part_num": group["part_num"],
        "anime_type": group["anime_type"],
        "quality": quality,
        "next_episode": next_ep,
    }


async def _open_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    row: Dict[str, Any],
) -> None:
    link = db.get_or_create_group_link(
        row.get("anime_name") or "",
        row.get("season_num") or "",
        row.get("part_num") or "",
        row.get("anime_type") or "",
    )
    await deliver_group_panel(update, context, link["share_code"])


async def _render_history(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
) -> None:
    total_groups = db.count_user_history(user_id)
    total_pages = max(1, (total_groups + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)

    state = _state(context)
    if total_groups == 0:
        state["hist_items"] = []
        state["hist_page"] = 0
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("history_empty", context),
            back_keyboard(),
        )
        return

    rows = db.get_user_history(
        user_id, HISTORY_PAGE_SIZE, page * HISTORY_PAGE_SIZE
    )
    items: List[Tuple[Dict[str, Any], bool]] = []
    for row in rows:
        is_fav = db.is_user_favorite(
            user_id,
            row.get("anime_name") or "",
            row.get("season_num") or "",
            row.get("part_num") or "",
            row.get("anime_type") or "",
        )
        items.append((row, is_fav))

    state["hist_items"] = [row for row, _ in items]
    state["hist_page"] = page
    _set_state(context, state)

    totals = db.get_user_download_totals(user_id)
    await _show(
        update,
        context,
        history_text(rows, page, total_pages, totals, context),
        history_keyboard(items, page, total_pages),
    )


# ---------------------------------------------------------------------------
# فاز ۳: «📺 انیمه‌های این فصل» — عنوان‌های درحال پخش به تفکیک روز پخش
# ---------------------------------------------------------------------------
# فاز ۳ اصلاحیه/فاز ۵: فصل و سال جاری (تنظیم ادمین در هاب یونا)
# token ⇒ (نام فارسی، نام انگلیسی، ایموجی پانویس، ایموجی سربرگ)
SEASON_TOKENS = {
    "winter": ("زمستان", "Winter", "☃️", "❄️"),
    "spring": ("بهار", "Spring", "🍀", "🍀"),
    "summer": ("تابستان", "Summer", "☀️", "☀️"),
    "fall": ("پاییز", "Fall", "🍂", "🍂"),
}
_FA_DIGITS_TABLE = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _to_fa_digits(text: Any) -> str:
    return str(text or "").translate(_FA_DIGITS_TABLE)


def _current_season() -> Optional[Dict[str, str]]:
    """فصل/سال جاریِ تنظیم‌شده توسط ادمین یا None (تنظیم نشده)."""
    token = str(db.get_setting("current_season") or "").strip()
    if token not in SEASON_TOKENS:
        return None
    fa, en, emoji, header_emoji = SEASON_TOKENS[token]
    return {
        "token": token,
        "fa": fa,
        "en": en,
        "emoji": emoji,
        "header_emoji": header_emoji,
        "year": str(db.get_setting("current_season_year") or "").strip(),
    }


def _season_header(day_label: str) -> str:
    """سربرگ صفحه روز: با فصل جاری «❄️ انیمه‌های دوشنبه | زمستان ۲۰۲۷»،
    بدون آن همان متن قدیمی فاز ۳."""
    cs = _current_season()
    if not cs:
        return f"📺 انیمه‌های {day_label} این فصل:"
    text = f"{cs['header_emoji']} انیمه‌های {day_label} | {cs['fa']}"
    if cs["year"]:
        text += f" {_to_fa_digits(cs['year'])}"
    return text


def _season_footer() -> str:
    """پانویس فصل زیر متن دستی روز: «☃️ Winter 2027» (خالی اگر تنظیم نیست)."""
    cs = _current_season()
    if not cs:
        return ""
    text = f"{cs['emoji']} {cs['en']}"
    if cs["year"]:
        text += f" {cs['year']}"
    return text


def season_days_keyboard() -> InlineKeyboardMarkup:
    """چیدمان روزها (درخواست مالک): فارسی از راست — شنبه سمت راست.

    ردیف ۱ آبی (شنبه راست)، ردیف ۲ سبز، ردیف ۳ آبی، ردیف ۴ فقط جمعه
    (سبز)، ردیف ۵ «انیمه‌های با زمان پخش نامشخص» (آبی). در کیبورد تلگرام اولین
    دکمه چپ است؛ برای راست‌چین‌کردن هر جفت، ترتیب برعکس داده می‌شود.
    """
    def _day(idx: int, style: str):
        return ib(
            AIRING_DAYS[idx],
            callback_data=f"yuna:season_day:{idx}:0",
            style=style,
        )

    rows = [
        [_day(1, "primary"), _day(0, "primary")],    # یکشنبه | شنبه(راست)
        [_day(3, "success"), _day(2, "success")],    # سه‌شنبه | دوشنبه(راست)
        [_day(5, "primary"), _day(4, "primary")],    # پنجشنبه | چهارشنبه(راست)
        [_day(6, "success")],                        # جمعه (تکی)
        [
            ib(
                "🕐 انیمه‌های با زمان پخش نامشخص",
                callback_data="yuna:season_day:7:0",
                style="primary",
            )
        ],
    ]
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def _season_title_label(row: Dict[str, Any]) -> str:
    label = str(row.get("anime_name") or "")
    season = str(row.get("season_num") or "").strip()
    part = str(row.get("part_num") or "").strip()
    if season:
        label += f" — فصل {season}"
    if part:
        label += f" پارت {part}" if season else f" — پارت {part}"
    return label


def season_day_text(
    rows_page: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    total: int,
    day_label: str,
    context,
) -> str:
    lines = [
        _season_header(day_label),
        "",
    ]
    if not rows_page:
        lines.append(
            pick_text("season_day_empty", context)
            or "برای این روز هنوز انیمه‌ای ثبت نشده 🌿"
        )
        return "\n".join(lines)
    base = page * SEASON_PAGE_SIZE
    for offset, row in enumerate(rows_page):
        if offset:
            lines.append("")
        lines.append(f"{base + offset + 1}. {row.get('anime_name') or ''}")
        season = str(row.get("season_num") or "").strip()
        part = str(row.get("part_num") or "").strip()
        meta = []
        if season:
            meta.append(f"فصل {season}")
        if part:
            meta.append(f"پارت {part}")
        if meta:
            lines.append(f"   {' • '.join(meta)}")
    lines += ["", f"📄 صفحه {page + 1} از {total_pages} • {total} عنوان"]
    return "\n".join(lines)


def season_day_keyboard(
    rows_page: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    day_idx: int,
    back_to_day: bool = False,
    subscribed_ids: Optional[set] = None,
) -> InlineKeyboardMarkup:
    subscribed_ids = subscribed_ids or set()
    rows = []
    for row in rows_page:
        ongoing_id = int(row.get("id") or 0)
        is_sub = ongoing_id in subscribed_ids
        rows.append(
            [
                ib(
                    _trim_label(_season_title_label(row)),
                    callback_data=f"yuna:season_open:{ongoing_id}",
                    style="primary",
                ),
                # فاز ۴: تاگل اشتراک اعلان قسمت جدید
                ib(
                    "🔔 فعاله ✅" if is_sub else "🔔 خبرم کن",
                    callback_data=(
                        f"yuna:season_sub:{day_idx}:{page}:{ongoing_id}"
                    ),
                    style="success" if is_sub else "primary",
                ),
            ]
        )
    rows += _nav_rows(page, total_pages, f"yuna:season_cov:{day_idx}")
    if back_to_day:
        rows.append(
            [
                ib(
                    "◀️ بازگشت به روز",
                    callback_data=f"yuna:season_day:{day_idx}:0",
                    style="primary",
                )
            ]
        )
    else:
        rows.append(
            [ib("📺 همهٔ روزها", callback_data="yuna:season", style="primary")]
        )
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def _trim_label(text: str, limit: int = 40) -> str:
    """برش متن آماده برای برچسب دکمه (نسخهٔ متنی — با `_short_title`
    ردیفیِ بالای فایل اشتباه نشود؛ سایه‌اندازی قبلی باعث نمایش
    دیکشنری خام در دکمه‌های تاریخچه/علاقه‌مندی می‌شد)."""
    text = str(text or "")
    return text[: limit - 1] + "…" if len(text) > limit else text


def _season_day_value(idx: int) -> str:
    idx = min(max(0, int(idx)), 7)
    return AIRING_DAYS[idx] if idx < 7 else ""


def _season_day_label(idx: int) -> str:
    idx = min(max(0, int(idx)), 7)
    return AIRING_DAYS[idx] if idx < 7 else "انیمه‌های با زمان پخش نامشخص"


async def _render_season_day(
    update: Update,
    context,
    day_idx: int,
    page: int = 0,
) -> None:
    """صفحه‌ی یک روز: اگر ادمین متن دستی گذاشته باشد همان متن + دو دکمه‌ی
    «📥 درخواست انیمه» و «📺 انیمه‌هایی که پوشش می‌دیم»؛ وگرنه مستقیم
    فهرست تحت پوشش (رفتار فاز ۳)."""
    day_idx = min(max(0, int(day_idx)), 7)
    day_value = _season_day_value(day_idx)
    note = db.get_season_day_note(day_value)
    if not note:
        await _render_season_covered(update, context, day_idx, page)
        return
    day_label = _season_day_label(day_idx)
    covered_total = len(db.get_ongoing_by_airing_day(day_value))
    # متن: سربرگ فصل + متن دستی ادمین + پانویس «☃️ Winter 2027» (با فاصله)
    text_parts = [_season_header(day_label), "", note]
    footer = _season_footer()
    if footer:
        text_parts += ["", footer]
    text = "\n".join(text_parts)
    # چیدمان (درخواست مالک): «📥 درخواست انیمه» سمت چپِ «همهٔ روزها» —
    # در کیبورد تلگرام دکمهٔ اول چپ است، پس ترتیب کد: درخواست، همهٔ روزها
    keyboard = InlineKeyboardMarkup(
        [
            [
                ib(
                    f"📺 انیمه‌هایی که پوشش می‌دیم ({covered_total})",
                    callback_data=f"yuna:season_cov:{day_idx}:0",
                    style="primary",
                )
            ],
            [
                ib("📥 درخواست انیمه", callback_data="yuna:req", style="primary"),
                ib("📺 همهٔ روزها", callback_data="yuna:season", style="primary"),
            ],
        ]
        + _back_rows()
    )
    await _show(update, context, text, keyboard)


async def _render_season_covered(
    update: Update,
    context,
    day_idx: int,
    page: int = 0,
) -> None:
    """فهرست عنوان‌های تحت پوششِ یک روز (از جدول درحال‌پخش)."""
    day_idx = min(max(0, int(day_idx)), 7)
    day_label = _season_day_label(day_idx)
    day_value = _season_day_value(day_idx)
    rows = db.get_ongoing_by_airing_day(day_value)
    total = len(rows)
    total_pages = max(1, (total + SEASON_PAGE_SIZE - 1) // SEASON_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)
    rows_page = rows[page * SEASON_PAGE_SIZE:(page + 1) * SEASON_PAGE_SIZE]
    has_note = bool(db.get_season_day_note(day_value))
    # فاز ۴: وضعیت اشتراک برای برچسب زنگوله‌ها
    subscribed_ids = set()
    user = update.effective_user
    if user:
        try:
            subscribed_ids = {
                int(r["id"])
                for r in db.get_user_subscriptions(user.id)
            }
        except Exception:  # noqa: BLE001
            subscribed_ids = set()
    await _show(
        update,
        context,
        season_day_text(rows_page, page, total_pages, total, day_label, context),
        season_day_keyboard(
            rows_page, page, total_pages, day_idx,
            back_to_day=has_note, subscribed_ids=subscribed_ids,
        ),
    )


async def _render_subs(
    update: Update,
    context,
    user_id: int,
    page: int = 0,
) -> None:
    """فاز ۴: بخش «🔔 اعلان‌های من» — کلید کلی + فهرست دنبال‌شده‌ها."""
    enabled = db.get_ongoing_notifications(user_id)
    all_rows = db.get_user_subscriptions(user_id)
    total = len(all_rows)
    total_pages = max(1, (total + SEASON_PAGE_SIZE - 1) // SEASON_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)
    rows_page = all_rows[page * SEASON_PAGE_SIZE:(page + 1) * SEASON_PAGE_SIZE]

    lines = [
        "🔔 اعلان‌های من",
        "",
        "وقتی قسمت جدید انیمه‌ای که دنبال می‌کنی بیاد، خبرت می‌کنم 🌿",
        "",
    ]
    if not rows_page:
        lines.append(
            pick_text("subs_empty", context)
            or "🔔 هنوز هیچ انیمه‌ای رو دنبال نمی‌کنی 🌿"
        )
    else:
        base = page * SEASON_PAGE_SIZE
        for offset, row in enumerate(rows_page):
            lines.append(f"{base + offset + 1}. {_season_title_label(row)}")
        lines += ["", f"📄 صفحه {page + 1} از {total_pages} • {total} عنوان دنبال‌شده"]

    # درخواست مالک: کلید کلی همیشه سبز می‌ماند (حتی خاموش)؛ حذف آبی است
    rows = [
        [
            ib(
                "🔔 اعلان قسمت جدید: روشن ✅" if enabled else "🔕 اعلان قسمت جدید: خاموش",
                callback_data=f"yuna:subs_toggle:{page}",
                style="success",
            )
        ]
    ]
    for row in rows_page:
        ongoing_id = int(row.get("id") or 0)
        rows.append(
            [
                ib(
                    _trim_label(_season_title_label(row)),
                    callback_data=f"yuna:season_open:{ongoing_id}",
                    style="primary",
                ),
                ib(
                    "🗑️ حذف",
                    callback_data=f"yuna:subs_del:{page}:{ongoing_id}",
                    style="primary",
                ),
            ]
        )
    rows += _nav_rows(page, total_pages, "yuna:subs")
    rows += _back_rows()
    await _show(update, context, "\n".join(lines), InlineKeyboardMarkup(rows))


# ---------------------------------------------------------------------------
# فاز ۵: بخش خانوادگی، بازی حدس انیمه، آمار شخصی
# ---------------------------------------------------------------------------
async def _render_family(update: Update, context, page: int = 0) -> None:
    # ۲.۰.۳: لیست بر اساس «نام انیمه» است (نه هر فصل جدا) و کلیک روی
    # انیمه فقط فصل ۱ را می‌فرستد — یا اگر فقط فیلم دارد، همان فیلم را.
    total = db.count_family_animes()
    total_pages = max(1, (total + FAMILY_PAGE_SIZE - 1) // FAMILY_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)
    rows = db.list_family_animes(
        limit=FAMILY_PAGE_SIZE, offset=page * FAMILY_PAGE_SIZE
    )
    lines = [
        "👨‍👩‍👧 انیمه‌های خانوادگی",
        "",
        "این‌ها رو می‌تونی با خیال راحت با خانواده ببینی 🌿 یکی رو انتخاب کن:",
        "",
    ]
    if not rows:
        lines.append(
            pick_text("family_empty", context)
            or "👨‍👩‍👧 فعلاً انیمهٔ خانوادگی‌ای ثبت نشده 🌿"
        )
    else:
        base = page * FAMILY_PAGE_SIZE
        for offset, row in enumerate(rows):
            lines.append(
                f"{base + offset + 1}. "
                f"{row.get('display_name') or row.get('anime_name') or ''}"
            )
        lines += ["", f"📄 صفحه {page + 1} از {total_pages} • {total} عنوان"]
    keyboard_rows = []
    for idx, row in enumerate(rows):
        # ۲.۰.۴: کلیک روی انیمه صفحهٔ آثارش را نشان می‌دهد (مثل غافلگیری)؛
        # انیمهٔ تک‌اثر (فقط یک سینمایی/فصل) مستقیم همان را می‌فرستد.
        keyboard_rows.append(
            [
                ib(
                    _trim_label(
                        row.get("display_name") or row.get("anime_name") or ""
                    ),
                    callback_data=f"yuna:family_anime:{page}:{idx}",
                    style="primary",
                )
            ]
        )
    keyboard_rows += _nav_rows(page, total_pages, "yuna:family")
    keyboard_rows += _back_rows()
    await _show(
        update, context, "\n".join(lines), InlineKeyboardMarkup(keyboard_rows)
    )


def _family_work_label(work: Dict[str, Any]) -> str:
    """برچسب کوتاه یک اثر از انیمهٔ خانوادگی (فصل/پارت/سینمایی)."""
    season = str(work.get("season_num") or "").strip()
    part = str(work.get("part_num") or "").strip()
    if (work.get("anime_type") or "") == "سینمایی":
        return f"🎞️ سینمایی شماره {part}" if part else "🎞️ سینمایی"
    label = f"🎬 فصل {season}" if season else "🎬 سریالی"
    if part:
        label += f" — پارت {part}" if season else f" پارت {part}"
    return label


async def _render_family_detail(
    update: Update, context, entry: Dict[str, Any], page: int = 0
) -> None:
    """۲.۰.۴: صفحهٔ آثار یک انیمهٔ خانوادگی (مثل غافلگیری) — آثار
    فهرست می‌شوند و دکمهٔ اصلی فصل اول (یا هدف اول) را می‌فرستد."""
    display = entry.get("display_name") or entry.get("anime_name") or ""
    works = entry.get("works") or []
    lines = [
        f"👨‍👩‍👧 {display}",
        "",
        pick_text("family_others_title", context)
        or "📚 این اثرهای دیگه هم از این انیمه موجوده:",
        "",
    ]
    for offset, work in enumerate(works):
        if offset:
            lines.append("")
        lines.append(f"{offset + 1}. {_family_work_label(work)}")
    target = works[0] if works else {}
    if (target.get("anime_type") or "") == "سینمایی":
        send_label = "🎞️ ارسال سینمایی"
    elif str(target.get("season_num") or "").strip() == "1":
        send_label = "📺 ارسال فصل اول"
    else:
        send_label = f"📺 ارسال {_family_work_label(target)}"
    keyboard_rows = [
        [
            ib(
                send_label,
                callback_data=f"yuna:family_open:{entry.get('share_code')}",
                style="primary",
            )
        ],
        [
            ib(
                "👨‍👩‍👧 بازگشت به خانوادگی",
                callback_data=f"yuna:family:{page}",
                style="primary",
            )
        ],
    ]
    keyboard_rows += _back_rows()
    await _show(
        update, context, "\n".join(lines), InlineKeyboardMarkup(keyboard_rows)
    )


async def _render_game(update: Update, context, user_id: int) -> None:
    rnd = None
    try:
        rnd = db.get_game_round()
    except Exception:  # noqa: BLE001
        logger.debug("ساخت دور بازی ناموفق بود", exc_info=True)
    if not rnd:
        await _show(
            update,
            context,
            "🎮 فعلاً خلاصه‌ای برای بازی نیست 🌿 یه سر دیگه بزن 🐾",
            back_keyboard(),
        )
        return
    summary = rnd["summary"]
    options = rnd["options"]
    answer_idx = options.index(rnd["answer"])
    state = _state(context)
    state["game"] = {
        "options": options,
        "answer_idx": answer_idx,
        "anime_name": summary.get("anime_name") or "",
        "season_num": summary.get("season_num") or "",
        "part_num": summary.get("part_num") or "",
        "picked": False,
    }
    _set_state(context, state)

    summary_text = str(summary.get("summary_text") or "").strip()
    if len(summary_text) > 700:
        summary_text = summary_text[:697].rstrip() + "…"
    template = (
        pick_text("game_intro", context)
        or "🎮 این خلاصه مال کدوم انیمه‌ست؟\n\n{summary}"
    )
    intro = template.replace("{summary}", summary_text)
    stats = db.get_user_game_stats(user_id)
    text = (
        f"{intro}\n\n"
        f"🏆 امتیاز: {stats['score']} • 🔥 زنجیره: {stats['streak']} "
        f"(بهترین: {stats['best']})"
    )
    rows = [
        [
            ib(
                _trim_label(str(option), 42),
                callback_data=f"yuna:game_pick:{idx}",
                style="primary",
            )
        ]
        for idx, option in enumerate(options)
    ]
    rows += _back_rows()
    await _show(update, context, text, InlineKeyboardMarkup(rows))


async def _render_stats(update: Update, context, user_id: int) -> None:
    stats = db.get_user_stats(user_id)
    game = db.get_user_game_stats(user_id)
    # ۲.۰.۳: «پرتکرارترین انیمه» حذف شد؛ رکورد روز، انیمه‌های یکتا،
    # سالگرد آشنایی، فصل‌های درحال پخش و رتبه‌ها آمدند (درخواست مالک).
    lines = [
        "📊 آمار من",
        "",
        f"📥 کل دانلودها: {stats['total_downloads']}",
        f"🗓 این ماه: {stats['month_downloads']}",
        f"📅 روزهای فعال: {stats['active_days']} روز",
        f"🎬 انیمه‌های یکتایی که دانلود کردی: {stats.get('unique_animes', 0)} تا",
    ]
    record = stats.get("record_day") or {}
    if record.get("count"):
        lines.append(
            f"🏅 رکورد دانلود در یک روز: {record['count']} فایل"
            f" ({record.get('date') or '؟'})"
        )
    else:
        lines.append("🏅 رکورد دانلود در یک روز: — (هنوز دانلودی نداری)")
    lines.append(
        f"👀 فصل‌های درحال پخشی که دنبال می‌کنی: "
        f"{stats.get('watching_count', 0)} تا"
    )
    lines += [
        "",
        f"⭐ علاقه‌مندی‌ها: {stats['favorites_count']}",
        f"📥 درخواست‌های انیمه: {stats['requests_count']}",
    ]
    joined = stats.get("joined_at") or ""
    if joined:
        years = _anniversary_years(joined)
        since = f" • {years} سال پیش" if years else ""
        lines.append(f"🎂 از {fmt_tehran(joined)} اینجایی{since}")
        if years:
            lines.append("🎉 هر سال روز سالگردت یه پیام قشنگ از یونا می‌گیری 🐾")
    rank = stats.get("download_rank") or {}
    if rank.get("rank") and stats["total_downloads"]:
        lines.append(
            f"🏆 رتبه‌ات بین کاربرها: #{rank['rank']} از {rank.get('total', 0)} کاربر"
        )
    lines += [
        "",
        f"🎮 بازی حدس: امتیاز {game['score']} • بهترین زنجیره {game['best']}",
    ]
    game_rank = stats.get("game_rank") or {}
    if game_rank.get("rank") and game["score"]:
        lines.append(
            f"🏮 رتبه‌ات در بازی حدس: #{game_rank['rank']} "
            f"از {game_rank.get('total', 0)} بازیکن"
        )
    await _show(update, context, "\n".join(lines), back_keyboard())


def _anniversary_years(first_seen: Any) -> int:
    """تعداد سال‌های کامل گذشته از اولین آشنایی کاربر با ربات (۰ = تازه)."""
    try:
        from datetime import datetime

        joined = datetime.strptime(str(first_seen)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return 0
    from datetime import date as _date

    today = _date.today()
    years = today.year - joined.year
    if (today.month, today.day) < (joined.month, joined.day):
        years -= 1
    return max(0, years)


async def _render_favorites(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
) -> None:
    total = db.count_user_favorites(user_id)
    total_pages = max(1, (total + FAVORITES_PAGE_SIZE - 1) // FAVORITES_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)

    state = _state(context)
    if total == 0:
        state["fav_items"] = []
        state["fav_page"] = 0
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("favorite_empty", context),
            back_keyboard(),
        )
        return

    rows = db.get_user_favorites(
        user_id, FAVORITES_PAGE_SIZE, page * FAVORITES_PAGE_SIZE
    )
    state["fav_items"] = rows
    state["fav_page"] = page
    _set_state(context, state)
    await _show(
        update,
        context,
        favorites_text(rows, page, total_pages, context),
        favorites_keyboard(rows, page, total_pages),
    )


async def _notify_admins_new_request(
    context: ContextTypes.DEFAULT_TYPE, request_row: Dict[str, Any]
) -> None:
    """اطلاع مالک/ادمین‌ها از درخواست تازه (الگوی اطلاع گزارش R50)."""
    requester = (
        f"@{request_row.get('username')}"
        if request_row.get("username")
        else f"کاربر {request_row.get('user_id')}"
    )
    note = (
        f"📥 درخواست انیمه‌ی تازه #{request_row.get('id')}\n"
        f"🎬 «{request_row.get('anime_name') or ''}»\n"
        f"👤 درخواست‌کننده: {requester}"
    )
    if request_row.get("note"):
        note += f"\n📝 یادداشت: {request_row.get('note')}"
    markup = InlineKeyboardMarkup(
        [
            [
                ib(
                    "📥 مشاهده درخواست",
                    callback_data=f"yadmin:req:{request_row.get('id')}",
                    style="primary",
                )
            ]
        ]
    )
    for admin_id in dict.fromkeys(
        [config.OWNER_ID] + list(config.ADMIN_IDS or [])
    ):
        if not admin_id:
            continue
        try:
            await context.bot.send_message(admin_id, note, reply_markup=markup)
        except TelegramError:
            logger.debug("اطلاع درخواست تازه به %s نرسید", admin_id)


async def _notify_admins_new_ticket(
    context: ContextTypes.DEFAULT_TYPE,
    ticket_row: Dict[str, Any],
    is_followup: bool = False,
    question_text: Optional[str] = None,
) -> None:
    """اطلاع مالک/ادمین‌ها از تیکت تازه یا سؤال بعدی در همان تیکت.

    برای سؤال بعدی (اصلاحیه‌ی ب۴) متن سؤال تازه فرستاده می‌شود، نه
    متن اولین سؤال تیکت؛ دکمه‌ی مشاهده همان تیکت است تا ادمین از
    لیست سؤال‌ها انتخاب کند جواب کدام را بدهد.
    """
    requester = (
        f"@{ticket_row.get('username')}"
        if ticket_row.get("username")
        else f"کاربر {ticket_row.get('user_id')}"
    )
    question = str(question_text or ticket_row.get("text") or "")
    if len(question) > 500:
        question = question[:499].rstrip() + "…"
    head = (
        f"🛟 سؤال تازه در تیکت #{ticket_row.get('id')}"
        if is_followup
        else f"🛟 تیکت پشتیبانی تازه #{ticket_row.get('id')}"
    )
    note = f"{head}\n👤 {requester}\n\n{question}"
    markup = InlineKeyboardMarkup(
        [
            [
                ib(
                    "🛟 مشاهده تیکت",
                    callback_data=f"yadmin:sup:{ticket_row.get('id')}",
                    style="primary",
                )
            ]
        ]
    )
    for admin_id in dict.fromkeys(
        [config.OWNER_ID] + list(config.ADMIN_IDS or [])
    ):
        if not admin_id:
            continue
        try:
            await context.bot.send_message(admin_id, note, reply_markup=markup)
        except TelegramError:
            logger.debug("اطلاع تیکت تازه به %s نرسید", admin_id)


# ---------------------------------------------------------------------------
# فاز ب۵: پیام‌های گاه‌به‌گاه یونا + معرفی پنل بعد از اولین دانلود
# ---------------------------------------------------------------------------
PROACTIVE_DAILY_CAP = 30  # تصمیم مالک (بند ۰.۶): حداکثر ۳۰ نفر در روز
PROACTIVE_INTERVAL_CHOICES = (7, 10, 14, 30)  # روز؛ پیش‌فرض ۱۰
STICKER_PERCENT_CHOICES = (0, 20, 50, 80, 100)  # درصد ارسال استیکر؛ پیش‌فرض ۵۰


def _setting_bool(key: str, default: bool) -> bool:
    try:
        value = db.get_setting(key, default)
    except Exception:  # noqa: BLE001 — تنظیمات نباید حلقه را بشکند
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on", "روشن", "فعال")
    return default


def proactive_settings() -> Dict[str, Any]:
    """تنظیمات پیام گاه‌به‌گاه از جدول settings (پنل تنظیمات مالک).

    کلیدها: yuna_proactive_enabled (پیش‌فرض روشن)،
    yuna_proactive_interval_days (یکی از ۷/۱۰/۱۴/۳۰، پیش‌فرض ۱۰)،
    yuna_sticker_file_id (استیکر پیش‌فرض قدیمی، اختیاری)،
    yuna_sticker_percent (درصد ارسال استیکر در پیام گاه‌به‌گاه؛
    پیش‌فرض ۵۰، از پنل تنظیمات مالک قابل‌تغییر).
    """
    try:
        interval_raw = db.get_setting("yuna_proactive_interval_days", 10)
        interval = int(interval_raw)
    except Exception:  # noqa: BLE001
        interval = 10
    if interval not in PROACTIVE_INTERVAL_CHOICES:
        interval = 10
    try:
        from ..yuna_stickers import legacy_sticker_id

        sticker_id = legacy_sticker_id()
    except Exception:  # noqa: BLE001
        sticker_id = ""
    try:
        sticker_percent = int(db.get_setting("yuna_sticker_percent", 50))
    except Exception:  # noqa: BLE001
        sticker_percent = 50
    sticker_percent = min(max(sticker_percent, 0), 100)
    return {
        "enabled": _setting_bool("yuna_proactive_enabled", True),
        "interval_days": interval,
        "sticker_file_id": sticker_id,
        "sticker_percent": sticker_percent,
    }


def _open_panel_markup() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[ib("🌿 باز کردن پنل یونا", callback_data="yuna:open", style="primary")]]
    )


async def maybe_send_yuna_sticker(
    bot,
    chat_id: int,
    category: Optional[str] = None,
    probability: float = 0.2,
) -> bool:
    """ارسال استیکرِ یک دسته‌ی موقعیت‌محور.

    تصمیم مالک (ب۵+ و ۲.۰.۳): استیکرها همراه پیام‌های گاه‌به‌گاه یونا
    و سلامِ `/start` می‌روند (نه خوشامد پنل، معرفی، تحویل و…). درصد
    ارسال از تنظیمات مالک می‌آید (`sticker_percent`، پیش‌فرض ۵۰٪).
    استیکر از رجیستری دسته‌ها (`bot/yuna_stickers.py`) برداشته می‌شود:
    دسته‌ی خواسته‌شده ← hello ← هر استیکر ثبت‌شده.
    خطای ارسال هرگز پیام اصلی را خراب نمی‌کند.
    """
    try:
        from ..yuna_stickers import pick_sticker_id

        sticker_id = pick_sticker_id(category)
    except Exception:  # noqa: BLE001 — استیکر نباید چیزی را بشکند
        logger.debug("انتخاب استیکر یونا ناموفق بود", exc_info=True)
        return False
    if not sticker_id:
        return False
    if probability < 1.0 and random.random() >= probability:
        return False
    try:
        await bot.send_sticker(chat_id, sticker_id)
        return True
    except TelegramError:
        logger.debug("ارسال استیکر یونا (%s) به %s ناموفق بود", category, chat_id)
        return False


def _proactive_sticker_category() -> Optional[str]:
    """دسته‌ی مناسبِ پیام گاه‌به‌گاه بر اساس ساعت تهران: شب ← خواب‌آلود."""
    try:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        hour = datetime.now(ZoneInfo("Asia/Tehran")).hour
    except Exception:  # noqa: BLE001
        return None
    return "sleepy" if hour >= 23 or hour < 5 else None


# فاز ۲: سهم پیش‌فرضِ پیام‌های گاه‌به‌گاهِ «پیشنهاد پست ویژه» (فقط وقتی پک
# فعالِ ندیده‌شده برای کاربر هست). از ۲.۰.۱ مالک می‌تواند از بخش پست‌های
# ویژه در هاب یونا درصدش را عوض کند (featured_suggestion_percent).
FEATURED_PROACTIVE_PROBABILITY = 0.4


def _featured_tip_payload(pack, context) -> Optional[tuple]:
    """(متن، کیبورد) پیام پیشنهاد پست ویژه — پارت اول + دکمهٔ «خوندم»."""
    try:
        parts = db.get_featured_parts(int(pack["id"]))
    except Exception:  # noqa: BLE001 — گاه‌به‌گاه نباید بشکند
        logger.debug("خواندن پارت‌های پست ویژه ناموفق بود", exc_info=True)
        return None
    if not parts:
        return None
    first = parts[0]
    # ۲.۰.۱: پیام پیشنهادِ اختصاصیِ خودِ پک (اگر ثبت شده، تصادفی یکی)
    intro = ""
    try:
        pack_messages = db.get_featured_messages(int(pack["id"]))
        if pack_messages:
            intro = str(random.choice(pack_messages).get("text") or "")
    except Exception:  # noqa: BLE001 — گاه‌به‌گاه نباید بشکند
        logger.debug("خواندن پیام‌های پیشنهاد پک ناموفق بود", exc_info=True)
    if not intro:
        intro = pick_text("featured_intro", context) or "یه پست قشنگ برات آوردم 📨"
    lines = [
        intro,
        "",
        f"📨 {pack.get('title') or 'پست ویژه'}",
    ]
    if pack.get("category"):
        lines.append(f"🏷 {pack['category']}")
    lines.append(f"🔗 پارت اول: {first.get('title') or 'پست'}")
    if len(parts) > 1:
        lines.append(f"📚 این پست {len(parts)} پارت دارد.")
    markup = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "📖 دیدن پارت اول", url=str(first.get("url") or "")
                )
            ],
            [
                ib(
                    "✅ خوندم، برگردم",
                    callback_data=f"feat_read:{pack['id']}:1",
                    style="primary",
                )
            ],
        ]
    )
    return "\n".join(lines), markup


async def handle_featured_callback(update, context) -> None:
    """فاز ۲: زنجیرهٔ «✅ خوندم» پست ویژه.

    هر کلیک یعنی پارتِ نشان‌داده‌شده خوانده شده؛ متن عوض می‌شود و
    دکمهٔ پارت بعد (لینک) می‌آید تا پارت آخر که فقط تشکر می‌ماند و
    دکمه‌ها برداشته می‌شوند. پک تک‌پارتی مستقیم به تشکر می‌رسد."""
    query = update.callback_query
    if not query or not query.data or not query.data.startswith("feat_read:"):
        return None
    try:
        _, raw_id, raw_idx = query.data.split(":", 2)
        pack_id = int(raw_id)
        viewed = int(raw_idx)
    except ValueError:
        await query.answer("❌ این دکمه منقضی شده است.", show_alert=True)
        return None

    try:
        pack = db.get_featured_pack(pack_id)
        parts = db.get_featured_parts(pack_id) if pack else []
    except Exception:  # noqa: BLE001
        logger.debug("خواندن پک پست ویژه ناموفق بود", exc_info=True)
        pack, parts = None, []
    if not pack or not parts:
        await query.answer("❌ این پست دیگر در دسترس نیست.", show_alert=True)
        return None

    if viewed >= len(parts):
        text = (
            pick_text("featured_done", context)
            or "آفرین که خوندیش! 🌿"
        )
        markup = InlineKeyboardMarkup([])
    else:
        nxt = parts[viewed]
        more = (
            pick_text("featured_more", context)
            or "این پست پارت‌های دیگه هم داره 📚"
        )
        lines = [
            more,
            "",
            f"📨 {pack.get('title') or 'پست ویژه'}",
            f"🔗 پارت بعدی: {nxt.get('title') or 'پارت بعدی'}",
            f"📚 پارت {viewed + 1} از {len(parts)}",
        ]
        text = "\n".join(lines)
        markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        "📖 ادامه را بخوان",
                        url=str(nxt.get("url") or ""),
                    )
                ],
                [
                    ib(
                        "✅ خوندم، برگردم",
                        callback_data=f"feat_read:{pack_id}:{viewed + 1}",
                        style="primary",
                    )
                ],
            ]
        )

    try:
        await query.edit_message_text(text, reply_markup=markup)
    except TelegramError:
        logger.debug("ویرایش پیام پست ویژه ناموفق بود", exc_info=True)
    try:
        await query.answer()
    except TelegramError:
        pass
    return None


async def notify_new_episode(
    bot,
    context,
    ongoing_id: int,
    anime_name: str,
    episode_range: str,
    group_url: Optional[str] = None,
) -> None:
    """فاز ۴: اعلان قسمت جدید به دنبال‌کننده‌های یک عنوان درحال پخش.

    با فاصله‌ی ۱ ثانیه بین هر پیام (مثل پیام همگانی)؛ کاربرانی که
    کلید کلی اعلانشان خاموش است در get_ongoing_subscribers نیستند.
    کاربری که ربات را بلاک کرده باشد برایش 🔕 ثبت می‌شود."""
    try:
        subscribers = db.get_ongoing_subscribers(int(ongoing_id))
    except Exception:  # noqa: BLE001 — اعلان نباید آپلود را بشکند
        logger.debug("خواندن دنبال‌کننده‌ها ناموفق بود", exc_info=True)
        return
    if not subscribers:
        return
    template = (
        pick_text("ongoing_new_episode", context)
        or "🎬 قسمت جدید «{name}» اومد! 📺 قسمت‌ها: {episodes}"
    )
    text = (
        template.replace("{name}", str(anime_name or ""))
        .replace("{episodes}", str(episode_range or ""))
    )
    markup = None
    if group_url:
        markup = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📺 دیدن قسمت جدید", url=str(group_url))]]
        )
    for uid in subscribers:
        try:
            await bot.send_message(uid, text, reply_markup=markup)
        except Forbidden:
            try:
                db.set_ongoing_notifications(uid, False)
            except Exception:  # noqa: BLE001
                pass
        except TelegramError:
            logger.debug("ارسال اعلان قسمت جدید به %s ناموفق بود", uid)
        await asyncio.sleep(1)


async def send_yuna_tip(
    bot,
    user_id: int,
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
    record: bool = True,
) -> bool:
    """ارسال یک پیام گاه‌به‌گاه چرخان («tips») به کاربر.

    اگر استیکر یونا در تنظیمات ثبت شده باشد، با درصد تنظیم‌شده‌ی مالک
    (پیش‌فرض ۵۰٪) قبل از متن فرستاده می‌شود — استیکر فعلاً فقط همین‌جاست.
    کاربری که ربات را بلاک کرده باشد برایش 🔕 ثبت می‌شود تا از چرخه
    کنار برود. record=False برای «ارسال آزمایشی» پنل تنظیمات است.

    فاز ۲: گاهی (FEATURED_PROACTIVE_PROBABILITY) به‌جای متن چرخان،
    «پیشنهاد پست ویژه» می‌رود (پک فعالی که کاربر ندیده) و در لاگ با
    kind='featured' و ref_id پک ثبت می‌شود تا تکراری نفرستد."""
    settings = proactive_settings()
    sticker_probability = settings["sticker_percent"] / 100

    pack = None
    try:
        pack = db.pick_featured_pack_for_user(user_id)
    except Exception:  # noqa: BLE001 — نبود پک نباید گاه‌به‌گاه را بشکند
        logger.debug("انتخاب پک پست ویژه ناموفق بود", exc_info=True)
    # ۲.۰.۱: درصد ارسال پیشنهاد از تنظیم مالک در بخش پست‌های ویژه (پیش‌فرض ۴۰٪)
    try:
        featured_probability = db.featured_suggestion_percent() / 100
    except Exception:  # noqa: BLE001
        featured_probability = FEATURED_PROACTIVE_PROBABILITY
    if pack and random.random() < featured_probability:
        payload = _featured_tip_payload(pack, context)
        if payload:
            # ۲.۰.۱: استیکرِ خودِ پک (اگر دارد) همیشه همراه پیشنهاد می‌رود؛
            # وگرنه همان استیکر عمومیِ گاه‌به‌گاه با درصد تنظیمات.
            pack_sticker_sent = False
            try:
                pack_sticker_id = db.pick_featured_pack_sticker(int(pack["id"]))
                if pack_sticker_id:
                    await bot.send_sticker(user_id, pack_sticker_id)
                    pack_sticker_sent = True
            except TelegramError:
                logger.debug("ارسال استیکر پک ویژه ناموفق بود", exc_info=True)
            except Exception:  # noqa: BLE001
                logger.debug("انتخاب استیکر پک ویژه ناموفق بود", exc_info=True)
            if not pack_sticker_sent:
                await maybe_send_yuna_sticker(
                    bot, user_id, _proactive_sticker_category(),
                    probability=sticker_probability,
                )
            text, markup = payload
            try:
                await bot.send_message(user_id, text, reply_markup=markup)
            except Forbidden:
                try:
                    db.set_yuna_proactive(user_id, False)
                except Exception:  # noqa: BLE001
                    pass
                return False
            except TelegramError:
                logger.debug(
                    "ارسال پیشنهاد پست ویژه به %s ناموفق بود", user_id
                )
                return False
            if record:
                try:
                    db.record_yuna_proactive(
                        user_id, "featured", ref_id=str(pack["id"])
                    )
                except Exception:  # noqa: BLE001
                    logger.warning(
                        "ثبت لاگ پست ویژه ناموفق بود", exc_info=True
                    )
            return True

    text = pick_text("tips", context) or "🌿 راستی، اگه اسمم رو بنویسی پنل مخصوصت باز می‌شه!"
    # استیکر فقط در پیام گاه‌به‌گاه (تصمیم مالک): شب‌ها خواب‌آلود، بقیه‌ی
    # وقت‌ها تصادفی از همه‌ی دسته‌ها؛ با درصد تنظیم‌شده در پنل مالک.
    await maybe_send_yuna_sticker(
        bot,
        user_id,
        _proactive_sticker_category(),
        probability=sticker_probability,
    )
    try:
        await bot.send_message(user_id, text, reply_markup=_open_panel_markup())
    except Forbidden:
        # بلاک کرده: از چرخه کنار برود تا هر روز برایش تلاش نشود
        try:
            db.set_yuna_proactive(user_id, False)
        except Exception:  # noqa: BLE001
            logger.debug("ثبت خاموشی خودکار پیام گاه‌به‌گاه ممکن نشد", exc_info=True)
        return False
    except TelegramError:
        logger.debug("ارسال پیام گاه‌به‌گاه یونا به %s ناموفق بود", user_id)
        return False
    if record:
        try:
            db.record_yuna_proactive(user_id, "tip")
        except Exception:  # noqa: BLE001 — لاگ نباید ارسال را خراب کند
            logger.warning("ثبت لاگ پیام گاه‌به‌گاه ناموفق بود", exc_info=True)
    return True


async def run_proactive_batch(bot) -> int:
    """یک نوبت ارسال روزانه: تا سقف روزانه، به نامزدهای واجد شرایط.

    خروجی: تعداد پیامِ موفق. فاصله‌ی ۱ ثانیه بین ارسال‌ها (ضد فلود،
    همان الگوی پیام همگانی). اگر کلید اصلی خاموش باشد هیچ کاری نمی‌کند.
    """
    settings = proactive_settings()
    if not settings["enabled"]:
        return 0
    remaining = PROACTIVE_DAILY_CAP - db.count_yuna_proactive_today()
    if remaining <= 0:
        return 0
    candidates = db.get_proactive_candidates(
        remaining, interval_days=settings["interval_days"]
    )
    sent = 0
    for candidate in candidates:
        user_id = candidate.get("user_id")
        if not user_id:
            continue
        if await send_yuna_tip(bot, int(user_id)):
            sent += 1
        await asyncio.sleep(1)
    if sent:
        logger.info("پیام گاه‌به‌گاه یونا: %s پیام در این نوبت ارسال شد", sent)
    return sent


async def run_anniversary_batch(bot) -> int:
    """۲.۰.۳: پیام سالگرد آشنایی هر کاربر با ربات (هر سال یک‌بار).

    کاندیدها از `db.get_anniversary_users` می‌آیند (امروز ماه‌روزِ
    اولین حضور کاربر است و امسال هنوز پیامی نگرفته). کاربری که پیام
    گاه‌به‌گاه را خاموش کرده باشد سالگرد هم نمی‌گیرد. حتی اگر ارسال
    شکست بخورد امروز ثبت می‌شود تا فردا دوباره تلاش نشود.
    """
    try:
        candidates = db.get_anniversary_users()
    except Exception:  # noqa: BLE001 — حلقهٔ روزانه نباید بمیرد
        logger.warning("خواندن سالگردهای امروز ناموفق بود", exc_info=True)
        return 0
    sent = 0
    for candidate in candidates:
        user_id = candidate.get("user_id")
        if not user_id:
            continue
        user_id = int(user_id)
        try:
            if not db.get_yuna_proactive(user_id):
                continue
        except Exception:  # noqa: BLE001
            pass
        years = _anniversary_years(candidate.get("first_seen"))
        template = pick_text("anniversary") or (
            "🎂 سالگرد آشنایی‌مون مبارک! 🌿\n"
            f"امروز {{years}} ساله که اینجایی رفیق؛ مرسی که همراهمی 🐾"
        )
        text = template.replace("{years}", str(years))
        try:
            await bot.send_message(user_id, text)
            sent += 1
        except TelegramError:
            logger.debug("ارسال پیام سالگرد به %s ناموفق بود", user_id)
        try:
            db.record_yuna_proactive(user_id, "anniversary")
        except Exception:  # noqa: BLE001
            logger.debug("ثبت سالگرد برای %s ناموفق بود", user_id, exc_info=True)
        await asyncio.sleep(1)
    if sent:
        logger.info("پیام سالگرد یونا: %s پیام در این نوبت ارسال شد", sent)
    return sent


async def maybe_send_yuna_intro(
    context: ContextTypes.DEFAULT_TYPE, user_id: int
) -> bool:
    """معرفی یک‌باره‌ی پنل بعد از اولین دانلود (تصمیم مالک، بند ۰.۱۰).

    از هر دو مسیر تحویل (لینک مستقیم و پنل فصل) صدا زده می‌شود و
    هرگز نباید تحویل فایل را بشکند: خطای ارسال یعنی تلاش در دانلود
    بعدی (release) — مگر کاربر ربات را بلاک کرده باشد.
    """
    try:
        if not db.claim_yuna_intro(user_id):
            return False
    except Exception:  # noqa: BLE001 — معرفی نباید تحویل را بشکند
        logger.warning("چک‌کردن معرفی پنل یونا ممکن نشد", exc_info=True)
        return False
    text = pick_text("intro_first_download", context) or (
        "🌿 من یونام! اگه توی ربات اسمم رو بنویسی، پنل مخصوصت باز می‌شه."
    )
    try:
        await context.bot.send_message(
            user_id, text, reply_markup=_open_panel_markup()
        )
    except Forbidden:
        return False
    except TelegramError:
        logger.debug("ارسال معرفی پنل یونا به %s ناموفق بود؛ دفعه‌ی بعد", user_id)
        try:
            db.release_yuna_intro(user_id)
        except Exception:  # noqa: BLE001
            pass
        return False
    return True


async def _finish_request(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    note: str = "",
) -> None:
    """ثبت نهایی درخواست از روی پرامپت معلق و نمایش نتیجه در پنل."""
    state = _state(context)
    pending = state.get("req_pending") or {}
    if not isinstance(pending, dict) or not pending.get("name"):
        return
    state.pop("req_pending", None)
    _set_state(context, state)

    user = update.effective_user
    user_id = pending.get("user_id") or (user.id if user else None)
    username = pending.get("username") or (user.username if user else None)
    if not user_id:
        return

    result, request_row = db.create_anime_request(
        user_id, username, pending.get("name") or "", note or None
    )
    if result == "duplicate":
        await _show(
            update, context,
            pick_text("request_exists", context),
            request_home_keyboard(),
        )
        return
    if result == "full":
        await _show(
            update, context,
            pick_text("request_full", context),
            request_home_keyboard(),
        )
        return
    if result != "created" or not request_row:
        await _show(
            update, context,
            pick_text("error_soft", context),
            back_keyboard(),
        )
        return

    text = (
        f"{pick_text('request_thanks', context)}\n\n"
        f"🎬 «{request_row.get('anime_name') or ''}»"
    )
    markup = InlineKeyboardMarkup(
        [
            [
                ib("🗂️ درخواست‌های من", callback_data="yuna:reqs:0", style="primary"),
                ib("🌿 پنل یونا", callback_data="yuna:home"),
            ],
            [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
        ]
    )
    await _show(update, context, text, markup)
    await _notify_admins_new_request(context, request_row)


async def _render_my_requests(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
) -> None:
    total = db.count_user_anime_requests(user_id)
    total_pages = max(1, (total + REQUEST_PAGE_SIZE - 1) // REQUEST_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)
    rows = db.get_user_anime_requests(
        user_id, REQUEST_PAGE_SIZE, page * REQUEST_PAGE_SIZE
    )
    await _show(
        update,
        context,
        my_requests_text(rows, page, total_pages, context),
        my_requests_keyboard(page, total_pages),
    )


async def yuna_pending_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """گیرنده‌ی متن پرامپت‌های معلق یونا (ثبت درخواست کاربر + لینک ادمین).

    بعد از همه‌ی مکالمه‌ها و قبل از yuna_trigger ثبت می‌شود: اگر
    پرامپتی معلق نباشد، تریگر «یونا» مثل قبل واگذار می‌شود و بقیه‌ی
    متن‌ها (که قبلاً هیچ پاسخی نداشتند) بی‌صدا رد می‌شوند.
    """
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return
    if not (message.text or ""):
        # ۲.۰.۱: پیام استیکر فقط وقتی معنا دارد که پرامپت «افزودن استیکر
        # به پکِ پست ویژه» منتظرش باشد؛ وگرنه مثل قبل بی‌صدا رد می‌شود.
        if getattr(message, "sticker", None):
            from .yuna_admin import handle_admin_pending_text

            await handle_admin_pending_text(update, context)
        return

    # پرامپت لینکِ درخواستِ ادمین (فاز ب۳) اول بررسی می‌شود
    from .yuna_admin import handle_admin_pending_text

    if await handle_admin_pending_text(update, context):
        return

    state = _state(context)

    # پرامپت پیام پشتیبانی (فاز ب۴)
    sup_pending = state.get("sup_pending")
    if isinstance(sup_pending, dict) and float(
        sup_pending.get("expires") or 0
    ) < time.time():
        state.pop("sup_pending", None)
        _set_state(context, state)
        sup_pending = None
    if isinstance(sup_pending, dict):
        text = message.text.strip()
        if not text:
            await message.reply_text("پیام خالیه 🛟 یه چیزی بنویس یا لغو رو بزن.")
            return
        pending_ticket_id = sup_pending.get("ticket_id")
        state.pop("sup_pending", None)
        _set_state(context, state)
        # اصلاحیه‌ی ب۴: سؤال بعدی به همان تیکتِ پاسخ‌داده اضافه می‌شود
        # (تیکت بسته نمی‌شود)؛ فقط وقتی تیکت بازی با سؤالِ بی‌پاسخ هست
        # مسیر عمومی «open_exists» می‌دهد.
        result, ticket_row = db.submit_support_message(
            user.id,
            user.username,
            text,
            ticket_id=int(pending_ticket_id) if pending_ticket_id else None,
        )
        if result == "open_exists":
            await _show(
                update,
                context,
                pick_text("support_exists", context),
                back_keyboard(),
            )
            return
        if result not in ("created", "followup") or not ticket_row:
            await _show(
                update,
                context,
                pick_text("error_soft", context),
                back_keyboard(),
            )
            return
        markup = InlineKeyboardMarkup(
            [
                [
                    ib("🛟 پشتیبانی", callback_data="yuna:sup", style="primary"),
                    ib("🌿 پنل یونا", callback_data="yuna:home"),
                ],
                [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
            ]
        )
        is_followup = result == "followup"
        sent_text = pick_text(
            "support_followup_sent" if is_followup else "support_sent", context
        )
        await _show(update, context, sent_text, markup)
        await _notify_admins_new_ticket(
            context, ticket_row, is_followup=is_followup, question_text=text
        )
        return

    pending = state.get("req_pending")
    if not isinstance(pending, dict):
        pending = None
    elif float(pending.get("expires") or 0) < time.time():
        state.pop("req_pending", None)
        _set_state(context, state)
        pending = None

    if not pending:
        if _is_yuna_trigger(message.text):
            await yuna_trigger(update, context)
        return

    text = message.text.strip()
    if pending.get("step") == "name":
        if not text:
            await message.reply_text("اسم خالیه 🎬 یه اسم بنویس یا لغو رو بزن.")
            return
        pending["name"] = text[:200]
        pending["step"] = "note"
        pending["expires"] = time.time() + REQ_PENDING_TTL
        state["req_pending"] = pending
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("request_ask_note", context),
            request_prompt_keyboard(with_skip=True),
        )
        return

    if pending.get("step") == "note":
        await _finish_request(update, context, note=text[:300])
        return


async def handle_yuna_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """دکمه‌های پنل یونا (الگوی yuna:...)."""
    query = update.callback_query
    if not query or not query.data or not query.from_user:
        return
    user_id = query.from_user.id
    data = query.data
    state = _state(context)

    # فاز ب۳: هر کال‌بکِ خارج از فلو ثبت درخواست، پرامپت معلق را لغو می‌کند
    # فقط کال‌بک‌های قدم‌های خودِ فلو پرامپت را زنده نگه می‌دارند؛
    # هر ناوبری دیگر (خانه، سؤال پرتکرار، درخواست‌های من...) آن را لغو می‌کند.
    _req_flow = data in {"yuna:req_new", "yuna:req_skip", "yuna:req_cancel"}
    if not _req_flow and state.get("req_pending"):
        state.pop("req_pending", None)
        _set_state(context, state)
    _sup_flow = data in {"yuna:sup_new", "yuna:sup_cancel"} or data.startswith(
        "yuna:sup_ask:"
    )
    if not _sup_flow and state.get("sup_pending"):
        state.pop("sup_pending", None)
        _set_state(context, state)

    # --- بستن پنل ---
    if data == "yuna:close":
        await query.answer()
        text = pick_text("panel_closed", context) or "🌿 پنل بسته شد."
        msg_ref = state.get("msg")
        closed = False
        if msg_ref:
            cid, mid = msg_ref
            try:
                if state.get("is_photo"):
                    await context.bot.edit_message_caption(
                        chat_id=cid, message_id=mid, caption=_fit(text),
                        reply_markup=None,
                    )
                else:
                    await context.bot.edit_message_text(
                        chat_id=cid, message_id=mid, text=_fit(text, 4096),
                        reply_markup=None,
                    )
                closed = True
            except TelegramError:
                closed = False
        if not closed and update.effective_chat is not None:
            try:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id, text=_fit(text, 4096)
                )
            except TelegramError:
                pass
        try:
            context.user_data.pop(PANEL_KEY, None)
        except Exception:  # noqa: BLE001
            pass
        return

    # --- خانه ---
    if data in ("yuna:home", "yuna:open"):
        # ۲.۰.۳: دکمهٔ «باز کردن پنل» زیر پیام‌های گاه‌به‌گاه روی خودِ
        # همان پیام است؛ همان پیام به پنل تبدیل می‌شود (ویرایش درجا)،
        # نه اینکه یک پیام پنل تازه کنارش ارسال شود.
        if query.message is not None:
            try:
                state["msg"] = (
                    query.message.chat.id,
                    query.message.message_id,
                )
                state["is_photo"] = bool(
                    getattr(query.message, "photo", None)
                )
                _set_state(context, state)
            except Exception:  # noqa: BLE001 — تبدیل نباید بازشدن را بشکند
                logger.debug("ثبت پیام کلیک‌شده برای پنل یونا ناموفق بود", exc_info=True)
        await query.answer()
        await open_panel(update, context)
        return

    # --- سؤال بعدی در همان تیکت (دکمه‌ی اعلان پاسخ ادمین، اصلاحیه‌ی ب۴) ---
    # این دکمه روی پیامِ اعلانِ پاسخ است، نه روی پیام پنل؛ پس قبل از
    # گارد «پیام پنل» رسیدگی می‌شود و پنل تازه‌ای روی پرامپت سؤال بعدی
    # باز می‌کند (پنل قبلی مثل بازشدن تازه بسته می‌شود: فقط یک پنل زنده).
    if data.startswith("yuna:sup_ask:"):
        try:
            ask_ticket_id = int(data.rsplit(":", 1)[-1])
        except (TypeError, ValueError):
            ask_ticket_id = 0
        ask_row = db.get_support_ticket(ask_ticket_id) if ask_ticket_id else None
        if (
            not ask_row
            or int(ask_row.get("user_id") or 0) != user_id
            or str(ask_row.get("status") or "") == "closed"
        ):
            await query.answer(
                pick_text("support_closed", context)
                or "این تیکت بسته شد 🌿 اگه سؤال تازه‌ای داری از پشتیبانی پیام بده.",
                show_alert=True,
            )
            return
        await query.answer()
        old_ref = state.get("msg")
        old_is_photo = bool(state.get("is_photo"))
        try:
            context.user_data.pop(PANEL_KEY, None)
        except Exception:  # noqa: BLE001
            pass
        if old_ref:
            await _close_panel_message(context, old_ref, old_is_photo)
        state = _state(context)
        state["sup_pending"] = {
            "user_id": user_id,
            "username": query.from_user.username,
            "ticket_id": ask_ticket_id,
            "expires": time.time() + SUP_PENDING_TTL,
        }
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("support_followup_ask", context)
            or pick_text("support_ask", context),
            InlineKeyboardMarkup(
                [[ib("❌ لغو", callback_data="yuna:sup_cancel", style="danger")]]
            ),
        )
        return

    # از اینجا به بعد پیام پنل باید در state باشد
    if not state.get("msg"):
        await query.answer(
            pick_text("error_soft", context) or Msg.PANEL_CLOSED,
            show_alert=True,
        )
        return

    parts = data.split(":")

    # --- تاریخچه ---
    if data.startswith("yuna:hist:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_history(update, context, user_id, page)
        return

    if data.startswith("yuna:hist_open:"):
        row = _item(state, "hist_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        await query.answer()
        await _open_group(update, context, row)
        return

    if data.startswith("yuna:hist_fav:"):
        row = _item(state, "hist_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        result = db.toggle_user_favorite(
            user_id,
            row.get("anime_name") or "",
            row.get("season_num") or "",
            row.get("part_num") or "",
            row.get("anime_type") or "",
        )
        if result == "full":
            await query.answer(pick_text("favorite_full", context), show_alert=True)
            return
        await query.answer(
            "⭐ به علاقه‌مندی‌ها اضافه شد" if result == "added" else "⭐ برداشته شد"
        )
        await _render_history(update, context, user_id, int(state.get("hist_page") or 0))
        return

    # --- علاقه‌مندی‌ها ---
    if data.startswith("yuna:favs:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_favorites(update, context, user_id, page)
        return

    if data.startswith("yuna:fav_open:"):
        row = _item(state, "fav_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        await query.answer()
        await _open_group(update, context, row)
        return

    if data.startswith("yuna:fav_del:"):
        row = _item(state, "fav_items", parts[2] if len(parts) > 2 else "")
        if not row or not row.get("id"):
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        db.delete_user_favorite(int(row["id"]), user_id)
        await query.answer("🗑️ برداشته شد")
        await _render_favorites(
            update, context, user_id, int(state.get("fav_page") or 0)
        )
        return

    # --- بدونید خوبه: فهرست راهنماها (صفحه‌بندی ۲.۰.۶) + صفحهٔ هر موضوع ---
    if data == "yuna:tips" or data.startswith("yuna:tips:"):
        await query.answer()
        try:
            tips_page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            tips_page = 0
        await _show(
            update, context, tips_text(context), tips_keyboard(tips_page)
        )
        return

    if data.startswith("yuna:tip:"):
        await query.answer()
        # yuna:tip:<page>:<key>
        tip_parts = data.split(":")
        try:
            tip_page = int(tip_parts[2]) if len(tip_parts) > 2 else 0
        except ValueError:
            tip_page = 0
        topic_key = tip_parts[3] if len(tip_parts) > 3 else ""
        await _show(
            update,
            context,
            tip_topic_text(topic_key),
            tip_topic_keyboard(tip_page),
        )
        return

    # --- لایت ناول یونا: صفحهٔ توضیحات + رأی علاقه‌مندی (۲.۰.۸) ---
    if data.startswith("yuna:lnovel_vote:"):
        choice = parts[2] if len(parts) > 2 else ""
        if choice not in LIGHT_NOVEL_VOTE_KEYS or not db.set_light_novel_vote(
            user_id, choice
        ):
            await query.answer("❌ انتخاب نامعتبر بود 🌿", show_alert=True)
            return
        await query.answer("🌿 رأیت ثبت شد، مرسی رفیق")
        await _render_light_novel(update, context, user_id)
        return

    if data == "yuna:lnovel":
        await query.answer()
        await _render_light_novel(update, context, user_id)
        return

    # --- غافلگیری: فقط پیشنهاد (ارسال با دکمه‌ی «بفرستش» است) ---
    if data == "yuna:surprise":
        await query.answer()
        suggestion = db.get_random_anime_suggestion(
            state.get("last_surprise_name")
        )
        if not suggestion:
            await _show(
                update,
                context,
                pick_text("error_soft", context),
                back_keyboard(),
            )
            return
        group = suggestion["group"]
        state = _state(context)
        state["last_surprise_name"] = group.get("anime_name")
        state["last_surprise_code"] = group.get("share_code")
        _set_state(context, state)
        # درخواست مالک: زدن «یه انیمه انتخاب کن» درجا انیمه را نمی‌فرستد؛
        # فقط پیشنهاد را نشان می‌دهد و ارسال با دکمه‌ی «بفرستش» است.
        await _show(
            update,
            context,
            surprise_text(group, suggestion["others"], context),
            surprise_keyboard(),
        )
        return

    # --- غافلگیری: ارسال پیشنهاد فعلی با دکمه‌ی «بفرستش» ---
    if data == "yuna:surprise_send":
        share_code = state.get("last_surprise_code") or ""
        if not share_code:
            await query.answer(
                "اول 🎲 یه انیمه انتخاب کن، بعد بفرستش 🌿",
                show_alert=True,
            )
            return
        await query.answer("📤 در حال ارسال…")
        await deliver_group_panel(update, context, share_code)
        # دکمه‌ی ارسال حذف می‌شود تا با یک کیبورد کهنه دوباره ارسال نشود.
        try:
            await query.edit_message_reply_markup(
                reply_markup=surprise_keyboard(sent=True)
            )
        except TelegramError as err:
            logger.info("حذف دکمه‌ی ارسال غافلگیری ممکن نشد: %s", err)
        return

    # --- انیمه‌های این فصل (فاز ۳: روزهای پخش) ---
    if data == "yuna:season":
        await query.answer()
        # ۲.۰.۵: بنر این صفحه با فصل جاری سال عوض می‌شود
        await _show_with_banner(
            update,
            context,
            pick_text("season_days_hint", context)
            or "📺 یه روز رو انتخاب کن تا انیمه‌های اون روز رو نشونت بدم 🌿",
            season_days_keyboard(),
            _season_banner_path(),
        )
        return

    if data.startswith("yuna:season_day:"):
        await query.answer()
        try:
            day_idx = int(parts[2]) if len(parts) > 2 else 7
        except ValueError:
            day_idx = 7
        try:
            page = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            page = 0
        await _render_season_day(update, context, day_idx, page)
        return

    if data.startswith("yuna:season_cov:"):
        await query.answer()
        try:
            day_idx = int(parts[2]) if len(parts) > 2 else 7
        except ValueError:
            day_idx = 7
        try:
            page = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            page = 0
        await _render_season_covered(update, context, day_idx, page)
        return

    # --- فاز ۴: اشتراک اعلان قسمت جدید (🔔 خبرم کن) ---
    if data.startswith("yuna:season_sub:"):
        # yuna:season_sub:{day_idx}:{page}:{ongoing_id}
        try:
            day_idx = int(parts[2])
            page = int(parts[3])
            ongoing_id = int(parts[4])
        except (ValueError, IndexError):
            await query.answer("❌ این دکمه منقضی شده است.", show_alert=True)
            return
        if db.is_subscribed_ongoing(user_id, ongoing_id):
            db.unsubscribe_ongoing(user_id, ongoing_id)
            await query.answer("🔕 دیگه خبرت نمی‌کنم")
        else:
            db.subscribe_ongoing(user_id, ongoing_id)
            await query.answer("🔔 خبرت می‌کنم وقتی قسمت جدید بیاد 🌿")
        await _render_season_covered(update, context, day_idx, page)
        return

    if data == "yuna:subs" or data.startswith("yuna:subs:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_subs(update, context, user_id, page)
        return

    if data.startswith("yuna:subs_toggle:"):
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        enabled = db.get_ongoing_notifications(user_id)
        db.set_ongoing_notifications(user_id, not enabled)
        await query.answer(
            "🔕 اعلان‌ها خاموش شدند" if enabled else "🔔 اعلان‌ها روشن شدند 🌿"
        )
        await _render_subs(update, context, user_id, page)
        return

    if data.startswith("yuna:subs_del:"):
        # yuna:subs_del:{page}:{ongoing_id}
        try:
            page = int(parts[2])
            ongoing_id = int(parts[3])
        except (ValueError, IndexError):
            await query.answer("❌ این دکمه منقضی شده است.", show_alert=True)
            return
        db.unsubscribe_ongoing(user_id, ongoing_id)
        await query.answer("🗑️ برداشته شد")
        await _render_subs(update, context, user_id, page)
        return

    # --- فاز ۴: ادامه بده هوشمند (▶️ قسمت بعد) ---
    if data == "yuna:continue":
        candidate = _continue_candidate(user_id)
        if not candidate:
            await query.answer(
                "🌿 قسمت بعدی‌ای برات پیدا نکردم؛ از تاریخچه انتخاب کن 🐾",
                show_alert=True,
            )
            return
        await query.answer("▶️ در حال ارسال قسمت بعد…")
        link = db.get_or_create_group_link(
            candidate["anime_name"],
            candidate["season_num"],
            candidate["part_num"],
            candidate["anime_type"],
        )
        group = db.get_group_link(link["share_code"]) or link
        await send_episode_files(
            update,
            context,
            group,
            candidate["quality"],
            str(candidate["next_episode"]),
        )
        return

    # --- فاز ۵: خانوادگی / بازی حدس / آمار شخصی ---
    if data.startswith("yuna:family_open:"):
        share_code = data.split(":", 2)[2] if data.count(":") >= 2 else ""
        group = db.get_group_link(share_code) if share_code else None
        if not group or (group.get("status") or "active") != "active":
            await query.answer(
                "❌ این انیمه دیگر در دسترس نیست.", show_alert=True
            )
            return
        await query.answer()
        await deliver_group_panel(update, context, share_code)
        return

    # ۲.۰.۴: صفحهٔ آثار انیمهٔ خانوادگی — باید قبل از شاخهٔ yuna:family: بیاید
    if data.startswith("yuna:family_anime:"):
        try:
            fam_page = int(parts[2]) if len(parts) > 2 else 0
            fam_idx = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            fam_page, fam_idx = 0, 0
        await query.answer()
        fam_rows = db.list_family_animes(
            limit=FAMILY_PAGE_SIZE, offset=fam_page * FAMILY_PAGE_SIZE
        )
        entry = fam_rows[fam_idx] if 0 <= fam_idx < len(fam_rows) else None
        if not entry:
            await query.answer(
                "❌ این انیمه دیگر در دسترس نیست.", show_alert=True
            )
            await _render_family(update, context, fam_page)
            return
        works = entry.get("works") or []
        if len(works) <= 1:
            # تک‌اثر (مثلاً فقط یک سینمایی): مستقیم همان را بفرست
            share_code = entry.get("share_code") or (
                works[0].get("share_code") if works else ""
            )
            if share_code:
                await deliver_group_panel(update, context, share_code)
            return
        await _render_family_detail(update, context, entry, fam_page)
        return

    if data.startswith("yuna:family:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_family(update, context, page)
        return

    if data == "yuna:game":
        await query.answer()
        await _render_game(update, context, user_id)
        return

    if data.startswith("yuna:game_pick:"):
        state = _state(context)
        game = state.get("game") or {}
        options = game.get("options") or []
        if not options or game.get("picked"):
            await query.answer(
                "🎮 یه دور تازه شروع کن 🌿", show_alert=True
            )
            await _render_game(update, context, user_id)
            return
        try:
            picked_idx = int(parts[2]) if len(parts) > 2 else -1
        except ValueError:
            picked_idx = -1
        answer_idx = int(game.get("answer_idx") or 0)
        correct = picked_idx == answer_idx
        game["picked"] = True
        state["game"] = game
        _set_state(context, state)
        stats = db.record_game_result(user_id, correct)
        answer_name = options[answer_idx] if 0 <= answer_idx < len(options) else "؟"
        # ۲.۰.۳: بین هر بخش یک خط خالی (درخواست مالک — خوانایی نتیجه)
        if correct:
            head = pick_text("game_correct", context) or "آفرین! 🎉 درست گفتی 🐾"
            lines = [
                head,
                "",
                f"🎬 جواب: «{answer_name}»",
                "",
                f"🏆 امتیاز: {stats['score']} • 🔥 زنجیره: {stats['streak']} "
                f"(بهترین: {stats['best']})",
            ]
        else:
            head = pick_text("game_wrong", context) or "اوه، نشد 😅"
            chosen = (
                options[picked_idx]
                if 0 <= picked_idx < len(options)
                else "؟"
            )
            lines = [
                head,
                "",
                f"تو گفتی: «{chosen}»",
                "",
                f"جواب درست: «{answer_name}» 🎬",
                "",
                f"🏆 امتیاز: {stats['score']} • 🔥 زنجیره شکست! "
                f"(بهترین: {stats['best']})",
            ]
        await query.answer("🎉 آفرین!" if correct else "😅 نشد این بار")
        rows = [
            [ib("🎮 یه دور دیگه", callback_data="yuna:game", style="primary")]
        ]
        if correct:
            rows.append(
                [ib("📺 باز کردن انیمه", callback_data="yuna:game_open",
                    style="primary")]
            )
        rows += _back_rows()
        await _show(
            update, context, "\n".join(lines), InlineKeyboardMarkup(rows)
        )
        return

    if data == "yuna:game_open":
        state = _state(context)
        game = state.get("game") or {}
        if not game.get("anime_name"):
            await query.answer(
                "🎮 اول یه دور بازی کن 🌿", show_alert=True
            )
            return
        await query.answer()
        gtype = "سریالی"
        for g in db.get_upload_groups(game["anime_name"]):
            if (
                (g.get("season_num") or "") == (game.get("season_num") or "")
                and (g.get("part_num") or "") == (game.get("part_num") or "")
            ):
                gtype = g.get("anime_type") or gtype
                break
        await _open_group(
            update,
            context,
            {
                "anime_name": game["anime_name"],
                "season_num": game.get("season_num") or "",
                "part_num": game.get("part_num") or "",
                "anime_type": gtype,
            },
        )
        return

    if data == "yuna:stats":
        await query.answer()
        await _render_stats(update, context, user_id)
        return

    if data.startswith("yuna:season_open:"):
        try:
            anime_id = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            anime_id = 0
        row = db.get_ongoing_anime(anime_id) if anime_id else None
        if not row or (row.get("status") or "active") != "active":
            await query.answer(
                "❌ این عنوان دیگر در دسترس نیست.", show_alert=True
            )
            return
        await query.answer()
        # نوع گروه (سریالی/سینمایی) از لینک‌های همین سه‌تایی (الگوی og_group_link)
        gtype = "سریالی"
        for g in db.get_upload_groups(row["anime_name"]):
            if (
                (g.get("season_num") or "") == (row.get("season_num") or "")
                and (g.get("part_num") or "") == (row.get("part_num") or "")
            ):
                gtype = g.get("anime_type") or gtype
                break
        await _open_group(update, context, {**row, "anime_type": gtype})
        return

    # --- پیام‌های گاه‌به‌گاه روشن/خاموش ---
    if data == "yuna:pro":
        current = db.get_yuna_proactive(user_id)
        db.set_yuna_proactive(user_id, not current)
        await query.answer(
            "🔔 پیام‌های گاه‌به‌گاه یونا روشن شد"
            if not current
            else "🔕 پیام‌های گاه‌به‌گاه یونا خاموش شد"
        )
        await open_panel(update, context)
        return

    # --- درخواست انیمه (فاز ب۳) ---
    if data == "yuna:req":
        await query.answer()
        await _show(
            update,
            context,
            pick_text("request_open", context),
            request_home_keyboard(),
        )
        return

    if data == "yuna:req_new":
        await query.answer()
        state = _state(context)
        state["req_pending"] = {
            "step": "name",
            "user_id": user_id,
            "username": query.from_user.username,
            "expires": time.time() + REQ_PENDING_TTL,
        }
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("request_ask_name", context),
            request_prompt_keyboard(with_skip=False),
        )
        return

    if data == "yuna:req_cancel":
        await query.answer()
        state.pop("req_pending", None)
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("request_cancelled", context),
            request_home_keyboard(),
        )
        return

    if data == "yuna:req_skip":
        pending = state.get("req_pending") or {}
        if not isinstance(pending, dict) or pending.get("step") != "note":
            await query.answer(
                "اول اسم انیمه رو بنویس 🎬", show_alert=True
            )
            return
        await query.answer()
        await _finish_request(update, context, note="")
        return

    if data.startswith("yuna:reqs"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_my_requests(update, context, user_id, page)
        return

    # --- پشتیبانی (فاز ب۴): سؤالات پرتکرار + پیام به تیم ---
    if data == "yuna:sup":
        await query.answer()
        await _show(update, context, support_text(context), support_keyboard())
        return

    if data.startswith("yuna:sup_faq:"):
        try:
            faq_idx = int(parts[2]) if len(parts) > 2 else -1
        except ValueError:
            faq_idx = -1
        if not (0 <= faq_idx < len(SUPPORT_FAQ)):
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return
        await query.answer()
        await _show(
            update, context, support_faq_text(faq_idx, context), support_faq_keyboard()
        )
        return

    if data == "yuna:sup_new":
        await query.answer()
        # اگر تیکت بازی با سؤالِ بی‌پاسخ هست، پرامپت باز نمی‌شود تا
        # متن کاربر گم نشود؛ تیکتِ پاسخ‌داده ادامه پیدا می‌کند (سؤال
        # بعدی همان تیکت) و تیکتِ بسته/نبود تیکت، تیکتِ تازه می‌سازد.
        active = db.get_active_support_ticket(user_id)
        if active and str(active.get("status") or "") == "open":
            await _show(
                update,
                context,
                pick_text("support_exists", context),
                back_keyboard(),
            )
            return
        state = _state(context)
        state["sup_pending"] = {
            "user_id": user_id,
            "username": query.from_user.username,
            "expires": time.time() + SUP_PENDING_TTL,
        }
        _set_state(context, state)
        ask_key = (
            "support_followup_ask"
            if active and str(active.get("status") or "") == "answered"
            else "support_ask"
        )
        await _show(
            update,
            context,
            pick_text(ask_key, context) or pick_text("support_ask", context),
            InlineKeyboardMarkup(
                [[ib("❌ لغو", callback_data="yuna:sup_cancel", style="danger")]]
            ),
        )
        return

    if data == "yuna:sup_cancel":
        await query.answer()
        state.pop("sup_pending", None)
        _set_state(context, state)
        await _show(update, context, support_text(context), support_keyboard())
        return

    await query.answer(Msg.INVALID_COMMAND)
