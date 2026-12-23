"""شماره فیلم/فصل/پارت/بازه قسمت."""

import logging
import re
import sqlite3
import uuid

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler
from typing import Any, List

from ...config import config
from ...constants import (
    ALL_QUALITIES,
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
    season_other_keyboard,
)
from ...utils import (
    build_download_link,
    is_other_season_name,  # R53
    get_default_channel_chat_id,
    go_to_main_menu,
    register_panel_message,
    normalize_digits,
    normalize_id_list_text,
    normalize_optional_text,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)

from .cancel import cancel_upload
from .common import (
    CANCEL_TEXT,
    EPISODE_QUESTION_TEXT,
    MULTISELECT_PROMPT,
    episode_question_text_for,
    _SEASON_TEXT_PATTERN,
    SEASON_QUESTION_TEXT,
    _part_question_text,
    ask_number_duplicate,
    clear_question_message,
    close_question_message,
    delete_answer_message,
    is_other_season,
    is_valid_free_number,
    movie_number_collision,
    normalize_other_season,
    other_number_collision,
    set_question_message,
)

logger = logging.getLogger(__name__)


# ============================================================================
# شماره فیلم سینمایی
# ============================================================================
async def _apply_movie_number(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    num: str,
    display: str,
) -> int:
    """R53: ثبت شمارهٔ سینمایی و رفتن به انتخاب کیفیت (هر دو مسیر)."""
    context.user_data["season_num"] = num
    context.user_data["part_num"] = ""
    context.user_data["episode_range"] = "1"
    context.user_data.pop("pending_number", None)

    query = update.callback_query
    if query:
        await query.edit_message_text(f"✅ سینمایی شماره: {display}")
        # R18: سؤال سینمایی با دکمه جواب داده شد — پیام خودش ادیت شد و
        # سؤال تایپیِ در انتظاری باقی نمانده.
        clear_question_message(context)
        sent = await context.bot.send_message(
            chat_id=query.from_user.id,
            text=MULTISELECT_PROMPT,
            reply_markup=quality_multiselect_keyboard(
                [], bluray=context.user_data.get("is_bluray", 0)
            ),
        )
    else:
        message = update.effective_message
        if message:
            # R18: سؤال «سینمایی چندم» بسته + پیام جواب پاک می‌شود
            await close_question_message(context, message.chat_id, display)
            sent = await message.reply_text(
                MULTISELECT_PROMPT,
                reply_markup=quality_multiselect_keyboard(
                    [], bluray=context.user_data.get("is_bluray", 0)
                ),
            )
            await delete_answer_message(context, message)
        else:
            return MULTI_QUALITY
    register_panel_message(context, sent.message_id)
    return MULTI_QUALITY


async def _movie_dup_answer(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    data: str,
) -> int:
    """R53: پاسخ سؤال «همان فیلم است یا فیلم جدا؟»."""
    query = update.callback_query
    if query:
        await query.answer()
    pending = context.user_data.get("pending_number") or {}
    if pending.get("kind") != "movie":
        return MOVIE_NUM
    if data == "mdup:same":
        num = pending.get("num") or ""
        display = num if num else "ندارد"
    else:
        num = pending.get("new_num") or ""
        display = num if num else "بدون شماره"
    return await _apply_movie_number(update, context, num, display)


@admin_only
async def movie_num_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    if not query or not query.data:
        return MOVIE_NUM

    await query.answer()
    data = query.data

    # R53: پاسخ سؤال برخورد شماره (mdup:same / mdup:new)
    if data in ("mdup:same", "mdup:new"):
        return await _movie_dup_answer(update, context, data)

    value = data.split(":", 1)[1]
    if value == "none":
        # R19: سینمایی بدون شماره — season_num خالی (مثل pn:none در پارت)
        num = ""
        display = "ندارد"
    elif is_valid_free_number(value):
        num = value
        display = value
    else:
        return MOVIE_NUM

    # R53: اگر همین شماره از قبل هست، بپرس «همان است یا جدا؟»
    collision = movie_number_collision(context, num)
    if collision:
        await ask_number_duplicate(update, context, "movie", "", num, collision)
        return MOVIE_NUM

    return await _apply_movie_number(update, context, num, display)


@admin_only
async def receive_movie_num(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if not update.message or not update.message.text:
        return MOVIE_NUM

    text = update.message.text.strip()
    if text == CANCEL_TEXT:
        return await cancel_upload(update, context)

    text = normalize_digits(text)
    cleaned = normalize_optional_text(text)

    # R19: «ندارد» (و هم‌معنی‌هایش) ⇒ سینمایی بدون شماره — مثل پارت
    # R53: علاوه بر عدد، برچسب کوتاه آزاد هم پذیرفته می‌شود (مثلاً «ویژه»)
    if cleaned == "":
        num = ""
        display = "ندارد"
    elif cleaned.isdigit() and int(cleaned) > 0:
        num = cleaned
        display = cleaned
    elif is_valid_free_number(cleaned):
        num = cleaned
        display = cleaned
    else:
        await update.message.reply_text(
            "❌ عدد (مثلاً 4) یا برچسب کوتاه (مثلاً ویژه) یا «ندارد» وارد کن:",
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        return MOVIE_NUM

    # R53: برخورد شماره ⇒ سؤال «همان است یا جدا؟»
    collision = movie_number_collision(context, num)
    if collision:
        await ask_number_duplicate(update, context, "movie", "", num, collision)
        return MOVIE_NUM

    return await _apply_movie_number(update, context, num, display)


# ============================================================================
# فصل (دکمه ۱ تا ۴ + «سایر»)
# ============================================================================
@admin_only
async def season_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    if not query or not query.data:
        return SEASON_NUM

    await query.answer()

    if query.data == "sn_back":
        # R23: از زیرصفحهٔ «سایر» به انتخاب عددی فصل برگشت
        await query.edit_message_text(
            SEASON_QUESTION_TEXT,
            reply_markup=season_keyboard(),
        )
        set_question_message(context, query.message.message_id)
        return SEASON_NUM

    if query.data == "sn:other":
        # R17: زیرصفحهٔ «سایر» — دکمه‌های OVA/ONA/Special + تایپ دستی
        await query.edit_message_text(
            "📝 سایر — یکی از دکمه‌ها را بزن یا تایپ کن "
            "(مثلاً OVA یا ONA یا Special):",
            reply_markup=season_other_keyboard(),
        )
        # R18: همان پیام همچنان سؤال تایپیِ در انتظار است
        set_question_message(context, query.message.message_id)
        return SEASON_NUM

    if query.data.startswith("sn_other:"):
        # R17: انتخاب OVA/ONA/Special ⇒ سؤال بعدی «شماره» است نه «پارت»
        value = query.data.split(":", 1)[1]
        context.user_data["season_num"] = value
        await query.edit_message_text(
            _part_question_text(value, is_other=True),
            reply_markup=part_keyboard(other=True),
        )
        # R18: پیام (ادیت‌شده) اکنون سؤال تایپیِ پارت/شماره است
        set_question_message(context, query.message.message_id)
        return PART_NUM

    num = query.data.split(":", 1)[1]
    context.user_data["season_num"] = num

    await query.edit_message_text(
        _part_question_text(num),
        reply_markup=part_keyboard(),
    )
    # R18: پیام (ادیت‌شده) اکنون سؤال تایپیِ پارت است
    set_question_message(context, query.message.message_id)
    return PART_NUM


@admin_only
async def receive_season_num(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if not update.message or not update.message.text:
        return SEASON_NUM

    text = update.message.text.strip()
    if text == CANCEL_TEXT:
        return await cancel_upload(update, context)

    text = normalize_digits(text)

    if not text:
        await update.message.reply_text(
            "❌ فصل نمی‌تواند خالی باشد:",
            reply_markup=season_keyboard(),
        )
        return SEASON_NUM

    # R53: «Spin-off» (و Spin-off) تایپی ⇒ مقدار استاندارد OTHER_SEASONS
    normalized_other = normalize_other_season(text)
    if normalized_other:
        text = normalized_other

    if text.isdigit():
        if int(text) <= 0:
            await update.message.reply_text(
                "❌ فصل باید عددی بزرگ‌تر از صفر باشد:",
                reply_markup=season_keyboard(),
            )
            return SEASON_NUM
    elif not normalized_other and not _SEASON_TEXT_PATTERN.match(text):
        await update.message.reply_text(
            "❌ فقط عدد (مثلاً 2) یا متن انگلیسی (مثلاً OVA یا Spin-off) وارد کن:",
            reply_markup=season_keyboard(),
        )
        return SEASON_NUM

    context.user_data["season_num"] = text

    # R18: سؤال فصل بسته می‌شود («✅ ثبت شد: …» بدون دکمه)
    await close_question_message(context, update.message.chat_id, text)

    # R17: فصل‌های «سایر» (OVA/ONA/Special) ⇒ «شماره چند هست؟»
    other = is_other_season(text)
    sent = await update.message.reply_text(
        _part_question_text(text, is_other=other),
        reply_markup=part_keyboard(other=other),
    )
    register_panel_message(context, sent.message_id)
    set_question_message(context, sent.message_id)
    await delete_answer_message(context, update.message)
    return PART_NUM


# ============================================================================
# پارت (دکمه ۱ تا ۴ + «پارت ندارد»)
# ============================================================================
async def _apply_part_number(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    num: str,
    display: str,
) -> int:
    """R53: ثبت شماره/پارت و رفتن به سؤال محدودهٔ قسمت‌ها (هر دو مسیر)."""
    context.user_data["part_num"] = num
    context.user_data.pop("pending_number", None)

    # R17: برچسب «شماره» برای سایر‌فصل‌ها + لغو اینلاین زیر سؤال قسمت
    label = (
        "شماره"
        if is_other_season(context.user_data.get("season_num"))
        else "پارت"
    )
    # R54: فرعی‌ها ⇒ راهنمای کد غیرعددی (20.5 / 19R)
    qtext = episode_question_text_for(
        context.user_data.get("season_num") or ""
    )
    body = f"✅ {label}: {display}\n\n{qtext}"
    query = update.callback_query
    if query:
        await query.edit_message_text(body, reply_markup=UPLOAD_CANCEL_INLINE)
        # R18: پیام (ادیت‌شده) اکنون سؤال تایپیِ محدودهٔ قسمت‌ها است
        if query.message:
            set_question_message(context, query.message.message_id)
        return EPISODE_RANGE

    message = update.effective_message
    if message:
        # R18: سؤال پارت/شماره بسته می‌شود («✅ ثبت شد: …» بدون دکمه)
        await close_question_message(context, message.chat_id, display)
        sent = await message.reply_text(body, reply_markup=UPLOAD_CANCEL_INLINE)
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)
        await delete_answer_message(context, message)
    return EPISODE_RANGE


async def _part_dup_answer(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    data: str,
) -> int:
    """R53: پاسخ سؤال «همان است یا جدا؟» برای شمارهٔ فرعی‌ها."""
    query = update.callback_query
    if query:
        await query.answer()
    pending = context.user_data.get("pending_number") or {}
    if pending.get("kind") != "other":
        return PART_NUM
    if data == "mdup:same":
        num = pending.get("num") or ""
        display = num if num else "ندارد"
    else:
        num = pending.get("new_num") or ""
        display = num if num else "بدون شماره"
    return await _apply_part_number(update, context, num, display)


@admin_only
async def part_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    if not query or not query.data:
        return PART_NUM

    await query.answer()
    data = query.data

    # R53: پاسخ سؤال برخورد شماره (mdup:same / mdup:new)
    if data in ("mdup:same", "mdup:new"):
        return await _part_dup_answer(update, context, data)

    if data == "pn:none":
        num = ""
        display = "ندارد"
    else:
        value = data.split(":", 1)[1]
        num = value
        display = value

    # R53: برای فرعی‌ها (OVA/ONA/Special/Spin-off) برخورد شماره ⇒ سؤال
    season = context.user_data.get("season_num") or ""
    if is_other_season_name(season):
        collision = other_number_collision(context, season, num)
        if collision:
            await ask_number_duplicate(
                update, context, "other", season, num, collision
            )
            return PART_NUM

    return await _apply_part_number(update, context, num, display)


@admin_only
async def receive_part_num(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if not update.message or not update.message.text:
        return PART_NUM

    text = update.message.text.strip()
    if text == CANCEL_TEXT:
        return await cancel_upload(update, context)

    text = normalize_digits(text)
    cleaned = normalize_optional_text(text)
    season = context.user_data.get("season_num") or ""
    is_other = is_other_season_name(season)

    if cleaned == "":
        num = ""
        display = "ندارد"
    elif cleaned.isdigit() and int(cleaned) > 0:
        num = cleaned
        display = cleaned
    elif is_other and is_valid_free_number(cleaned):
        # R53: شمارهٔ فرعی‌ها می‌تواند برچسب کوتاه باشد (مثلاً «ویژه»)
        num = cleaned
        display = cleaned
    else:
        if is_other:
            error = "❌ عدد (مثلاً 1) یا برچسب کوتاه یا «ندارد» وارد کن:"
        else:
            error = "❌ فقط عدد (مثلاً 1) یا «ندارد» وارد کن:"
        await update.message.reply_text(
            error,
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        return PART_NUM

    # R53: برخورد شماره برای فرعی‌ها ⇒ سؤال «همان است یا جدا؟»
    if is_other:
        collision = other_number_collision(context, season, num)
        if collision:
            await ask_number_duplicate(
                update, context, "other", season, num, collision
            )
            return PART_NUM

    return await _apply_part_number(update, context, num, display)


# ============================================================================
# محدوده قسمت‌ها (نرمال‌سازی ارقام فارسی → انگلیسی)
# ============================================================================
@admin_only
async def receive_episode_range(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if not update.message or not update.message.text:
        return EPISODE_RANGE

    text = update.message.text.strip()
    if text == CANCEL_TEXT:
        return await cancel_upload(update, context)

    text = normalize_digits(text)
    # R54: برای فرعی‌ها (OVA/ONA/Special/Spin-off) کد قسمت می‌تواند
    # غیرعددی باشد (مثلاً 20.5 یا 19R — درخواست کاربر)؛ سریالی عادی
    # همان فرمت‌های عددی قبلی را دارد.
    season = context.user_data.get("season_num") or ""
    is_other = is_other_season_name(season)
    valid, error = validate_episode_input(text)
    stored = ""
    if valid:
        # R22: ذخیرهٔ یکدست (ارقام انگلیسی، بدون فاصله)
        stored = normalize_id_list_text(text)
    elif is_other:
        free = " ".join(text.split()).replace("٫", ".")
        if is_valid_free_number(free):
            stored = free
            valid, error = True, ""
        else:
            error = (
                "برای فرعی‌ها عدد/بازه (مثلاً 2 یا 1-12) یا کد کوتاه "
                "(مثلاً 20.5 یا 19R) وارد کن."
            )
    if not valid:
        await update.message.reply_text(
            f"❌ {error}\nدوباره وارد کن:",
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        return EPISODE_RANGE

    context.user_data["episode_range"] = stored

    # R18: سؤال محدودهٔ قسمت‌ها بسته + پیام جواب پاک می‌شود
    await close_question_message(context, update.message.chat_id, text)
    sent = await update.message.reply_text(
        MULTISELECT_PROMPT,
        reply_markup=quality_multiselect_keyboard(
            [], bluray=context.user_data.get("is_bluray", 0)
        ),
    )
    register_panel_message(context, sent.message_id)
    await delete_answer_message(context, update.message)
    return MULTI_QUALITY
