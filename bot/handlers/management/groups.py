"""سطح ۲: گروه‌های فصل/پارت/فیلم."""

import logging
import sqlite3
import uuid
from collections import Counter
from typing import Optional

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    ALL_QUALITIES,
    MANAGE_DETAIL,
    MANAGE_EDIT,
    MANAGE_EPISODES,
    MANAGE_GROUP_PHOTO,
    MANAGE_GROUPS,
    MANAGE_LIST,
    MANAGE_QUALITIES,
    MANAGE_SEARCH,
    UPLOAD_FIELD_MAP,
    Msg,
)
from ...database import db
from ...decorators import admin_only
from ...keyboards import (
    ib,
    build_add_quality_keyboard,
    build_pagination_row,
    build_quality_edit_keyboard,
    main_menu_for,
)
from ...utils import (
    build_download_link,
    fmt_tehran,
    get_database_name,
    get_default_channel_chat_id,
    go_to_main_menu,
    normalize_optional_text,
    parse_range,
    safe_edit_or_send,
    total_pages,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)
# ۲.۰.۵: parse_photo_ref از .summary درون هندلر ایمپورت می‌شود (چرخهٔ ایمپورت)

from .common import _group_label, _manage

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# سطح ۲: گروه‌های فصل/پارت (سینمایی: شماره فیلم)
# ---------------------------------------------------------------------------
async def show_group_list(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    manage = _manage(context)
    display = manage.get("display_name") or manage.get("name") or ""
    groups = manage.get("l2") or []

    manage["level"] = 2
    for key in ("season", "part", "episode", "l3", "l4"):
        manage.pop(key, None)


    # عنوان از محتوای گروه‌ها ساخته می‌شود (نام مخلوط: هم فصل هم فیلم)
    has_series = any(not group.get("is_cinema") for group in groups)
    has_movie = any(group.get("is_cinema") for group in groups)
    if has_series and has_movie:
        title = f"🎬 {display} — فصل‌ها / فیلم‌ها:\n\n"
    elif has_movie:
        title = f"🎞️ {display} — فیلم‌ها:\n\n"
    else:
        title = f"🎬 {display} — فصل‌ها / پارت‌ها:\n\n"

    keyboard = []

    if not groups:
        text = title + "چیزی یافت نشد. 😕"
    else:
        # R12-2: اگر گروه چند نام واقعی دارد، نام واقعی هر عضو
        # قبل از برچسب فصل/پارت نوشته می‌شود.
        distinct_names = {
            group.get("anime_name") for group in groups
        }
        # B15: برچسب بلند «نام واقعی — فصل» فقط وقتی لازم است که
        # برچسب‌های کوتاهِ اعضا با هم تداخل کنند؛ وگرنه همان
        # Season/Movie استاندارد (درخواست کاربر — مثال Re:Zero).
        _short_labels = [
            _group_label(
                group.get("season_num") or "",
                group.get("part_num") or "",
                bool(group.get("is_cinema")),
            )
            for group in groups
        ]
        multi_name = (
            len(distinct_names) > 1
            and len(set(_short_labels)) < len(_short_labels)
        )

        lines = []
        for idx, group in enumerate(groups):
            label = _group_label(
                group.get("season_num") or "",
                group.get("part_num") or "",
                bool(group.get("is_cinema")),
            )
            if multi_name and group.get("anime_name"):
                label = f"{group['anime_name']} — {label}"
            if group.get("session_id"):
                # B1: عضو لینک‌محور — یک لینک با alias اختصاصی
                label += " — 🔗 لینک جدا"
            lines.append(
                f"{idx + 1}. {label} ({group.get('links', 0)} لینک)"
            )

            short = label if len(label) <= 40 else label[:37] + "..."
            keyboard.append(
                [
                    ib(
                        short,
                        callback_data=f"m2:{idx}",
                        style="primary",
                    )
                ]
            )

        text = title + "\n".join(lines)

    # ۲.۰.۵: دکمهٔ «عکس پنل فصل» کل انیمه — بالای دکمهٔ خانوادگی.
    # عکسِ ست‌شده روی پنل لینک فصلِ همهٔ فصل‌ها/فیلم‌های انیمه می‌آید.
    try:
        _photo_names = {
            group.get("anime_name")
            for group in groups
            if group.get("anime_name")
        } or ({display} if display else set())
        photo_on = any(
            db.get_group_panel_photo(name) for name in _photo_names
        )
    except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
        photo_on = False
    keyboard.append(
        [
            ib(
                "🖼️ عکس پنل فصل دارد ✅"
                if photo_on
                else "🖼️ عکس پنل فصل ندارد",
                callback_data="mg_group_photo",
                style="success",  # ۲.۰.۶: درخواست مالک — سبز
            )
        ]
    )

    # ۲.۰.۳: دکمهٔ «خانوادگی» کل انیمه — بالای «📛 فهرست اسم‌ها»، سبز.
    # زدن آن همهٔ فصل‌ها/پارت‌ها/فیلم‌های انیمه را یک‌جا علامت می‌زند.
    try:
        family_names = {
            group.get("anime_name") for group in groups if group.get("anime_name")
        } or ({display} if display else set())
        family_on = any(db.anime_is_family(name) for name in family_names)
    except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
        family_on = False
    keyboard.append(
        [
            ib(
                "👨‍👩‍👧 خانوادگی است ✅ — بردار"
                if family_on
                else "👨‍👩‍👧 خانوادگی نیست — علامت بزن",
                callback_data="mg_family_anime",
                style="success",
            )
        ]
    )

    # R16: اسم‌های جستجوی اضافی — دامنهٔ کل انیمه
    keyboard.append(
        [
            ib(
                "📛 فهرست اسم‌ها",
                callback_data="mg_extra:anime",
                # R23: درخواست کاربر — این دکمه سبز شود
                style="success",
            ),
        ]
    )

    keyboard.append(
        [
            ib("◀️ بازگشت", callback_data="mg_back"),
            ib(
                "🏠 منوی اصلی", callback_data="back_to_main"
            ),
        ]
    )

    markup = InlineKeyboardMarkup(keyboard)
    msg_id = manage.get("list_message_id")
    new_id = await safe_edit_or_send(context, chat_id, text, markup, msg_id)
    manage["list_message_id"] = new_id
    context.user_data["manage"] = manage


# ---------------------------------------------------------------------------
# ۲.۰.۵: عکس اختصاصی پنل لینک فصل (کل انیمه) — الگوی عکس خلاصه (R33)
# ۲.۰.۶: صفحهٔ درجا (مثل پنل خلاصه): افزودن/تغییر و حذف با دکمه
# ---------------------------------------------------------------------------
async def show_group_photo_screen(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    """صفحهٔ عکس پنل فصل انیمه — خودِ پیام لیست درجا ویرایش می‌شود."""
    manage = _manage(context)
    display = manage.get("display_name") or manage.get("name") or ""
    try:
        has_photo = any(
            db.get_group_panel_photo(name) for name in _group_photo_names(manage)
        )
    except Exception:  # noqa: BLE001 — وضعیت نباید صفحه را بشکند
        has_photo = False
    text = (
        f"🖼️ عکس پنل فصل — {display}\n\n"
        f"وضعیت عکس: {'دارد ✅' if has_photo else 'ندارد ❌'}\n\n"
        "این عکس روی پنل لینک فصلِ همهٔ فصل‌ها و فیلم‌های این انیمه "
        "می‌آید؛ در نبودش بنر یونا می‌ماند."
    )
    # ۲.۰.۷: وقتی عکس دارد، «تغییر» و «حذف» کنار هم در یک ردیف‌اند و حذف آبی است.
    add_or_change = ib(
        "🔄 تغییر عکس" if has_photo else "➕ افزودن عکس",
        callback_data="mg_group_photo_add",
        style="success",
    )
    if has_photo:
        keyboard = [
            [
                add_or_change,
                ib(
                    "🗑️ حذف عکس",
                    callback_data="mg_group_photo_del",
                    style="primary",  # آبی (درخواست مالک در ۲.۰.۷)
                ),
            ]
        ]
    else:
        keyboard = [[add_or_change]]
    keyboard.append([ib("◀️ بازگشت", callback_data="mg_group_photo_back")])
    markup = InlineKeyboardMarkup(keyboard)
    msg_id = manage.get("list_message_id")
    new_id = await safe_edit_or_send(context, chat_id, text, markup, msg_id)
    manage["list_message_id"] = new_id
    context.user_data["manage"] = manage


def _group_photo_names(manage) -> list:
    """نام‌های واقعی اعضای همین انیمه در سطح ۲ (برای ثبت عکس روی همه)."""
    names = {
        group.get("anime_name")
        for group in (manage.get("l2") or [])
        if group.get("anime_name")
    }
    if not names and manage.get("name"):
        names = {manage["name"]}
    return sorted(names)


def _usable_group_photo_id(photo) -> Optional[str]:
    """امن‌ترین سایز عکس آپلودشده (همان قاعدهٔ R32 عکس خلاصه)."""
    if not photo:
        return None
    sizes = [
        item
        for item in photo
        if isinstance(getattr(item, "file_id", None), str) and item.file_id
    ]
    if not sizes:
        return None
    return sizes[-1].file_id


@admin_only
async def handle_group_photo(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """گیرندهٔ عکس پنل فصل (state انتظار عکس) — عکس مستقیم آپلودشده."""
    manage = _manage(context)
    message = update.message
    chat_id = message.chat_id

    if not message.photo:
        await message.reply_text("❌ پیام عکس نبود؛ دوباره تلاش کن.")
        return MANAGE_GROUP_PHOTO

    file_id = _usable_group_photo_id(message.photo)
    if not file_id:
        await message.reply_text(
            "❌ این عکس قابل استفاده نیست؛ آن را دوباره (به صورت عکس، "
            "نه فایل) بفرست."
        )
        return MANAGE_GROUP_PHOTO

    names = _group_photo_names(manage)
    if not names:
        await message.reply_text("❌ ابتدا یک انیمه را انتخاب کن.")
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    for name in names:
        db.set_group_panel_photo(name, photo_file_id=file_id)
    manage.pop("group_photo_wait", None)
    context.user_data["manage"] = manage
    await message.reply_text(
        "✅ عکس پنل فصل این انیمه ذخیره شد؛ از حالا روی پنل لینک فصلِ "
        "همهٔ فصل‌ها و فیلم‌هایش همین عکس می‌آید."
    )
    await show_group_list(chat_id, context)
    return MANAGE_GROUPS


@admin_only
async def handle_group_photo_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """گیرندهٔ متن در انتظار عکس پنل فصل: لغو/حذف یا آیدی/لینک عکس کانال."""
    from telegram.error import TelegramError

    from .summary import parse_photo_ref  # ۲.۰.۵: الگوی آیدی عکس خلاصه (R33)

    manage = _manage(context)
    message = update.message
    chat_id = message.chat_id
    text = (message.text or "").strip()
    names = _group_photo_names(manage)

    if text == "لغو":
        manage.pop("group_photo_wait", None)
        context.user_data["manage"] = manage
        await message.reply_text("لغو شد.")
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    if text == "حذف":
        for name in names:
            db.delete_group_panel_photo(name)
        manage.pop("group_photo_wait", None)
        context.user_data["manage"] = manage
        await message.reply_text(
            "🗑️ عکس پنل فصل این انیمه حذف شد؛ برگشتیم به بنر یونا."
        )
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    if not names:
        await message.reply_text("❌ ابتدا یک انیمه را انتخاب کن.")
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    default_chat = (
        manage.get("photo_chat")
        or config.SUMMARY_PHOTO_CHAT
        or get_default_channel_chat_id()
    )
    ref = parse_photo_ref(text, default_chat)
    if ref is None:
        await message.reply_text(
            "❌ عکس را به‌صورت عکس بفرست، یا لینک/آیدی پیام عکس در کانال "
            "را بنویس؛ برای حذف «حذف» و برای لغو «لغو» را بفرست."
        )
        return MANAGE_GROUP_PHOTO

    photo_chat, photo_msg = ref
    if photo_chat is None:
        await message.reply_text(Msg.SUMMARY_PHOTO_CHANNEL_MISSING)
        return MANAGE_GROUP_PHOTO

    if isinstance(photo_chat, str):
        try:
            resolved = await context.bot.get_chat(photo_chat)
        except TelegramError as err:
            logger.warning("کانال عکس %s شناسایی نشد: %s", photo_chat, err)
            await message.reply_text(Msg.CHANNEL_CHECK_FAILED)
            return MANAGE_GROUP_PHOTO
        photo_chat = resolved.id

    try:
        await context.bot.copy_message(
            chat_id=chat_id,
            from_chat_id=photo_chat,
            message_id=photo_msg,
        )
    except TelegramError as err:
        logger.warning(
            "کپی آزمایشی عکس پنل فصل %s/%s ناموفق: %s", photo_chat, photo_msg, err
        )
        await message.reply_text(
            "❌ این پیام قابل کپی نیست (عکس نیست یا ربات دسترسی ندارد).‌\n"
            "آیدی یا لینک دیگری بفرست."
        )
        return MANAGE_GROUP_PHOTO

    for name in names:
        db.set_group_panel_photo(
            name,
            photo_file_id=None,
            photo_chat_id=int(photo_chat),
            photo_msg_id=int(photo_msg),
        )
    manage.pop("group_photo_wait", None)
    context.user_data["manage"] = manage
    await message.reply_text(Msg.SUMMARY_PHOTO_SET)
    await show_group_list(chat_id, context)
    return MANAGE_GROUPS
