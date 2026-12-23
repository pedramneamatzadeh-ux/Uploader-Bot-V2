"""پرسش‌ها و هلپرهای مشترک فلوی آپلود."""

import logging
import re
import sqlite3
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes, ConversationHandler
from typing import Any, List, Optional

from ...config import config
from ...constants import (
    OTHER_SEASONS,
    ALL_QUALITIES,
    EPISODE_IDS_HINT,
    ANIME_NAME,
    ANIME_TYPE,
    CONFIRM,
    CUSTOM_AIRING,
    DB_SELECT,
    EPISODE_RANGE,
    MOVIE_NUM,
    MULTI_QUALITY,
    MULTI_QUALITY_CHANNEL,
    PART_NUM,
    SEASON_NUM,
    Msg,
)
from ...database import db
from ...decorators import admin_only
from ...keyboards import (
    UPLOAD_CANCEL_INLINE,
    airing_status_keyboard,
    db_select_page1_keyboard,
    db_select_page2_keyboard,
    main_menu_for,
    movie_keyboard,
    part_keyboard,
    quality_multiselect_keyboard,
    season_keyboard,
)
from ...utils import (
    PANEL_MSG_KEY,
    is_other_season_name,  # R53
    normalize_other_season,  # R53
    season_part_text,  # R53
    unique_number_suffix,  # R53
    build_download_link,
    get_default_channel_chat_id,
    go_to_main_menu,
    register_panel_message,
    normalize_digits,
    normalize_optional_text,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)

logger = logging.getLogger(__name__)

CANCEL_TEXT = "لغو آپلود"

PAGE1_TEXT = (
    "📤 فرآیند آپلود شروع شد!\n\n"
    "از کدام دیتابیس می‌خواهی استفاده کنی؟"
)

PAGE2_TEXT = (
    "🗃️ دیتابیس‌های سفارشی:\n\n"
    "یکی را برای آپلود انتخاب کن:"
)

MULTISELECT_PROMPT = (
    "📹 کیفیت‌ها را انتخاب کن (ضربه = سلکت/آنسلت؛ چندتایی مجاز) "
    "و سپس «ثبت انتخاب‌ها» را بزن:"
)

_SEASON_TEXT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 .:_/()-]*$")

EPISODE_QUESTION_TEXT = (
    "قسمت یا محدودهٔ قسمت‌ها را وارد کن. " + EPISODE_IDS_HINT
)

# R54: برای فرعی‌ها (OVA/ONA/Special/Spin-off) کد قسمت هم می‌تواند
# غیرعددی باشد (مثلاً 20.5 یا 19R — درخواست کاربر)؛ متن سؤال هم همین
# را می‌گوید تا کاربر بداند فقط عدد لازم نیست.
OTHER_EPISODE_QUESTION_TEXT = (
    "قسمت یا کد قسمت را وارد کن. "
    "عدد یا بازه (مثلاً 2 یا 1-12) یا کدی مثل 20.5 یا 19R."
)


def episode_question_text_for(season: Optional[str]) -> str:
    """R54: متن سؤال قسمت بر اساس فصل — فرعی ⇒ راهنمای کد غیرعددی."""
    if is_other_season_name(season):
        return OTHER_EPISODE_QUESTION_TEXT
    return EPISODE_QUESTION_TEXT


# ============================================================================
# R18: بستن پیام سؤال پس از جواب تایپی — سؤال به «✅ ثبت شد: <جواب>»
# (بدون هیچ دکمهٔ اینلاین) ویرایش می‌شود و پیام جواب کاربر پاک می‌شود.
# سؤال‌های دکمه‌ای خودشان در لحظهٔ فشار ادیت می‌شوند (دست‌نخورده).
# ============================================================================
QUESTION_MID_KEY = "_question_mid"


def set_question_message(context: Any, message_id) -> None:
    """message_id سؤال تایپیِ فعلی را برای بستن هنگام جواب ثبت می‌کند."""
    if not message_id:
        return
    try:
        context.user_data[QUESTION_MID_KEY] = message_id
    except (AttributeError, TypeError):
        pass


def clear_question_message(context: Any) -> None:
    """سؤال تایپیِ در انتظاری وجود ندارد (مثلاً جواب دکمه‌ای داده شده)."""
    try:
        context.user_data.pop(QUESTION_MID_KEY, None)
    except (AttributeError, TypeError):
        pass


async def close_question_message(
    context: Any,
    chat_id,
    answer_display: str,
) -> None:
    """سؤال ثبت‌شده را به «✅ ثبت شد: <جواب>» بدون دکمه ویرایش می‌کند.

    mid از فهرست پنل‌های بازِ R15 هم خارج می‌شود تا panel_gate بعداً آن
    را به «پنل بسته شد» تغییر ندهد. خطای ویرایش (پیام حذف‌شده/قدیمی)
    هرگز جلوی ادامهٔ فلؤ را نمی‌گیرد.
    """
    try:
        mid = context.user_data.pop(QUESTION_MID_KEY, None)
    except (AttributeError, TypeError):
        mid = None
    if not mid:
        return
    try:
        lst = context.chat_data.get(PANEL_MSG_KEY)
        if lst and mid in lst:
            lst.remove(mid)
    except (AttributeError, TypeError):
        pass
    edit = getattr(getattr(context, "bot", None), "edit_message_text", None)
    if edit is None:
        return
    try:
        await edit(
            chat_id=chat_id,
            message_id=mid,
            text=f"✅ ثبت شد: {answer_display}",
            reply_markup=None,
        )
    except TelegramError:
        pass


async def delete_answer_message(context: Any, message: Any) -> None:
    """پیام جواب تایپی کاربر را پاک می‌کند (R18). هرگز استثنا نمی‌دهد.

    باید بعد از ارسال پیام بعدی صدا زده شود — reply به پیامِ
    حذف‌شده در Bot API خطا می‌دهد.
    """
    if not message:
        return
    dm = getattr(getattr(context, "bot", None), "delete_message", None)
    if dm is None:
        return
    try:
        await dm(chat_id=message.chat_id, message_id=message.message_id)
    except TelegramError:
        pass


# پذیرش متن انگلیسی برای «سایر» در سؤال فصل (OVA/ONA/…)
# R23: متن در ثابت مشترک — دکمهٔ «◀️ بازگشت» زیرصفحهٔ «سایر» هم از آن
# استفاده می‌کند.
SEASON_QUESTION_TEXT = (
    "فصل چند هست؟ (یکی از دکمه‌ها را بزن یا عدد/متن تایپ کن)"
)


async def _send_season_question(target: Any, context: Any = None) -> None:
    sent = await target.reply_text(
        SEASON_QUESTION_TEXT,
        reply_markup=season_keyboard(),
    )
    if context is not None:
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)


def is_other_season(season) -> bool:
    """R17: فصل از نوع «سایر» است (OVA/ONA/Special — بدون حساسیت حروف)."""
    return (season or "").strip().lower() in {
        s.lower() for s in OTHER_SEASONS
    }


def _part_question_text(season_display: str, is_other: bool = False) -> str:
    # R17: برای سایر‌فصل‌ها به‌جای پارت، «شماره» پرسیده می‌شود
    # R53: عنوان «فرعی» به‌جای «فصل» برای OVA/ONA/Special/Spin-off
    question = "شماره چند هست؟" if is_other else "پارت چند هست؟"
    head = "فرعی" if is_other else "فصل"
    return f"✅ {head}: {season_display}\n\n{question}"


# R19: متن سؤال «سینمایی چندم» — مشترک بین هر دو مسیر (هویت و next_ep)
MOVIE_QUESTION_TEXT = (
    "سینمایی چندم هست؟\n"
    "(یکی از دکمه‌ها را بزن یا عدد/برچسب کوتاه تایپ کن — مثلاً 4 یا "
    "«ویژه» — اگر شماره ندارد «➖ شماره ندارد» را بزن)"
)


async def _send_movie_question(target: Any, context: Any = None) -> None:
    sent = await target.reply_text(
        MOVIE_QUESTION_TEXT,
        reply_markup=movie_keyboard(),
    )
    if context is not None:
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)


# ============================================================================
# R53 — شماره‌گذاری آزاد سینمایی/فرعی + تشخیص برخورد شماره
# ============================================================================

# برچسب آزاد کوتاه: عدد/حروف (فارسی یا انگلیسی) + فاصله/خط تیره/نقطه
_FREE_NUMBER_PATTERN = re.compile(
    r"^[0-9A-Za-z\u0600-\u06FF][0-9A-Za-z\u0600-\u06FF ._/()-]*$"
)


def is_valid_free_number(text: str) -> bool:
    """R53: شمارهٔ آزاد معتبر است؟ (عدد یا برچسب کوتاه حداکثر ۲۰ کاراکتر)."""
    value = (text or "").strip()
    if not value or len(value) > 20:
        return False
    return bool(_FREE_NUMBER_PATTERN.match(value))


def _movie_existing_numbers(context) -> List[str]:
    """R53: شماره‌های فعلیِ سینمایی‌های همین انیمه (برای تشخیص برخورد)."""
    name = context.user_data.get("anime_name") or ""
    try:
        groups = db.get_upload_groups(name)
    except Exception:      # noqa: BLE001 — برخوردیابی نباید فلو را بشکند
        logger.exception("خواندن گروه‌های انیمه برای برخورد شماره ناموفق بود")
        return []
    return [
        (group.get("season_num") or "").strip()
        for group in groups
        if group.get("is_cinema")
    ]


def movie_number_collision(context, num: str) -> int:
    """R53: چند لینک با همین شمارهٔ سینمایی از قبل هست؟ (۰ = بدون برخورد)."""
    target = (num or "").strip()
    existing = _movie_existing_numbers(context)
    if target not in existing:
        return 0
    name = context.user_data.get("anime_name") or ""
    for group in db.get_upload_groups(name):
        if group.get("is_cinema") and (group.get("season_num") or "").strip() == target:
            return int(group.get("links") or 0)
    return 1


def other_number_collision(context, season: str, num: str) -> int:
    """R53: چند لینک با همین (فرعی، شماره) از قبل هست؟ (۰ = بدون برخورد)."""
    name = context.user_data.get("anime_name") or ""
    target = (num or "").strip()
    try:
        groups = db.get_upload_groups(name)
    except Exception:      # noqa: BLE001
        logger.exception("خواندن گروه‌های انیمه برای برخورد شماره ناموفق بود")
        return 0
    for group in groups:
        if group.get("is_cinema"):
            continue
        if (group.get("season_num") or "").strip().lower() != (season or "").strip().lower():
            continue
        if (group.get("part_num") or "").strip() == target:
            return int(group.get("links") or 0)
    return 0


def other_existing_numbers(context, season: str) -> List[str]:
    """R53: شماره‌های فعلیِ یک فرعی خاص (مثلاً همهٔ OVAها)."""
    name = context.user_data.get("anime_name") or ""
    try:
        groups = db.get_upload_groups(name)
    except Exception:      # noqa: BLE001
        return []
    result = []
    for group in groups:
        if group.get("is_cinema"):
            continue
        if (group.get("season_num") or "").strip().lower() != (season or "").strip().lower():
            continue
        result.append((group.get("part_num") or "").strip())
    return result


async def ask_number_duplicate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    kind: str,
    season: str,
    num: str,
    links: int,
) -> None:
    """R53: سؤال «همان است یا جدا؟» هنگام برخورد شماره.

    kind: "movie" یا "other". شمارهٔ درخواستی در user_data می‌ماند
    (pending_number) تا با mdup:same / mdup:new ادامه پیدا کند.
    """
    from ...keyboards import ib

    display = num if num else "بدون شماره"
    if kind == "movie":
        existing = _movie_existing_numbers(context)
        new_num = unique_number_suffix(existing, num)
        new_label = new_num if new_num else "بدون شماره"
        text = Msg.NUMBER_DUP_MOVIE.format(label=display, links=links)
        new_btn = Msg.NUMBER_DUP_NEW_MOVIE_BTN.format(label=new_label)
    else:
        existing = other_existing_numbers(context, season)
        new_num = unique_number_suffix(existing, num)
        new_label = new_num if new_num else "بدون شماره"
        label = num if num else "بدون شماره"
        text = Msg.NUMBER_DUP_OTHER.format(
            season=season, label=label, links=links
        )
        new_btn = Msg.NUMBER_DUP_NEW_OTHER_BTN.format(label=new_label)

    context.user_data["pending_number"] = {
        "kind": kind,
        "season": season,
        "num": num,
        "new_num": new_num,
    }

    keyboard = InlineKeyboardMarkup(
        [
            [
                ib(
                    Msg.NUMBER_DUP_SAME_BTN,
                    callback_data="mdup:same",
                    style="success",
                )
            ],
            [
                ib(
                    new_btn,
                    callback_data="mdup:new",
                    style="primary",
                )
            ],
        ]
    )

    if update.callback_query:
        await update.callback_query.edit_message_text(
            text, reply_markup=keyboard
        )
    else:
        sent = await update.effective_message.reply_text(
            text, reply_markup=keyboard
        )
        register_panel_message(context, sent.message_id)


async def _ask_anime_name_for(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    query = update.callback_query
    if query:
        sent = await context.bot.send_message(
            chat_id=query.from_user.id,
            text="اسم انیمه را وارد کن: (فقط حروف انگلیسی)",
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)
