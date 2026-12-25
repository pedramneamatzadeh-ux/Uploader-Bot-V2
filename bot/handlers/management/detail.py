"""سطح ۵: جزئیات لینک و ویرایش."""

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
    is_other_season_name, season_part_text, part_word_for,  # R53
    display_other_season,  # R55
    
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

from .common import _manage

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# سطح ۵: جزئیات لینک (برچسب‌های R7: وضعیت پخش / دسترسی لینک)
# ---------------------------------------------------------------------------
async def show_link_detail(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    session_id: str,
) -> None:
    link = db.get_upload_by_id(session_id)
    if not link:
        await context.bot.send_message(chat_id, Msg.LINK_NOT_FOUND)
        return

    download_link = await build_download_link(context, session_id)
    access_text = (
        "فعال ✅" if link["status"] == "active" else "غیرفعال 🔴"
    )

    # R7: نمایش «اتمام پخش» اگر دکمه اتمام خورده باشد؛ وگرنه مقدار پایه
    if link.get("is_finished"):
        airing_text = "اتمام پخش"
    elif link.get("airing_status"):
        airing_text = link["airing_status"]
    else:
        airing_text = "نامشخص"

    is_cinema = link.get("anime_type") == "سینمایی"
    anime_type_label = link.get("anime_type") or "نامشخص"
    db_name = get_database_name(link.get("channel_chat_id"))

    lines = [
        "📋 جزئیات لینک:",
        "",
        f"⏳ وضعیت پخش: {airing_text}",
        f"🔗 دسترسی لینک: {access_text}",
    ]

    if link.get("is_ongoing"):
        lines.append("📺 عضو بخش انیمه‌های درحال پخش")

    lines.append(
        f"🎭 نوع انیمه: {'سینمایی' if is_cinema else anime_type_label}"
    )
    lines.append(f"🗄️ دیتابیس: {db_name}")
    physical_name = link["anime_name"]
    # B1: نام ظاهری مؤثر — alias خود لینک اولویت دارد، وگرنه ارثی فصل
    inherited_display = db.get_display_for(
        physical_name,
        link.get("season_num"),
        link.get("part_num"),
    )
    own_display = db.get_link_display(session_id)
    lines.append(f"📛 نام واقعی: {physical_name}")
    if own_display:
        lines.append(f"🎭 نام ظاهری: {own_display} (همین لینک)")
    else:
        lines.append(f"🎭 نام ظاهری: {inherited_display} (از فصل)")

    if is_cinema:
        lines.append(
            f"🎞️ سینمایی شماره: {link.get('season_num') or 'ندارد'}"
        )
    elif is_other_season_name(link.get("season_num")):
        # R53: فرعی‌ها (OVA/ONA/Special/Spin-off) شماره دارند نه پارت
        # R55: نمایش استاندارد («اسپین آف» قدیمی ⇒ «Spin-off»)
        lines.append(
            f"🎞️ فرعی: {display_other_season(link.get('season_num'))}"
        )
        lines.append(f"🔢 شماره: {link.get('part_num') or 'ندارد'}")
        lines.append(f"📺 قسمت‌ها: {link['episode_range']}")
    else:
        lines.append(f"🎞️ فصل: {link.get('season_num') or 'نامشخص'}")
        lines.append(f"📦 پارت: {link.get('part_num') or 'ندارد'}")
        lines.append(f"📺 قسمت‌ها: {link['episode_range']}")

    lines.extend(
        [
            f"📹 کیفیت: {format_quality(link['quality'])}",  # R52
            (
                "🖨 بلوری: بله ✅"
                if link.get("is_bluray")
                else "🖨 بلوری: خیر ❌"
            ),
            f"🔢 محدوده پیام: {link['channel_msg_range']}",
            f"👤 ایجاد کننده: {link['admin_id']}",
            f"📅 تاریخ ایجاد: {fmt_tehran(link['created_at'])}",
            "",
            "🔗 لینک:",
            f"<code>{download_link}</code>",
        ]
    )

    text = "\n".join(lines)

    # R23: لینک فعال ⇒ دکمهٔ «غیرفعال کن» قرمز؛ لینک غیرفعال ⇒
    # «فعال کن» سبز (رنگ صریح، چون استنتاج خودکار سبز می‌داد).
    is_active = link["status"] == "active"
    toggle_label = "🚫 غیرفعال کن" if is_active else "✅ فعال کن"
    toggle_style = "danger" if is_active else "success"

    # فاز ۱: دکمهٔ تکی‌کردن بازه — فقط وقتی هر دو فهرست چندتایی‌اند.
    # اصلاحیه: دکمهٔ دوم «فقط پنل فصل تکی» (panel_split)؛ مدیریت دست‌نخورده.
    _eps = parse_id_list(link.get("episode_range") or "", allow_zero=True) or []
    _msgs = parse_id_list(link.get("channel_msg_range") or "") or []
    _can_split = len(_eps) > 1 and len(_msgs) > 1
    split_row = (
        [[
            ib(
                "✂️ تکی‌کردن بازه",
                callback_data=f"mg_split:{session_id}",
                style="primary",
            )
        ]]
        if _can_split
        else []
    )
    try:
        _panel_split_on = db.group_panel_split_for(
            physical_name,
            link.get("season_num"),
            link.get("part_num"),
            link.get("anime_type") or "",
        )
    except Exception:  # noqa: BLE001 — پرچم نباید جزئیات را بشکند
        _panel_split_on = False
    if _panel_split_on:
        psplit_row = [[
            ib(
                "🗂️ پنل فصل تکی است ✅ — خاموش کن",
                callback_data=f"mg_psplit_off:{session_id}",
                style="primary",
            )
        ]]
    elif _can_split:
        psplit_row = [[
            ib(
                "🗂️ پنل فصل: فقط نمایش تکی",
                callback_data=f"mg_psplit:{session_id}",
                style="primary",
            )
        ]]
    else:
        psplit_row = []

    # فاز ۵: تاگل «خانوادگی» گروه (بخش خانوادگی پنل یونا) — همیشه در جزئیات
    try:
        _family_on = db.group_is_family_for(
            physical_name,
            link.get("season_num"),
            link.get("part_num"),
            link.get("anime_type") or "",
        )
    except Exception:  # noqa: BLE001 — پرچم نباید جزئیات را بشکند
        _family_on = False
    family_row = [[
        ib(
            "👨‍👩‍👧 خانوادگی است ✅ — بردار"
            if _family_on
            else "👨‍👩‍👧 خانوادگی نیست — علامت بزن",
            callback_data=f"mg_family:{session_id}",
            style="primary",
        )
    ]]

    if is_cinema:
        keyboard = [
            [
                ib(
                    "✏️ ویرایش نام", callback_data=f"edit:name:{session_id}"),
                ib(
                    "🎬 ویرایش شماره سینمایی",
                    callback_data=f"edit:season:{session_id}",
                ),
            ],
            [
                ib(
                    "🎭 ویرایش نام ظاهری (همین لینک)",
                    # R23: این دکمه آبی
                    style="primary",
                    callback_data=f"edit:alias:{session_id}",
                )
            ],
            [
                ib(
                    "📹 ویرایش کیفیت", callback_data=f"edit:quality:{session_id}"),
                ib(
                    "🔢 ویرایش محدوده", callback_data=f"edit:channel:{session_id}"),
            ],
            [
                ib(
                    toggle_label,
                    style=toggle_style,
                    callback_data=f"toggle:{session_id}",
                ),
                ib(
                    "🗑️ حذف", callback_data=f"delete:{session_id}"),
            ],
            [
                ib(
                    "📛 اسم‌های این لینک",
                    callback_data=f"mg_extra:link:{session_id}",
                    style="primary",
                ),
            ],
            [
                ib("📋 بازگشت به لیست",
                                     callback_data="back_to_list"),
                ib(
                    "🏠 منوی اصلی", callback_data="back_to_main"),
            ],
        ]
    else:
        keyboard = [
            [
                ib(
                    "✏️ ویرایش نام", callback_data=f"edit:name:{session_id}"),
                ib(
                    "🔢 ویرایش فصل", callback_data=f"edit:season:{session_id}"),
            ],
            [
                ib(
                    "🎭 ویرایش نام ظاهری (همین لینک)",
                    # R23: این دکمه آبی
                    style="primary",
                    callback_data=f"edit:alias:{session_id}",
                )
            ],
            [
                ib(
                    "📦 ویرایش پارت", callback_data=f"edit:part:{session_id}"),
                ib(
                    "📺 ویرایش قسمت‌ها", callback_data=f"edit:episode:{session_id}"),
            ],
            [
                ib(
                    "📹 ویرایش کیفیت", callback_data=f"edit:quality:{session_id}"),
                ib(
                    "🔢 ویرایش محدوده", callback_data=f"edit:channel:{session_id}"),
            ],
            [
                ib(
                    toggle_label,
                    style=toggle_style,
                    callback_data=f"toggle:{session_id}",
                ),
                ib(
                    "🗑️ حذف", callback_data=f"delete:{session_id}"),
            ],
            [
                ib(
                    "📛 اسم‌های این لینک",
                    callback_data=f"mg_extra:link:{session_id}",
                    style="primary",
                ),
            ],
            [
                ib("📋 بازگشت به لیست",
                                     callback_data="back_to_list"),
                ib(
                    "🏠 منوی اصلی", callback_data="back_to_main"),
            ],
        ]

    _extra_rows = [row for row in (split_row, psplit_row, family_row) if row]
    if _extra_rows:
        # درج بعد از ردیف «ویرایش کیفیت/محدوده» (جای ثابت در هر دو چیدمان)
        for _i, _row in enumerate(keyboard):
            if any(
                str(getattr(b, "callback_data", "") or "").startswith(
                    "edit:channel:"
                )
                for b in _row
            ):
                for _off, _row2 in enumerate(_extra_rows):
                    keyboard.insert(_i + 1 + _off, _row2[0])
                break

    manage = _manage(context)
    # B16: جزئیات هم روی همان پیام پنل (list_message_id) ویرایش
    # می‌شود ⇒ تک‌پیامی و «بازگشت» همیشه دیده می‌شود.
    msg_id = manage.get("list_message_id")
    new_id = await safe_edit_or_send(
        context,
        chat_id,
        text,
        InlineKeyboardMarkup(keyboard),
        msg_id,
        parse_mode="HTML",
    )
    manage["list_message_id"] = new_id
    manage["current_session"] = session_id
    context.user_data["manage"] = manage
