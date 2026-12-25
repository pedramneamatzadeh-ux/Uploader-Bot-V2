"""نمایش لیست و جزئیات انیمه‌های درحال پخش."""

import logging
import sqlite3
import uuid
from typing import Any, Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    ONGOING_CREATE_NAME,
    ONGOING_CREATE_PART,
    ONGOING_CREATE_SEASON,
    ONGOING_DETAIL,
    ONGOING_EDIT,
    ONGOING_FIELD_MAP,
    ONGOING_LIST,
    ONGOING_UPLOAD_CONFIRM,
    ONGOING_UPLOAD_DB_SELECT,
    ONGOING_UPLOAD_EPISODE,
    ONGOING_UPLOAD_MODE,
    ONGOING_UPLOAD_MULTI_ASK,
    ONGOING_UPLOAD_MULTI_QUALITY,
    ONGOING_UPLOAD_MULTI_RANGE,
    ONGOING_UPLOAD_SELECT,
    ONGOING_UPLOAD_SINGLE_QUALITY,
    ONGOING_UPLOAD_SINGLE_RANGE,
    AIRING_DAYS,
    Msg,
)
from ...database import db
from ...decorators import admin_only
from ...keyboards import (
    ONGOING_CANCEL_MENU,
    ONGOING_PART_MENU,
    build_pagination_row,
    ib,
    main_menu_for,
    quality_keyboard,
)
from ...utils import (
    is_other_season_name, season_part_text, part_word_for,  # R53
    display_other_season,  # R55
    
    build_download_link,
    fmt_tehran,
    get_default_channel_chat_id,
    go_to_ongoing_list,
    normalize_optional_text,
    safe_edit_or_send,
    total_pages,
    validate_channel_input,
    validate_episode_input,
)

logger = logging.getLogger(__name__)

# فاز ۱: چرخهٔ مرتب‌سازی/فیلتر لیست درحال پخش (هم‌الگو با مدیریت فایل‌ها)
OG_SORT_MODES = ["updated", "new", "old", "alpha"]
OG_SORT_LABELS = {
    "updated": "آخرین فعالیت",
    "new": "جدیدترین",
    "old": "قدیمی‌ترین",
    "alpha": "الفبایی",
}
OG_FILTER_MODES = ["all", "active", "inactive"]
OG_FILTER_LABELS = {
    "all": "همه", "active": "فقط فعال", "inactive": "فقط غیرفعال",
}


async def show_ongoing_anime_list(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    page: int = 0,
) -> None:
    manage = context.user_data.get("ongoing_manage", {})
    # فاز ۱: جست‌وجو/مرتب‌سازی/فیلتر وضعیت (هم‌الگو با مدیریت فایل‌ها)
    term = manage.get("search_term")
    sort = manage.get("sort", "updated")
    status_filter = manage.get("status_filter", "all")
    items = db.get_ongoing_animes(
        page=page, term=term, sort=sort, status_filter=status_filter,
    )
    total = db.count_ongoing_animes(term=term, status_filter=status_filter)
    pages = total_pages(total, config.PAGE_SIZE)

    title = (
        f"🔍 نتایج جستجو برای «{term}»:\n"
        if term
        else "📋 لیست انیمه‌های درحال پخش:\n"
    )
    sort_filter_row = [
        ib(
            f"🔃 مرتب: {OG_SORT_LABELS.get(sort, 'آخرین فعالیت')}",
            "primary",
            callback_data="og_sort",
        ),
        ib(
            f"🎚 وضعیت: {OG_FILTER_LABELS.get(status_filter, 'همه')}",
            "primary",
            callback_data="og_filter",
        ),
    ]
    search_row = [ib("🔍 جستجو", "primary", callback_data="og_search")]
    if term:
        search_row.append(
            ib("✖️ حذف جستجو", "danger", callback_data="og_search_clear")
        )

    if not items:
        text = title + (
            "با فیلتر فعلی چیزی پیدا نشد. 😕"
            if (term or status_filter != "all")
            else "\nهنوز انیمه‌ای ثبت نشده است."
        )
        keyboard = [
            [ib("➕ افزودن انیمه", "success", callback_data="og_add")],
            sort_filter_row,
            search_row,
            [ib("🏠 منوی اصلی", "danger", callback_data="og_back_menu")],
        ]
    else:
        lines = [title]
        keyboard = []

        for idx, item in enumerate(items, start=1):
            icon = "🟢" if item["status"] == "active" else "🔴"
            season = item.get("season_num") or "نامشخص"
            part = item.get("part_num") or "ندارد"
            if is_other_season_name(item.get("season_num")):
                # R53: فرعی‌ها «OVA | 1» — بدون کلمهٔ «پارت»
                lines.append(
                    f"{idx}. {icon} {item['anime_name']} | "
                    + season_part_text(
                        item.get("season_num"), item.get("part_num"))
                )
            else:
                lines.append(
                    f"{idx}. {icon} {item['anime_name']} | فصل {season} | پارت {part}"
                )
            # ۲.۰.۱: آخرین قسمت آپلودشدهٔ همین عنوان هم همان‌جا دیده شود
            last_ep = db.get_last_uploaded_episode(
                item["anime_name"], item.get("season_num"), item.get("part_num")
            )
            if last_ep:
                lines.append(f"   📺 آخرین قسمت آپلودشده: {last_ep}")
            short = item["anime_name"]
            if len(short) > 20:
                short = short[:17] + "..."
            keyboard.append(
                [
                    ib(f"{idx}. {short}", "primary", callback_data=f"og_view:{item['id']}")
                ]
            )

        lines.append(f"\n📄 صفحه {page + 1} از {pages} ({total} انیمه)")
        text = "\n".join(lines)

        nav = build_pagination_row(
            page,
            pages,
            f"og_page:{page - 1}",
            "og_refresh",
            f"og_page:{page + 1}",
        )
        if nav:
            keyboard.append(nav)

        keyboard.append(
            [
                ib("➕ افزودن انیمه", "success", callback_data="og_add"),
                ib("📤 آپلود قسمت", "success", callback_data="og_to_upload"),
            ]
        )
        keyboard.append(sort_filter_row)
        keyboard.append(search_row)
        keyboard.append(
            [ib("🏠 منوی اصلی", "danger", callback_data="og_back_menu")]
        )

    msg_id = manage.get("list_message_id")
    new_id = await safe_edit_or_send(
        context, chat_id, text, InlineKeyboardMarkup(keyboard), msg_id
    )
    manage["list_message_id"] = new_id
    manage["page"] = page
    context.user_data["ongoing_manage"] = manage


async def show_ongoing_day_picker(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    anime_id: int,
) -> None:
    """فاز ۳: انتخاب روز پخش هفتگی عنوان درحال پخش (۷ روز + نامشخص)."""
    item = db.get_ongoing_anime(anime_id)
    if not item:
        await context.bot.send_message(chat_id, "❌ انیمه پیدا نشد.")
        return

    current_day = (item.get("airing_day") or "").strip()
    current_idx = (
        AIRING_DAYS.index(current_day) if current_day in AIRING_DAYS else 7
    )
    # ۲.۰: چیدمان و رنگ‌ها دقیقاً مثل پنل کاربری یونا (season_days_keyboard):
    # ردیف۱ آبی، ردیف۲ سبز، ردیف۳ آبی، جمعهٔ تکی سبز، نامشخص آبی.
    # (اولین دکمه در تلگرام سمت چپ است؛ جفت‌ها برعکس‌اند تا شنبه راست بیاید.)
    labels = list(AIRING_DAYS) + ["🕐 انیمه‌های با زمان پخش نامشخص"]
    day_rows = [
        [(1, "primary"), (0, "primary")],    # شنبه راست، یکشنبه چپ
        [(3, "success"), (2, "success")],    # دوشنبه راست، سه‌شنبه چپ
        [(5, "primary"), (4, "primary")],    # چهارشنبه راست، پنجشنبه چپ
        [(6, "success")],                     # جمعه (تکی)
        [(7, "primary")],                     # نامشخص
    ]
    keyboard = []
    for pairs in day_rows:
        row = []
        for idx, style in pairs:
            mark = " ✅" if idx == current_idx else ""
            row.append(
                ib(
                    f"{labels[idx]}{mark}",
                    style,
                    callback_data=f"og_dayset:{anime_id}:{idx}",
                )
            )
        keyboard.append(row)
    keyboard.append(
        [
            ib(
                "◀️ بازگشت به جزئیات",
                "danger",
                callback_data=f"og_view:{anime_id}",
            )
        ]
    )

    text = (
        f"📅 روز پخش «{item['anime_name']}» را انتخاب کن:\n\n"
        f"فعلی: {current_day or 'مشخص نیست'}\n"
        "این روز در بخش «📺 انیمه‌های این فصل» پنل یونا به کاربر نشان داده می‌شود."
    )

    manage = context.user_data.get("ongoing_manage", {})
    msg_id = manage.get("detail_message_id")
    new_id = await safe_edit_or_send(
        context, chat_id, text, InlineKeyboardMarkup(keyboard), msg_id
    )
    manage["detail_message_id"] = new_id
    manage["current_id"] = anime_id
    context.user_data["ongoing_manage"] = manage


async def show_ongoing_anime_detail(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    anime_id: int,
) -> None:
    item = db.get_ongoing_anime(anime_id)
    if not item:
        await context.bot.send_message(chat_id, "❌ انیمه پیدا نشد.")
        return

    status_text = "فعال ✅" if item["status"] == "active" else "غیرفعال 🔴"
    part_display = item.get("part_num") or "ندارد"
    # R53: فرعی‌ها (OVA/ONA/Special/Spin-off) شماره دارند نه پارت
    if is_other_season_name(item.get("season_num")):
        # R55: نمایش استاندارد («اسپین آف» قدیمی ⇒ «Spin-off»)
        season_line = (
            f"🎞️ فرعی: {display_other_season(item.get('season_num'))}\n"
        )
        part_line_txt = f"🔢 شماره: {part_display}\n"
    else:
        season_line = f"🎞️ فصل: {item.get('season_num') or 'نامشخص'}\n"
        part_line_txt = f"📦 پارت: {part_display}\n"

    # R7: آیا لینک‌های (نام+فصل+پارت) همگی اتمام پخش شده‌اند؟
    triple_name = item["anime_name"]
    triple_season = item.get("season_num")
    triple_part = item.get("part_num")
    total_links = db.count_uploads_triple(
        triple_name, triple_season, triple_part
    )
    finished_links = db.count_finished_uploads(
        triple_name, triple_season, triple_part
    )
    is_finished = total_links > 0 and finished_links == total_links

    text = (
        "📋 جزئیات انیمه درحال پخش:\n\n"
        f"🎬 نام: {item['anime_name']}\n"
        f"{season_line}"
        f"{part_line_txt}"
        f"📊 وضعیت: {status_text}\n"
        f"⏳ پخش لینک‌ها: {'اتمام پخش 🏁' if is_finished else 'درحال پخش'}\n"
        f"📅 روز پخش: {item.get('airing_day') or 'مشخص نیست'}\n"
        f"📺 آخرین قسمت آپلودشده: {db.get_last_uploaded_episode(triple_name, triple_season, triple_part) or '—'}\n"
        f"👤 ثبت‌کننده: {item['admin_id']}\n"
        f"📅 ایجاد: {fmt_tehran(item['created_at'])}\n"
        f"♻️ بروزرسانی: {fmt_tehran(item['updated_at'])}"
    )

    toggle_label = "🚫 غیرفعال کن" if item["status"] == "active" else "✅ فعال کن"

    if is_finished:
        finish_row = [
            ib("↩️ بازگشت به درحال پخش", "danger", callback_data=f"og_unfinish:{anime_id}")
        ]
    else:
        finish_row = [
            ib("🏁 اتمام پخش این انیمه", "primary", callback_data=f"og_finish:{anime_id}")
        ]

    keyboard = [
        [
            ib("✏️ ویرایش نام", "primary", callback_data=f"og_edit:name:{anime_id}"),
            ib("🔢 ویرایش فصل", "primary", callback_data=f"og_edit:season:{anime_id}"),
        ],
        [
            ib("📦 ویرایش پارت", "primary", callback_data=f"og_edit:part:{anime_id}"),
            ib("📤 آپلود قسمت", "primary", callback_data=f"og_upload_for:{anime_id}"),
        ],
        [
            ib(toggle_label, "primary", callback_data=f"og_toggle:{anime_id}"),
            ib("🗑️ حذف", "danger", callback_data=f"og_delete:{anime_id}"),
        ],
        finish_row,
        [
            # فاز ۱: لینک فصل (کپی لینک/کد اشتراک)
            ib(
                "🔗 لینک این فصل",
                "primary",
                callback_data=f"og_group_link:{anime_id}",
            )
        ],
        [
            # فاز ۳: روز پخش هفتگی (بخش «انیمه‌های این فصل» در پنل یونا)
            ib(
                f"📅 روز پخش: {item.get('airing_day') or '—'}",
                "success",
                callback_data=f"og_day:{anime_id}",
            )
        ],
        [
            ib("📋 بازگشت به لیست", "danger", callback_data="og_back_list"),
            ib("🏠 منوی اصلی", "danger", callback_data="og_back_menu"),
        ],
    ]

    manage = context.user_data.get("ongoing_manage", {})
    msg_id = manage.get("detail_message_id")
    new_id = await safe_edit_or_send(
        context, chat_id, text, InlineKeyboardMarkup(keyboard), msg_id
    )
    manage["detail_message_id"] = new_id
    manage["current_id"] = anime_id
    context.user_data["ongoing_manage"] = manage
