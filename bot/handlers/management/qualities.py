"""سطح ۴: کیفیت‌ها."""

import logging
import sqlite3
import uuid
from collections import Counter

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    ALL_QUALITIES,
    MANAGE_DETAIL,
    MANAGE_EDIT,
    MANAGE_EPISODES,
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
    format_quality,  # R52
    build_download_link,
    fmt_tehran,
    get_database_name,
    go_to_main_menu,
    normalize_optional_text,
    parse_id_list,
    parse_range,
    safe_edit_or_send,
    total_pages,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)

from .common import QUALITY_ORDER, _append_name_buttons, _group_label, _manage
from .episodes import _share_link_rows

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# سطح ۴: کیفیت‌های همان قسمت (سینمایی: همه کیفیت‌های آن شماره)
# ---------------------------------------------------------------------------
async def show_quality_list(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    manage = _manage(context)
    name = manage.get("display_name") or manage.get("name") or ""
    season = manage.get("season") or ""
    part = manage.get("part") or ""
    episode = manage.get("episode")
    is_cinema = bool(manage.get("is_cinema"))

    rows = list(manage.get("l4") or [])
    rows.sort(
        key=lambda row: QUALITY_ORDER.get(row.get("quality"), 99)
    )
    manage["l4"] = rows
    manage["level"] = 4

    head_parts = [name]
    group_title = _group_label(season, part, is_cinema)
    head_parts.append(group_title)
    if episode:
        head_parts.append(f"قسمت {episode}")

    title = "📹 " + " | ".join(head_parts) + " — کیفیت‌ها:\n\n"

    keyboard = []

    if not rows:
        text = title + "لینکی یافت نشد. 😕"
    else:
        quality_counts = Counter(
            row.get("quality") for row in rows
        )
        episode_set = {
            row.get("episode_range") or "" for row in rows
        }

        lines = []
        for idx, row in enumerate(rows):
            icon = "🟢" if row.get("status") == "active" else "🔴"
            label = format_quality(row.get("quality") or "نامشخص")  # R52

            if quality_counts[row.get("quality")] > 1:
                label += f" | {row.get('channel_msg_range')}"

            if not episode and len(episode_set) > 1:
                row_episode = row.get("episode_range") or ""
                if row_episode:
                    label += f" | قسمت {row_episode}"

            lines.append(f"{idx + 1}. {icon} {label}")
            keyboard.append(
                [
                    ib(
                        f"{icon} {label}",
                        callback_data=f"m4:{idx}",
                        style="primary",
                    )
                ]
            )

        text = title + "\n".join(lines)

    # R23: ترتیب دکمه‌های صفحهٔ کیفیت‌های سینمایی (درخواست کاربر):
    # اسم ظاهری/واقعی ← افزودن کیفیت جدید ← خلاصه داستان ← بلوری ← اسم‌ها
    # R30: لینک فقط در صفحهٔ «کیفیت‌های یک سینمایی» (که خودش یک گروه
    # کامل است). در صفحهٔ کیفیت‌های یک **قسمت** از یک فصل، دکمهٔ لینک
    # معنا ندارد و نمایش داده نمی‌شود.
    if is_cinema and not episode:
        share_rows, _share_active = await _share_link_rows(context, manage)
        keyboard.extend(share_rows)

    if is_cinema:
        _append_name_buttons(keyboard, manage)

    if rows:
        # P17 — «افزودن کیفیت جدید» از صفحه‌ی جزئیات به اینجا منتقل شد:
        # مرجع = اولین لینک همین لیست (نام/فصل/پارت/قسمت از آن کپی
        # می‌شود و فقط کیفیت و محدوده پرسیده می‌شود).
        keyboard.append(
            [
                ib(
                    "➕ افزودن کیفیت جدید",
                    callback_data=f"add_quality:{rows[0]['session_id']}",
                    style="success",
                )
            ]
        )

    if is_cinema:
        # R10: خلاصه داستان (سینمایی: صفحه کیفیت‌ها، چون صفحه قسمت ندارد)
        keyboard.append(
            [
                ib(
                    "📝 خلاصه داستان فصل",
                    callback_data="mg_sum",
                )
            ]
        )
        # تنظیمات گروهی (خانوادگی/بلوری) در صفحهٔ «تنظیمات بیشتر»؛
        # سینمایی صفحهٔ قسمت ندارد و میزبان این صفحه همین‌جاست.
        # برای سینمایی دامنهٔ بلوری کل فیلم بود (episode=None).
        keyboard.append(
            [
                ib(
                    "⚙️ تنظیمات بیشتر",
                    callback_data="mg_more",
                    style="primary",
                )
            ]
        )
    else:
        # B22: تاگل بلوری — دامنه فقط اپیزود انتخاب‌شده
        _bluray_on = db.get_group_bluray(
            manage.get("name") or "",
            manage.get("season") or "",
            manage.get("part") or "",
            episode_range=manage.get("episode"),
        )
        keyboard.append(
            [
                ib(
                    (
                        "🖨 بلوری: ✅ هست"
                        if _bluray_on
                        else "🖨 بلوری: ❌ نیست"
                    ),
                    callback_data="mg_bluray_ep",
                    style="primary",
                )
            ]
        )

    if is_cinema:
        # R16: اسم‌های جستجوی اضافی — فقط همین سینمایی (سینمایی
        # صفحهٔ قسمت ندارد؛ صفحهٔ کیفیت‌ها میزبان دامنهٔ گروه است)
        keyboard.append(
            [
                ib(
                    "📛 اسم‌های این سینمایی",
                    callback_data="mg_extra:group",
                    style="primary",
                )
            ]
        )

    # فاز ۱ اصلاحیه: تکی‌کردن بازهٔ همهٔ کیفیت‌های همین صفحه (مثلاً
    # بازهٔ ۱-۱۲ با ۴۸۰ و ۷۲۰ و ۱۰۸۰ با هم تکی می‌شوند) + حالت «فقط پنل فصل».
    if rows:
        _any_split = any(
            len(
                parse_id_list(
                    r.get("episode_range") or "", allow_zero=True
                )
                or []
            ) > 1
            and len(
                parse_id_list(r.get("channel_msg_range") or "") or []
            ) > 1
            for r in rows
        )
        _ref = db.get_upload_by_id(rows[0]["session_id"]) or {}
        try:
            _ps_on = db.group_panel_split_for(
                _ref.get("anime_name") or manage.get("name") or "",
                _ref.get("season_num"),
                _ref.get("part_num"),
                _ref.get("anime_type") or "",
            )
        except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
            _ps_on = False
        if _any_split:
            keyboard.append(
                [
                    ib(
                        "✂️ تکی‌کردن بازهٔ همهٔ کیفیت‌ها",
                        callback_data="mg_split_group",
                        style="primary",
                    )
                ]
            )
        if _ps_on:
            keyboard.append(
                [
                    ib(
                        "🗂️ پنل فصل تکی است ✅ — خاموش کن",
                        callback_data=f"mg_psplit_off:{rows[0]['session_id']}",
                        style="primary",
                    )
                ]
            )
        elif _any_split:
            keyboard.append(
                [
                    ib(
                        "🗂️ پنل فصل: فقط نمایش تکی",
                        callback_data=f"mg_psplit:{rows[0]['session_id']}",
                        style="primary",
                    )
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
