"""دیسپچر callbackهای مدیریت."""

import logging
import sqlite3
import uuid
from collections import Counter

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    ALL_QUALITIES,
    MSG_IDS_HINT,
    EPISODE_IDS_HINT,
    EPISODE_RANGE,
    MANAGE_DETAIL,
    MANAGE_EDIT,
    MANAGE_EPISODES,
    MANAGE_EXTRA_TEXT,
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
    UPLOAD_CANCEL_INLINE,
    ib,
    build_add_quality_keyboard,
    build_pagination_row,
    build_quality_edit_keyboard,
    main_menu_for,
)
from ...utils import (
    format_quality,  # R52
    build_download_link,
    build_group_link,
    fmt_tehran,
    get_database_name,
    go_to_main_menu,
    normalize_optional_text,
    parse_range,
    safe_edit_or_send,
    total_pages,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)

from .common import (
    SORT_MODES,
    _episode_sort_key,
    _group_label,
    _level_state,
    _manage,
    _recalc_manage_group,
)
from .detail import show_link_detail
from .episodes import show_episode_list
from .extras import (
    _extra_kwargs,
    extras_ret_state,
    render_extras_host,
    show_extras_panel,
    start_extras_add,
)
from .groups import (_group_photo_names, send_group_photo_preview,
                       show_group_list, show_group_photo_screen)
from .list_l1 import show_link_list
from .more import more_group, more_state, show_more_settings
from .qualities import show_quality_list
from .refresh import _refresh_current
from .summary import handle_summary_callback

logger = logging.getLogger(__name__)


@admin_only
async def handle_management_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    try:
        return await _dispatch_management(context, query)
    finally:
        # رفع باگ ۵د-۲: answerCallbackQuery فقط یک بار پاسخ می‌گیرد؛
        # پاسخ اصلی اینجا (بعد از alert/toast شاخه‌ها) زده می‌شود تا
        # پیام‌های شاخه‌ها اول باشند و بی‌صدا حذف نشوند.
        try:
            await query.answer()
        except Exception:
            logger.debug(
                "answerCallbackQuery ناموفق بود", exc_info=True
            )


# R23: دکمهٔ اینلاین «بازگشت» به‌جای تایپ /cancel در همهٔ پرامپت‌های
# ورودی مدیریت. target = «link:<session_id>» یا «level».
def _back_keyboard(target: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[ib("◀️ بازگشت", callback_data=f"input_back:{target}")]]
    )


def _alias_reset_keyboard(
    reset_callback: str,
    back_callback: str,
) -> InlineKeyboardMarkup:
    """R12-2: ریست به نام واقعی + بازگشت (زیر پرامپت‌های نام ظاهری)."""
    return InlineKeyboardMarkup(
        [
            [
                ib("↩️ ریست به نام واقعی", callback_data=reset_callback)
            ],
            [ib("◀️ بازگشت", callback_data=back_callback)],
        ]
    )


async def _dispatch_management(
    context: ContextTypes.DEFAULT_TYPE,
    query,
) -> int:
    chat_id = query.message.chat_id
    data = query.data
    manage = _manage(context)

    # رفع باگ ۵د-۲: فشردن هر دکمه، انتظار تایپ قبلی را لغو می‌کند
    # (وگرنه state انتظار می‌ماند و پیام‌های بعدی بی‌پاسخ می‌مانند)
    for key in (
        "rename_waiting",
        "search_mode",
        "edit_session",
        "edit_field",
        "waiting_for_input",
        "aq_waiting",
        "aq_quality",
        "merge_waiting",
        "group_season_waiting",
        "group_part_waiting",
        "group_episode_waiting",
    ):
        context.user_data.pop(key, None)

    if data.startswith("input_back:"):
        # R23: «◀️ بازگشت» زیر پرامپت‌های ورودی متنی مدیریت
        target = data[len("input_back:"):]
        context.user_data.pop("rename_triple", None)
        context.user_data.pop("add_quality_ref", None)
        if target.startswith("link:"):
            await show_link_detail(
                chat_id, context, target.split(":", 1)[1]
            )
            return MANAGE_DETAIL
        return await _refresh_current(chat_id, context, manage)

    if data == "back_to_main":
        await query.edit_message_text("✅ به منوی اصلی بازگشتید.")
        await go_to_main_menu(context, chat_id)
        context.user_data.pop("manage", None)
        return ConversationHandler.END

    if data == "refresh_list":
        await show_link_list(chat_id, context, manage.get("page", 0))
        return MANAGE_LIST

    if data == "back_to_list":
        if (
            manage.get("level") == 4
            and manage.get("l4") is not None
        ):
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES
        await show_link_list(chat_id, context, manage.get("page", 0))
        return MANAGE_LIST

    if data.startswith("page:"):
        page = max(0, int(data.split(":")[1]))
        manage["page"] = page
        context.user_data["manage"] = manage
        await show_link_list(chat_id, context, page)
        return MANAGE_LIST

    if data == "mg_sort":
        current = manage.get("sort", "new")  # B3
        next_idx = (
            SORT_MODES.index(current) + 1
            if current in SORT_MODES
            else 0
        )
        manage["sort"] = SORT_MODES[next_idx % len(SORT_MODES)]
        context.user_data["manage"] = manage
        await show_link_list(chat_id, context, manage.get("page", 0))
        return MANAGE_LIST

    if data == "search_clear":
        manage["mode"] = "list"
        manage["search_term"] = None
        manage["page"] = 0
        context.user_data["manage"] = manage
        await show_link_list(chat_id, context, 0)
        return MANAGE_LIST

    # --- سطح ۱: انتخاب اسم ---
    if data.startswith("m1:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        items = manage.get("l1") or []
        if idx < 0 or idx >= len(items):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return MANAGE_LIST

        item = items[idx]
        names = list(item.get("names") or [])
        display = item.get("display_name") or (
            names[0] if names else ""
        )
        if not names and display:
            names = [display]
        manage["display_name"] = display
        manage["names"] = names
        manage["name"] = names[0] if names else ""
        manage["is_cinema"] = bool(item.get("cinema"))
        # R12-2: ردیف‌های سطح ۲ = اعضای (نام، نوع، فصل، پارت) خود گروه
        manage["l2"] = item.get("members") or db.get_combined_groups(names)
        for key in ("season", "part", "episode", "l3", "l4", "extra"):
            manage.pop(key, None)
        context.user_data["manage"] = manage
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    # --- سطح ۲: انتخاب فصل/پارت (سینمایی ⇒ پرش به کیفیت‌ها) ---
    if data.startswith("m2:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        groups = manage.get("l2") or []
        if idx < 0 or idx >= len(groups):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return MANAGE_GROUPS

        group = groups[idx]
        manage["season"] = group.get("season_num") or ""
        manage["part"] = group.get("part_num") or ""
        # نام واقعیِ همین گروه (در ردیف ادغام‌شده هر گروه نام خودش را دارد)
        manage["name"] = group.get("anime_name") or manage.get("name") or ""
        # نوع از خود گروه گرفته می‌شود، نه از نام انیمه (رفع باگ مخلوط)
        manage["group_type"] = group.get("anime_type") or ""
        manage["is_cinema"] = bool(group.get("is_cinema"))
        manage.pop("episode", None)
        manage.pop("l4", None)
        manage.pop("extra", None)

        if group.get("session_id"):
            # B1: عضو لینک‌محور (یک لینک با alias جدا) ⇒ مستقیم جزئیات
            context.user_data["manage"] = manage
            await show_link_detail(chat_id, context, group["session_id"])
            return MANAGE_DETAIL

        if manage["is_cinema"]:
            # R5: در سینمایی سطح «قسمت» ادغام شده ⇒ مستقیم کیفیت‌ها
            manage["l4"] = db.get_group_links(
                manage["name"],
                manage["season"],
                manage["part"],
                episode_range=None,
                anime_type=manage["group_type"],
            )
            context.user_data["manage"] = manage
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES

        entries = db.get_episode_entries(
            manage["name"],
            manage["season"],
            manage["part"],
            anime_type=manage["group_type"],
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["ep_page"] = 0  # B10: فصل تازه ⇒ صفحهٔ اول
        context.user_data["manage"] = manage
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    # --- سطح ۳: انتخاب قسمت ---
    if data.startswith("m3:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        entries = manage.get("l3") or []
        if idx < 0 or idx >= len(entries):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return MANAGE_EPISODES

        episode = entries[idx].get("episode_range") or ""
        manage["episode"] = episode
        manage["l4"] = db.get_group_links(
            manage["name"],
            manage["season"],
            manage["part"],
            episode_range=episode,
            anime_type=manage.get("group_type"),
        )
        context.user_data["manage"] = manage
        await show_quality_list(chat_id, context)
        return MANAGE_QUALITIES

    # --- سطح ۴: انتخاب کیفیت ⇒ جزئیات ---
    if data.startswith("m4:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        rows = manage.get("l4") or []
        if idx < 0 or idx >= len(rows):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return MANAGE_QUALITIES

        session_id = rows[idx]["session_id"]
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    # --- B10: صفحه‌بندی لیست قسمت‌ها ---
    if data.startswith("mg_ep_page:"):
        try:
            manage["ep_page"] = max(0, int(data.split(":", 1)[1]))
        except ValueError:
            manage["ep_page"] = 0
        context.user_data["manage"] = manage
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    # --- R26: لینک پایدار فصل/پارت ---
    if data == "mg_group_link":
        share_code = manage.get("share_code")
        if not share_code:
            await query.answer("❌ لینک این فصل ساخته نشد.", show_alert=True)
            return MANAGE_GROUPS
        url = await build_group_link(context, share_code)
        active = (manage.get("share_status") or "active") == "active"
        # R27: متن «کپی شد» حذف شد — خودِ لینک نمایش داده می‌شود و
        # دکمهٔ فعال/غیرفعال هم داخل همین پیام است.
        await query.answer()
        await query.edit_message_text(
            f"{Msg.GROUP_LINK_TITLE}\n<code>{url}</code>\n\n"
            "این لینک برای همهٔ کیفیت‌ها و قسمت‌های این "
            "فصل/پارت است.\n"
            "برای کپی، روی لینک ضربه بزن.",
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            Msg.GROUP_LINK_TOGGLE_OFF
                            if active
                            else Msg.GROUP_LINK_TOGGLE_ON,
                            callback_data="mg_group_link_toggle",
                        )
                    ],
                    [
                        ib("◀️ بازگشت", callback_data="mg_back"),
                    ],
                ]
            ),
        )
        return MANAGE_EPISODES if manage.get("level") == 3 else MANAGE_GROUPS

    if data == "mg_group_link_toggle":
        share_code = manage.get("share_code")
        if not share_code:
            await query.answer("❌ لینک این فصل ساخته نشد.", show_alert=True)
            return MANAGE_GROUPS
        active = (manage.get("share_status") or "active") == "active"
        db.set_group_link_status(share_code, not active)
        manage["share_status"] = "inactive" if active else "active"
        context.user_data["manage"] = manage
        await query.answer(
            "🚧 لینک فصل غیرفعال شد."
            if active
            else "✅ لینک فصل فعال شد."
        )
        url = await build_group_link(context, share_code)
        now_active = not active
        manage["share_status"] = "active" if now_active else "inactive"
        context.user_data["manage"] = manage
        await query.edit_message_text(
            f"{Msg.GROUP_LINK_TITLE}\n<code>{url}</code>\n\n"
            "این لینک برای همهٔ کیفیت‌ها و قسمت‌های این "
            "فصل/پارت است.\n"
            + ("وضعیت: ✅ فعال" if now_active else "وضعیت: 🚧 غیرفعال"),
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            Msg.GROUP_LINK_TOGGLE_OFF
                            if now_active
                            else Msg.GROUP_LINK_TOGGLE_ON,
                            callback_data="mg_group_link_toggle",
                        )
                    ],
                    [ib("◀️ بازگشت", callback_data="mg_back")],
                ]
            ),
        )
        return MANAGE_EPISODES if manage.get("level") == 3 else MANAGE_GROUPS

    # --- بازگشت یک سطح بالاتر ---
    if data == "mg_back":
        level = manage.get("level", 1)

        if level == 4:
            if manage.get("is_cinema"):
                await show_group_list(chat_id, context)
                return MANAGE_GROUPS
            if manage.get("l3") is not None:
                await show_episode_list(chat_id, context)
                return MANAGE_EPISODES
            await show_group_list(chat_id, context)
            return MANAGE_GROUPS

        if level == 3:
            await show_group_list(chat_id, context)
            return MANAGE_GROUPS

        await show_link_list(chat_id, context, manage.get("page", 0))
        return MANAGE_LIST

    # --- R9: افزودن قسمت جدید به همین فصل (ورود به زنجیره آپلود) ---
    if data == "mg_add_ep":
        if manage.get("level") != 3:
            await query.answer(
                "❌ ابتدا فصل را انتخاب کنید.", show_alert=True
            )
            return MANAGE_EPISODES

        name = manage.get("name") or ""
        season = manage.get("season") or ""
        part = manage.get("part") or ""
        group_type = manage.get("group_type") or ""
        rows = db.get_group_links(
            name,
            season,
            part,
            episode_range=None,
            anime_type=group_type,
        )
        ref = {}
        if rows:
            ref = db.get_upload_by_id(rows[0].get("session_id")) or {}

        # کلیدهای ثابت فلوی آپلود از همین فصل پر می‌شوند
        # (بازه قسمت و کیفیت‌ها مثل «آپلود قسمت بعدی» از نو پرسیده می‌شوند)
        context.user_data["anime_name"] = name
        context.user_data["season_num"] = season
        context.user_data["part_num"] = part
        context.user_data["anime_type"] = ref.get("anime_type") or group_type
        context.user_data["channel_chat_id"] = ref.get("channel_chat_id")
        context.user_data["airing_status"] = ref.get("airing_status")
        context.user_data["db_name"] = get_database_name(
            ref.get("channel_chat_id")
        )
        for key in ("episode_range", "qualities", "mq_selected", "mq_queue"):
            context.user_data.pop(key, None)

        # import تنبل — بدون ایجاد حلقه ماژولی بین پکیج‌ها
        from ..upload.common import (
            EPISODE_QUESTION_TEXT,
            episode_question_text_for,
            set_question_message,
        )

        # R50: مثل زنجیرهٔ آپلود، «لغو آپلود» زیر پرامپت باشد + پیام
        # سؤال برای بستن خودکار پس از جواب ثبت شود.
        # R54: فرعی‌ها ⇒ راهنمای کد غیرعددی (20.5 / 19R)
        await query.edit_message_text(
            episode_question_text_for(season),
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        set_question_message(
            context, getattr(query.message, "message_id", None)
        )
        return EPISODE_RANGE

    # --- R10: خلاصه داستان فصل ---
    if data in ("mg_bluray", "mg_bluray_ep"):
        # B20/B22: تاگل بلوری دوطرفه — صفحهٔ قسمت‌ها (mg_bluray) کل
        # فصل/پارت/سینمایی؛ صفحهٔ کیفیت‌ها (mg_bluray_ep) فقط اپیزود
        # انتخاب‌شده (سینمایی: episode=None ⇒ همان کل فیلم).
        name = manage.get("name") or ""
        season = manage.get("season") or ""
        part = manage.get("part") or ""
        episode = (
            manage.get("episode")
            if data == "mg_bluray_ep"
            else None
        )
        current = db.get_group_bluray(
            name, season, part, episode_range=episode
        )
        new_value = 0 if current else 1
        changed = db.set_group_bluray(
            name, season, part, new_value, episode_range=episode
        )
        toast = (
            f"🖨 بلوری شد — {changed} لینک"
            if new_value
            else f"🖨 بلوری حذف شد — {changed} لینک"
        )
        await query.answer(toast)
        return await _refresh_current(chat_id, context, manage)

    # --- تنظیمات بیشتر گروه: خانوادگی / بلوری / بازه‌ای‌کردن ---
    if data == "mg_more":
        if manage.get("level") == 4 and manage.get("is_cinema"):
            manage["more_host"] = "qualities"
        elif manage.get("level") == 3:
            manage["more_host"] = "episodes"
        else:
            manage.setdefault(
                "more_host",
                "episode" if manage.get("level") == 4 else "episodes",
            )
        context.user_data["manage"] = manage
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_ep":
        # ۱.۲۵: تنظیمات بیشترِ بازهٔ قسمتِ انتخاب‌شده (صفحهٔ کیفیت‌ها)
        manage["more_host"] = "episode"
        context.user_data["manage"] = manage
        await show_more_settings(chat_id, context)
        return MANAGE_QUALITIES

    if data == "mg_more_back":
        manage.pop("in_more", None)
        context.user_data["manage"] = manage
        if more_state(manage) == MANAGE_QUALITIES:
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    # ۲.۰.۶: صفحهٔ عکس پنل فصل — درجا روی همان پیام لیست (مثل خلاصه داستان)
    if data == "mg_group_photo":
        await query.answer()
        await show_group_photo_screen(chat_id, context)
        return MANAGE_GROUPS

    if data == "mg_group_photo_add":
        manage["group_photo_wait"] = True
        context.user_data["manage"] = manage
        await query.answer()
        await query.edit_message_text(
            "🖼️ عکس را همین‌جا به‌صورت عکس بفرست، یا لینک/آیدی پیام عکس "
            "در کانال را بنویس.\n"
            "برای حذف عکس فعلی «حذف» و برای لغو «لغو» را بفرست.",
            reply_markup=InlineKeyboardMarkup(
                [[ib("🔙 بازگشت به عکس پنل فصل", callback_data="mg_group_photo")]]
            ),
        )
        return MANAGE_GROUP_PHOTO

    if data == "mg_group_photo_preview":
        sent = await send_group_photo_preview(chat_id, context)
        if sent:
            await query.answer("🖼️ پیش‌نمایش عکس فرستاده شد")
        else:
            await query.answer("❌ پیش‌نمایش عکس ممکن نبود", show_alert=True)
        return MANAGE_GROUPS

    if data == "mg_group_photo_del":
        for _name in _group_photo_names(manage):
            db.delete_group_panel_photo(_name)
        await query.answer("🗑️ عکس حذف شد")
        await show_group_photo_screen(chat_id, context)
        return MANAGE_GROUPS

    if data == "mg_group_photo_back":
        await query.answer()
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    # ۲.۰.۳: تاگل «خانوادگی» کل انیمه از سطح ۲ (همهٔ فصل/پارت/فیلم)
    if data == "mg_family_anime":
        names = {
            group.get("anime_name")
            for group in (manage.get("l2") or [])
            if group.get("anime_name")
        }
        if not names and manage.get("name"):
            names = {manage["name"]}
        if not names:
            await query.answer(
                "❌ ابتدا یک انیمه را انتخاب کن.", show_alert=True
            )
            return MANAGE_GROUPS
        current = any(db.anime_is_family(name) for name in names)
        for name in names:
            db.set_anime_family(name, not current)
        await query.answer(
            "👨‍👩‍👧 کل انیمه خانوادگی شد."
            if not current
            else "👨‍👩‍👧 علامت خانوادگی از کل انیمه برداشته شد."
        )
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    if data == "mg_more_family":
        name, season, part, group_type, _is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        current = db.group_is_family_for(name, season, part, group_type)
        db.set_group_family(name, season, part, group_type, not current)
        await query.answer(
            "👨‍👩‍👧 گروه خانوادگی شد."
            if not current
            else "👨‍👩‍👧 علامت خانوادگی برداشته شد."
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_bluray":
        name, season, part, _group_type, _is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        current = db.get_group_bluray(name, season, part)
        new_value = 0 if current else 1
        changed = db.set_group_bluray(name, season, part, new_value)
        await query.answer(
            f"🖨 بلوری شد — {changed} لینک"
            if new_value
            else f"🖨 بلوری حذف شد — {changed} لینک"
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    # --- ۱.۲۵: تغییر فصل/پارت گروه، غیرفعال‌کردن فصل، تنظیمات قسمت ---
    if data == "mg_more_season":
        name, season, part, _group_type, is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        display = manage.get("display_name") or name
        label = _group_label(season, part, is_cinema)
        if is_cinema:
            prompt = (
                "🎬 تغییر شماره سینمایی\n\n"
                f"🎬 {display} | {label}\n\n"
                "شمارهٔ جدید سینمایی را وارد کن "
                "(برای بی‌شماره بنویس: ندارد)\n\n"
                "• روی همهٔ لینک‌های این سینمایی اعمال می‌شود.\n"
                "• لینک فصل ثابت می‌ماند.\n\n"
                "برای لغو، دکمهٔ «◀️ بازگشت» را بزن."
            )
        else:
            prompt = (
                "🔢 تغییر فصل\n\n"
                f"🎬 {display} | {label}\n\n"
                f"فصل فعلی: {season or 'نامشخص'}\n"
                "فصل جدید را وارد کن؛ مثلاً: 2\n\n"
                "• روی همهٔ لینک‌های همین فصل/پارت اعمال می‌شود.\n"
                "• لینک فصل ثابت می‌ماند.\n\n"
                "برای لغو، دکمهٔ «◀️ بازگشت» را بزن."
            )
        await query.edit_message_text(
            prompt,
            reply_markup=InlineKeyboardMarkup(
                [[ib("◀️ بازگشت", callback_data="mg_more")]]
            ),
        )
        context.user_data["group_season_waiting"] = True
        await query.answer()
        return MANAGE_EDIT

    if data == "mg_more_part":
        name, season, part, _group_type, is_cinema = more_group(manage)
        if not name or is_cinema:
            await query.answer(
                "❌ تغییر پارت فقط برای فصل‌هاست.", show_alert=True
            )
            return more_state(manage)
        display = manage.get("display_name") or name
        label = _group_label(season, part, False)
        await query.edit_message_text(
            "📦 تغییر پارت\n\n"
            f"🎬 {display} | {label}\n\n"
            f"پارت فعلی: {part or 'ندارد'}\n"
            "پارت جدید را وارد کن یا دکمهٔ «ندارد» را بزن.\n\n"
            "• روی همهٔ لینک‌های همین فصل/پارت اعمال می‌شود.\n"
            "• لینک فصل ثابت می‌ماند.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "ندارد",
                            callback_data="mg_more_part_none",
                            style="primary",
                        )
                    ],
                    [ib("◀️ بازگشت", callback_data="mg_more")],
                ]
            ),
        )
        context.user_data["group_part_waiting"] = True
        await query.answer()
        return MANAGE_EDIT

    if data == "mg_more_part_none":
        # ۲.۰: «ندارد» آبی — پارت کل گروه پاک می‌شود (لینک فصل ثابت)
        name, old_season, old_part, group_type, is_cinema = more_group(manage)
        if not name or is_cinema:
            await query.answer(
                "❌ تغییر پارت فقط برای فصل‌هاست.", show_alert=True
            )
            return more_state(manage)
        if not (old_part or ""):
            await query.answer(
                "این فصل همین حالا هم پارت ندارد.", show_alert=True
            )
            return more_state(manage)
        res = db.rename_group_season_part(
            name, old_season, old_part, new_part=""
        )
        if not res["ok"]:
            await query.answer("❌ تغییر پارت انجام نشد.", show_alert=True)
            return more_state(manage)
        manage["part"] = res["part_num"]
        entries = db.get_episode_entries(
            name, old_season, res["part_num"], anime_type=group_type
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["ep_page"] = 0
        context.user_data["manage"] = manage
        await query.answer(
            f"✅ پارت حذف شد — {res['uploads']} لینک جابه‌جا شد."
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_group_toggle":
        name, season, part, _group_type, is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        noun = "سینمایی" if is_cinema else "فصل"
        any_active = db.group_any_active(name, season, part)
        changed = db.set_group_status(name, season, part, not any_active)
        await query.answer(
            f"✅ {noun} فعال شد — {changed} لینک"
            if not any_active
            else f"❌ {noun} غیرفعال شد — {changed} لینک"
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_ep_bluray":
        name, season, part, _group_type, _is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک قسمت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        episode = manage.get("episode")
        current = db.get_group_bluray(
            name, season, part, episode_range=episode
        )
        new_value = 0 if current else 1
        changed = db.set_group_bluray(
            name, season, part, new_value, episode_range=episode
        )
        await query.answer(
            f"🖨 بلوری شد — {changed} لینک"
            if new_value
            else f"🖨 بلوری حذف شد — {changed} لینک"
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_psplit_toggle":
        name, season, part, group_type, _is_cinema = more_group(manage)
        if not name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        current = db.group_panel_split_for(name, season, part, group_type)
        db.set_group_panel_split(
            name, season, part, group_type, not current
        )
        await query.answer(
            "🗂️ پنل فصل حالا دونه‌دونه (تکی) نشان داده می‌شود."
            if not current
            else "🗂️ پنل فصل به حالت بازه‌ای برگشت."
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if data == "mg_more_ep_edit_episodes":
        rows = list(manage.get("l4") or [])
        if not rows:
            await query.answer(
                "❌ ابتدا یک قسمت را انتخاب کن.", show_alert=True
            )
            return more_state(manage)
        await query.edit_message_text(
            "📺 ویرایش قسمت‌ها\n\n"
            f"قسمت فعلی: {manage.get('episode') or 'نامشخص'}\n\n"
            f"محدودهٔ قسمت جدید را وارد کن. {EPISODE_IDS_HINT}\n\n"
            f"• روی همهٔ {len(rows)} کیفیتِ این قسمت اعمال می‌شود.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            reply_markup=InlineKeyboardMarkup(
                [[ib("◀️ بازگشت", callback_data="mg_more")]]
            ),
        )
        context.user_data["group_episode_waiting"] = True
        await query.answer()
        return MANAGE_EDIT

    if data == "mg_more_merge":
        name, season, part, _group_type, is_cinema = more_group(manage)
        if not name or is_cinema:
            await query.answer(
                "❌ بازه‌ای‌کردن فقط برای قسمت‌های یک فصل است.",
                show_alert=True,
            )
            return more_state(manage)
        display = manage.get("display_name") or name
        label = _group_label(season, part, False)
        await query.edit_message_text(
            "🔗 بازه‌ای کردن قسمت‌های تکی\n\n"
            f"🎬 {display} | {label}\n\n"
            "محدودهٔ قسمت‌هایی را که می‌خواهی جمع کنی وارد کن؛ مثلاً: 1-12\n\n"
            "• هر کیفیت جدا یکی می‌شود (قسمت‌های تکیِ همان کیفیت ← یک لینک بازه‌ای).\n"
            "• فقط وقتی همهٔ قسمت‌های محدوده به‌صورت تکی موجود باشند.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            reply_markup=InlineKeyboardMarkup(
                [[ib("◀️ بازگشت", callback_data="mg_more")]]
            ),
        )
        context.user_data["merge_waiting"] = True
        await query.answer()
        return MANAGE_EDIT

    if data == "mg_merge_confirm":
        name, season, part, group_type, _is_cinema = more_group(manage)
        episodes = manage.get("merge_episodes") or []
        if not name or not episodes:
            await query.answer("❌ عملیات نامعتبر است.", show_alert=True)
            await show_more_settings(chat_id, context)
            return more_state(manage)
        res = db.merge_single_episodes(
            name, season, part, episodes, apply=True
        )
        if not res["ok"]:
            await query.answer(
                "❌ بازه‌ای‌کردن انجام نشد؛ محدوده را دوباره بررسی کن.",
                show_alert=True,
            )
            await show_more_settings(chat_id, context)
            return more_state(manage)
        manage.pop("merge_episodes", None)
        manage.pop("in_more", None)
        manage["more_host"] = "episodes"
        entries = db.get_episode_entries(
            name, season, part, anime_type=group_type
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["level"] = 3
        manage["ep_page"] = 0
        manage.pop("episode", None)
        manage.pop("l4", None)
        context.user_data["manage"] = manage
        await query.answer(
            f"🔗 بازه‌ای شد: {res['merged_buckets']} کیفیت جمع شد و "
            f"{res['removed_links']} لینک تکی یکی شد."
        )
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    if data.startswith("mg_sum"):
        return await handle_summary_callback(context, manage, query, data)

    # --- بقیه رفتارهای موجود (بدون تغییر) ---
    # --- R16: «📛 فهرست اسم‌ها» — اسم‌های جستجوی اضافی (۳ دامنه) ---
    if data.startswith("mg_extra:"):
        scope = data.split(":", 1)[1]
        session_id = ""
        if scope.startswith("link:"):
            session_id = scope.split(":", 1)[1]
            scope = "link"
        if scope not in ("anime", "group", "link") or (
            scope == "link" and not session_id
        ):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return _level_state(manage)
        if scope == "anime" and not (manage.get("names") or []):
            await query.answer(
                "❌ ابتدا یک انیمه را انتخاب کن.", show_alert=True
            )
            return _level_state(manage)
        if scope == "group" and not (manage.get("name") or ""):
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.", show_alert=True
            )
            return _level_state(manage)
        await query.answer()
        await show_extras_panel(chat_id, context, scope, session_id or None)
        return extras_ret_state(_manage(context))

    if data.startswith("mg_extra_del:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        names = (manage.get("extra") or {}).get("names") or []
        if idx < 0 or idx >= len(names):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            await show_extras_panel(chat_id, context)
            return extras_ret_state(manage)
        name = names[idx]
        db.delete_extra_name(extra_name=name, **_extra_kwargs(manage))
        await query.answer(f"🗑 اسم «{name}» حذف شد.")
        await show_extras_panel(chat_id, context)
        return extras_ret_state(_manage(context))

    if data == "mg_extra_add":
        await query.answer()
        await start_extras_add(chat_id, context)
        return MANAGE_EXTRA_TEXT

    if data in ("mg_extra_back", "mg_extra_cancel"):
        await query.answer()
        return await render_extras_host(chat_id, context)

    if data == "create_new":
        await query.edit_message_text(
            "📤 برای ایجاد لینک جدید، از منوی اصلی گزینه «آپلود» را انتخاب کنید."
        )
        await go_to_main_menu(context, chat_id)
        context.user_data.pop("manage", None)
        return ConversationHandler.END

    if data == "search_links":
        await query.edit_message_text("🔍 نام انیمه را برای جستجو وارد کنید:")
        context.user_data["search_mode"] = True
        return MANAGE_SEARCH

    if data == "rename_display":
        # R12-2: تغییر نام ظاهری در سطح عضو (نام واقعی، فصل، پارت) —
        # دیگر روی کل نام واقعی اثر نمی‌گذارد.
        current_name = manage.get("name") or ""
        season = manage.get("season") or ""
        part = manage.get("part") or ""
        if not current_name:
            await query.answer(
                "❌ ابتدا یک فصل/پارت را انتخاب کن.",
                show_alert=True,
            )
            return _level_state(manage)

        current_alias = db.get_display_for(current_name, season, part)
        label = _group_label(season, part, bool(manage.get("is_cinema")))
        context.user_data["rename_waiting"] = "display"
        context.user_data["rename_triple"] = (current_name, season, part)
        await query.edit_message_text(
            f"🎭 تغییر نام ظاهری — فقط برای «{current_name} {label}»\n\n"
            f"📛 نام واقعی: {current_name}\n"
            f"🎭 نام ظاهری فعلی: {current_alias}\n\n"
            "نام جدید (فقط حروف انگلیسی) را وارد کن:\n"
            "• اگر با نام ظاهری انیمه دیگری یکی شود، در لیست اول "
            "پیش هم قرار می‌گیرند.\n"
            "• اگر متفاوت باشد، این فصل/پارت یک انیمه جدا می‌شود.\n"
            "• نام لینک‌ها دست نمی‌خورد.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            reply_markup=_alias_reset_keyboard(
                "alias_reset_member", "split_cancel"
            ),
        )
        return MANAGE_EDIT

    if data == "rename_physical":
        current = manage.get("name") or ""
        # رفع باگ ۵د-۱: فقط نام واقعیِ همین فصل/فیلم درگیر تغییر می‌شود
        members = [current] if current else list(manage.get("names") or [])
        member_note = ""
        if len(members) > 1:
            member_note = (
                "نام‌های واقعی این ردیف:\n• "
                + "\n• ".join(members)
                + "\n\n"
            )
        await query.edit_message_text(
            "🔁 تغییر نام لینک‌های همین فصل\n\n"
            f"نام فعلی: {current}\n\n"
            + member_note
            + "نام جدید را وارد کن (فقط حروف انگلیسی).\n"
            "⚠️ نام لینک‌های همین فصل در دیتابیس واقعاً تغییر می‌کند؛ "
            "اگر نام از قبل وجود داشته باشد، لینک‌ها زیر آن ادغام "
            "می‌شوند.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            # R23: دکمهٔ بازگشت اینلاین به‌جای /cancel
            reply_markup=_back_keyboard("level"),
        )
        context.user_data["rename_waiting"] = "physical"
        return MANAGE_EDIT

    if data == "split_anime":
        # R12-2: جداسازی = انتخاب عضو (نام، فصل، پارت) و دادن
        # نام ظاهری جدید به آن — دیگر برچسبی حذف نمی‌شود.
        members = manage.get("l2") or []
        if len(members) < 2:
            await query.answer(
                "ℹ️ این ردیف ادغام نشده است.",
                show_alert=True,
            )
            return _level_state(manage)
        keyboard = []
        for i, member in enumerate(members):
            member_label = _group_label(
                member.get("season_num") or "",
                member.get("part_num") or "",
                bool(member.get("is_cinema")),
            )
            keyboard.append(
                [
                    ib(
                        f"{member.get('anime_name')} — {member_label}",
                        callback_data=f"split:{i}",
                    )
                ]
            )
        keyboard.append(
            [
                ib(
                    "◀️ بازگشت", callback_data="split_cancel"
                )
            ]
        )
        await query.edit_message_text(
            "✂️ جداسازی — کدام فصل/پارت جدا شود؟\n\n"
            "(برای عضو انتخابی نام ظاهری جدید پرسیده می‌شود.)",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return _level_state(manage)

    if data == "split_cancel":
        context.user_data.pop("rename_waiting", None)
        context.user_data.pop("rename_triple", None)
        return await _refresh_current(chat_id, context, manage)

    if data.startswith("split:"):
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        members = manage.get("l2") or []
        if idx < 0 or idx >= len(members):
            await query.answer("❌ گزینه نامعتبر.", show_alert=True)
            return _level_state(manage)
        member = members[idx]
        name = member.get("anime_name") or ""
        season = member.get("season_num") or ""
        part = member.get("part_num") or ""
        current_alias = db.get_display_for(name, season, part)
        label = _group_label(season, part, bool(member.get("is_cinema")))
        context.user_data["rename_waiting"] = "display"
        context.user_data["rename_triple"] = (name, season, part)
        await query.edit_message_text(
            f"✂️ جداسازی «{name} {label}»\n\n"
            f"🎭 نام ظاهری فعلی: {current_alias}\n\n"
            "نام ظاهری جدید (فقط حروف انگلیسی) را وارد کن —\n"
            "باید با نام ظاهری گروه متفاوت باشد تا جدا شود.\n\n"
            "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            reply_markup=_alias_reset_keyboard(
                "alias_reset_member", "split_cancel"
            ),
        )
        return MANAGE_EDIT

    if data.startswith("view_link:"):
        # R12-2: بازگشت از پرامپت‌ها ⇒ کلیدهای موقت ویرایش پاک شوند
        for key in ("edit_session", "edit_field", "waiting_for_input"):
            context.user_data.pop(key, None)
        session_id = data.split(":", 1)[1]
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data == "alias_reset_member":
        # R12-2: ریست نام ظاهری عضو به نام واقعی (حذف ردیف سطح فصل
        # + برچسب پیش‌فرض کل نام) — مسیر بازگشت از ادغام قدیمی.
        triple = context.user_data.pop("rename_triple", None)
        context.user_data.pop("rename_waiting", None)
        if not triple:
            await query.answer("❌ عملیات نامعتبر.", show_alert=True)
            return _level_state(manage)
        name, season, part = triple
        db.clear_display_for(name, season, part)
        db.clear_display_for(name, "", "")
        _recalc_manage_group(manage, name, season, part)
        context.user_data["manage"] = manage
        await query.answer(
            f"↩️ نام ظاهری «{name}» به نام واقعی‌اش برگشت."
        )
        return await _refresh_current(chat_id, context, manage)

    if data.startswith("alias_reset_detail:"):
        # B1: ریست فقط alias خودِ لینک را پاک می‌کند ⇒ بازگشت به ارثی
        # فصل/نام/واقعی (دکمه‌های سطح فصل در صفحه قسمت‌ها/کیفیت‌ها هستند).
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        had_own = db.clear_link_display(session_id)
        for key in ("edit_session", "edit_field", "waiting_for_input"):
            context.user_data.pop(key, None)
        effective = db.get_display_for(
            link["anime_name"],
            link.get("season_num"),
            link.get("part_num"),
        )
        if had_own:
            toast = f"↩️ alias خود لینک حذف شد — ارثی فصل: {effective}"
        else:
            toast = f"↩️ این لینک alias جدا نداشت — ارثی فصل: {effective}"
        await query.answer(toast)
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data.startswith("edit:"):
        _, action, session_id = data.split(":", 2)
        context.user_data["edit_session"] = session_id
        context.user_data["edit_field"] = action

        if action == "alias":
            # B1: نام ظاهری در سطح *لینک* — فقط همین لینک تغییر می‌کند
            link = db.get_upload_by_id(session_id)
            if not link:
                await query.answer("❌ لینک پیدا نشد.", show_alert=True)
                for key in ("edit_session", "edit_field"):
                    context.user_data.pop(key, None)
                return MANAGE_DETAIL
            own = db.get_link_display(session_id)
            inherited = db.get_display_for(
                link["anime_name"],
                link.get("season_num"),
                link.get("part_num"),
            )
            current_line = (
                f"🎭 نام ظاهری فعلی: {own} (ست‌شده روی همین لینک)"
                if own
                else f"🎭 نام ظاهری فعلی: {inherited} (ارثی از فصل)"
            )
            await query.edit_message_text(
                "🎭 تغییر نام ظاهری — فقط برای همین لینک\n\n"
                f"📛 نام واقعی: {link['anime_name']}\n"
                f"{current_line}\n\n"
                "نام ظاهری جدید (فقط حروف انگلیسی) را وارد کن:\n"
                "• فقط همین لینک تغییر می‌کند؛ بقیه لینک‌های فصل دست "
                "نمی‌خورند.\n"
                "• اگر با نام ظاهری گروه دیگری یکی شود، در لیست اول "
                "پیش آن‌ها قرار می‌گیرد.\n"
                "• اگر متفاوت باشد، این لینک یک انیمه جدا حساب می‌شود.\n\n"
                "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
                reply_markup=_alias_reset_keyboard(
                    f"alias_reset_detail:{session_id}",
                    f"view_link:{session_id}",
                ),
            )
            context.user_data["waiting_for_input"] = True
            return MANAGE_EDIT

        if action == "quality":
            await query.edit_message_text(
                "📹 کیفیت جدید را انتخاب کنید:",
                reply_markup=build_quality_edit_keyboard(session_id),
            )
            return MANAGE_DETAIL

        if action == "part":
            kb = InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "ندارد ➖",
                            callback_data=f"set_part_none:{session_id}",
                        )
                    ],
                    # R23: بازگشت اینلاین به‌جای /cancel
                    [
                        ib(
                            "◀️ بازگشت",
                            callback_data=f"input_back:link:{session_id}",
                        )
                    ],
                ]
            )
            await query.edit_message_text(
                "📦 پارت جدید را وارد کنید:\n"
                "(اگر ندارد دکمه «ندارد ➖» را بزن)\n\n"
                "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
                reply_markup=kb,
            )
            context.user_data["waiting_for_input"] = True
            return MANAGE_EDIT

        if action == "season":
            link = db.get_upload_by_id(session_id)
            if link and link.get("anime_type") == "سینمایی":
                # R19b: مثل ویرایش پارت — دکمهٔ قرمز «شماره ندارد» زیر
                # پرامپت تا سینمایی‌های قبلی هم بدون شماره شوند.
                kb = InlineKeyboardMarkup(
                    [
                        [
                            ib(
                                "➖ شماره ندارد",
                                callback_data=(
                                    f"set_season_none:{session_id}"
                                ),
                                style="danger",
                            )
                        ],
                        # R23: بازگشت اینلاین به‌جای /cancel
                        [
                            ib(
                                "◀️ بازگشت",
                                callback_data=(
                                    f"input_back:link:{session_id}"
                                ),
                            )
                        ],
                    ]
                )
                await query.edit_message_text(
                    "🎬 شماره سینمایی جدید را وارد کنید:\n"
                    "(اگر ندارد دکمه «➖ شماره ندارد» را بزن)\n\n"
                    "برای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
                    reply_markup=kb,
                )
                context.user_data["waiting_for_input"] = True
                return MANAGE_EDIT
            prompts = {"season": "🔢 فصل جدید را وارد کنید:"}
        else:
            prompts = {
                "name": "✏️ نام جدید انیمه را وارد کنید:",
                "episode": "📺 محدوده قسمت‌های جدید را وارد کنید. "
                + EPISODE_IDS_HINT,
                "channel": "🔢 محدوده پیام جدید را وارد کنید. "
                + MSG_IDS_HINT,
            }

        # R24 (P14): action ناشناخته (دکمهٔ کهنه/نسخهٔ قدیمی پنل) دیگر
        # KeyError نمی‌دهد؛ پیام روشن + بازگشت به جزئیات لینک.
        prompt = prompts.get(action)
        if prompt is None:
            logger.warning(
                "action ناشناخته در پرامپت ویرایش: %r", action
            )
            await query.answer("❌ گزینهٔ نامعتبر.", show_alert=True)
            await show_link_detail(chat_id, context, session_id)
            return MANAGE_DETAIL

        await query.edit_message_text(
            prompt
            + "\n\nبرای لغو، دکمهٔ «◀️ بازگشت» را بزن.",
            # R23: بازگشت اینلاین به جزئیات همین لینک
            reply_markup=_back_keyboard(f"link:{session_id}"),
        )
        context.user_data["waiting_for_input"] = True
        return MANAGE_EDIT

    if data.startswith("set_part_none:"):
        session_id = data.split(":", 1)[1]
        if db.update_upload(session_id, "part_num", ""):
            await query.answer("✅ پارت حذف شد.")
            for key in ("edit_session", "edit_field", "waiting_for_input"):
                context.user_data.pop(key, None)
            await show_link_detail(chat_id, context, session_id)
        else:
            await query.answer("❌ خطا در ذخیره.")
        return MANAGE_DETAIL

    if data.startswith("set_season_none:"):
        # R19b: حذف شمارهٔ سینمایی — آینهٔ set_part_none (فقط سینمایی)
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if link and link.get("anime_type") == "سینمایی":
            if db.update_upload(session_id, "season_num", ""):
                await query.answer("✅ شماره سینمایی حذف شد.")
                for key in (
                    "edit_session", "edit_field", "waiting_for_input"
                ):
                    context.user_data.pop(key, None)
                await show_link_detail(chat_id, context, session_id)
            else:
                await query.answer("❌ خطا در ذخیره.")
        else:
            await query.answer("❌ فقط برای سینمایی ممکن است.")
            for key in ("edit_session", "edit_field", "waiting_for_input"):
                context.user_data.pop(key, None)
            if link:
                await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data.startswith("set_quality:"):
        parts = data.split(":")
        session_id = parts[-1]
        quality = ":".join(parts[1:-1])
        if db.update_upload(session_id, "quality", quality):
            await query.answer(f"✅ کیفیت به {format_quality(quality)} تغییر یافت.")  # R52
            await show_link_detail(chat_id, context, session_id)
        else:
            await query.answer("❌ خطا در تغییر کیفیت.")
        return MANAGE_DETAIL

    if data.startswith("toggle:"):
        session_id = data.split(":", 1)[1]
        if db.toggle_status(session_id):
            await query.answer("✅ وضعیت لینک تغییر یافت.")
            await show_link_detail(chat_id, context, session_id)
        else:
            await query.answer("❌ خطا در تغییر وضعیت.")
        return MANAGE_DETAIL

    if data.startswith("delete:"):
        session_id = data.split(":", 1)[1]
        keyboard = [
            [
                ib(
                    "✅ بله، حذف کن",
                    callback_data=f"confirm_delete:{session_id}",
                ),
                ib(
                    "❌ خیر، لغو کن",
                    callback_data=f"view_link:{session_id}",
                ),
            ]
        ]
        await query.edit_message_text(
            "⚠️ آیا مطمئنید که می‌خواهید این لینک را حذف کنید؟",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return MANAGE_DETAIL

    if data.startswith("confirm_delete:"):
        session_id = data.split(":", 1)[1]
        if db.delete_upload(session_id):
            # R16: اسم‌های جستجوی لینک‌محور هم با خود لینک می‌روند
            db.delete_link_extra_names(session_id)
            await query.edit_message_text("✅ لینک با موفقیت حذف شد.")
            # B16: پیامِ جاری حالا toast حذف است ⇒ لیست بعدی با پیام
            # جدید ارسال شود (list_message_id پاک می‌شود).
            manage.pop("list_message_id", None)
            if manage.get("l4") is not None:
                manage["l4"] = [
                    row
                    for row in manage["l4"]
                    if row.get("session_id") != session_id
                ]
            context.user_data["manage"] = manage

            if manage.get("level") == 4 and manage.get("l4") is not None:
                await show_quality_list(chat_id, context)
                return MANAGE_QUALITIES

            await show_link_list(chat_id, context, manage.get("page", 0))
            return MANAGE_LIST
        await query.answer("❌ خطا در حذف لینک.")
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    # --- فاز ۱: تکی‌کردن بازه (پیش‌نمایش جفت‌ها ← تأیید ← اجرا) ---
    if data.startswith("mg_split_confirm:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        res = db.split_upload_range(session_id, apply=True)
        if not res["ok"]:
            await query.answer(
                "❌ تکی‌کردن انجام نشد (تعداد قسمت‌ها با پیام‌ها برابر نیست).",
                show_alert=True,
            )
            await show_link_detail(chat_id, context, session_id)
            return MANAGE_DETAIL

        toast = f"✂️ بازه تکی شد: {res['count']} لینک تک‌قسمتی ساخته شد."
        m_name = manage.get("name") or link["anime_name"]
        m_season = manage.get("season")
        if m_season is None:
            m_season = link.get("season_num") or ""
        m_part = manage.get("part")
        if m_part is None:
            m_part = link.get("part_num") or ""
        gtype = link.get("anime_type") or ""

        if gtype == "سینمایی":
            manage["l4"] = db.get_group_links(
                m_name, m_season, m_part,
                episode_range=None, anime_type=gtype,
            )
            manage["level"] = 4
            context.user_data["manage"] = manage
            await query.answer(toast)
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES

        # فهرست قسمت‌ها برای مسیر ناوبری فعلی بازسازی می‌شود (مثل m2)
        entries = db.get_episode_entries(
            m_name, m_season, m_part, anime_type=gtype
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["level"] = 3
        manage["ep_page"] = 0
        manage.pop("episode", None)
        manage.pop("l4", None)
        context.user_data["manage"] = manage
        await query.answer(toast)
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    if data.startswith("mg_split:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        res = db.split_upload_range(session_id)
        back_kb = InlineKeyboardMarkup(
            [[ib("◀️ بازگشت", callback_data=f"view_link:{session_id}")]]
        )
        if res["reason"] == "mismatch":
            await query.edit_message_text(
                "✂️ تکی‌کردن بازه ممکن نیست:\n\n"
                f"📺 قسمت‌ها ({len(res['episodes'])}): {link['episode_range']}\n"
                f"🔢 پیام‌های کانال ({len(res['messages'])}): "
                f"{link['channel_msg_range']}\n\n"
                "تعداد قسمت‌ها با تعداد پیام‌ها برابر نیست؛ "
                "اول یکی‌شان را ویرایش کن، بعد تکی کن.",
                reply_markup=back_kb,
            )
            await query.answer()
            return MANAGE_DETAIL
        if not res["ok"]:
            await query.answer(
                "❌ این لینک بازهٔ چندتایی ندارد.", show_alert=True
            )
            return MANAGE_DETAIL

        pairs = res["pairs"]
        shown = pairs[:6]
        pair_lines = [
            f"• قسمت {ep} ← پیام {mid}" for ep, mid in shown
        ]
        if len(pairs) > len(shown):
            pair_lines.append(f"… و {len(pairs) - len(shown)} جفت دیگر")

        await query.edit_message_text(
            "✂️ تکی‌کردن بازه\n\n"
            f"🎬 {link['anime_name']} | {format_quality(link['quality'])}\n"
            f"📺 قسمت‌ها: {link['episode_range']}\n"
            f"🔢 پیام‌ها: {link['channel_msg_range']}\n\n"
            f"جفت‌های ساخته‌شده ({len(pairs)}):\n"
            + "\n".join(pair_lines)
            + "\n\n⚠️ لینک تکی فعلی بعد از تکی‌شدن فقط قسمت اول را می‌دهد.\n"
            "🔗 لینک فصل تغییری نمی‌کند.\n"
            "📥 دانلودها و گزارش‌های این لینک روی قسمت اول می‌مانند.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "✅ بله، تکی کن",
                            callback_data=f"mg_split_confirm:{session_id}",
                            style="success",
                        ),
                        ib(
                            "◀️ بازگشت",
                            callback_data=f"view_link:{session_id}",
                        ),
                    ]
                ]
            ),
        )
        await query.answer()
        return MANAGE_DETAIL

    # --- فاز ۱ اصلاحیه: «فقط پنل فصل تکی» (panel_split) — مدیریت دست‌نخورده ---
    # --- فاز ۵: تاگل «خانوادگی» گروه (بخش خانوادگی پنل یونا) ---
    if data.startswith("mg_family:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        current = db.group_is_family_for(
            link["anime_name"],
            link.get("season_num"),
            link.get("part_num"),
            link.get("anime_type") or "",
        )
        db.set_group_family(
            link["anime_name"],
            link.get("season_num"),
            link.get("part_num"),
            link.get("anime_type") or "",
            not current,
        )
        await query.answer(
            "👨‍👩‍👧 گروه خانوادگی شد."
            if not current
            else "👨‍👩‍👧 علامت خانوادگی برداشته شد."
        )
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data.startswith("mg_psplit_off:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        db.set_group_panel_split(
            link["anime_name"], link.get("season_num"),
            link.get("part_num"), link.get("anime_type") or "", False,
        )
        await query.answer("🗂️ پنل فصل به حالت بازه‌ای برگشت.")
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data.startswith("mg_psplit_confirm:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        db.set_group_panel_split(
            link["anime_name"], link.get("season_num"),
            link.get("part_num"), link.get("anime_type") or "", True,
        )
        await query.answer("🗂️ پنل فصل حالا دونه‌دونه (تکی) نشان داده می‌شود.")
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    if data.startswith("mg_psplit:"):
        session_id = data.split(":", 1)[1]
        link = db.get_upload_by_id(session_id)
        if not link:
            await query.answer("❌ لینک پیدا نشد.", show_alert=True)
            return MANAGE_DETAIL
        await query.edit_message_text(
            "🗂️ پنل فصل: فقط نمایش تکی\n\n"
            f"🎬 {link['anime_name']} | {format_quality(link['quality'])}\n"
            f"📺 قسمت‌ها: {link['episode_range']}\n"
            f"🔢 پیام‌ها: {link['channel_msg_range']}\n\n"
            "با این کار فقط **پنل لینک فصلِ کاربر** دونه‌دونه می‌شود "
            "(هر قسمت یک دکمه و هر دکمه فقط فایل همان قسمت).\n"
            "مدیریت فایل و لینک‌های فعلی همان بازه‌ای می‌مانند.\n"
            "🔗 لینک فصل تغییری نمی‌کند.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "✅ بله، پنل را تکی کن",
                            callback_data=f"mg_psplit_confirm:{session_id}",
                            style="success",
                        ),
                        ib(
                            "◀️ بازگشت",
                            callback_data=f"view_link:{session_id}",
                        ),
                    ]
                ]
            ),
        )
        await query.answer()
        return MANAGE_DETAIL

    # --- فاز ۱ اصلاحیه: تکی‌کردن همهٔ کیفیت‌های صفحهٔ فعلی (مثلاً ۴۸۰+۷۲۰+۱۰۸۰) ---
    if data == "mg_split_group_confirm":
        rows = list(manage.get("l4") or [])
        total_links = 0
        done = 0
        for row in rows:
            res = db.split_upload_range(row.get("session_id") or "", apply=True)
            if res["ok"]:
                done += 1
                total_links += res["count"]
        if not done or not rows:
            await query.answer(
                "❌ هیچ بازه‌ای تکی نشد (تعداد قسمت‌ها با پیام‌ها برابر نیست).",
                show_alert=True,
            )
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES

        toast = f"✂️ {done} کیفیت تکی شد: {total_links} لینک تک‌قسمتی ساخته شد."
        ref = db.get_upload_by_id(rows[0].get("session_id") or "") or {}
        m_name = manage.get("name") or ref.get("anime_name") or ""
        m_season = manage.get("season")
        if m_season is None:
            m_season = ref.get("season_num") or ""
        m_part = manage.get("part")
        if m_part is None:
            m_part = ref.get("part_num") or ""
        gtype = ref.get("anime_type") or ""

        if gtype == "سینمایی":
            manage["l4"] = db.get_group_links(
                m_name, m_season, m_part,
                episode_range=None, anime_type=gtype,
            )
            manage["level"] = 4
            context.user_data["manage"] = manage
            await query.answer(toast)
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES

        entries = db.get_episode_entries(
            m_name, m_season, m_part, anime_type=gtype
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["level"] = 3
        manage["ep_page"] = 0
        manage.pop("episode", None)
        manage.pop("l4", None)
        context.user_data["manage"] = manage
        await query.answer(toast)
        await show_episode_list(chat_id, context)
        return MANAGE_EPISODES

    if data == "mg_split_group":
        rows = list(manage.get("l4") or [])
        back_kb = InlineKeyboardMarkup(
            [[ib("◀️ بازگشت", callback_data="mg_back")]]
        )
        previews = []
        has_mismatch = False
        has_ok = False
        for row in rows:
            res = db.split_upload_range(row.get("session_id") or "")
            previews.append((row, res))
            if res["reason"] == "mismatch":
                has_mismatch = True
            elif res["ok"]:
                has_ok = True

        lines = []
        for row, res in previews:
            label = format_quality(row.get("quality") or "نامشخص")
            if res["ok"]:
                lines.append(
                    f"• {label}: قسمت‌های {row.get('episode_range')} "
                    f"← {res['count']} لینک تکی"
                )
            elif res["reason"] == "mismatch":
                lines.append(
                    f"• {label}: ❌ قسمت‌ها {len(res['episodes'])} و "
                    f"پیام‌ها {len(res['messages'])} — برابر نیستند"
                )
            else:
                lines.append(f"• {label}: تکی است (بازه ندارد)")

        if has_mismatch:
            await query.edit_message_text(
                "✂️ تکی‌کردن همهٔ کیفیت‌ها ممکن نیست:\n\n"
                + "\n".join(lines)
                + "\n\nاول تعداد قسمت‌ها و پیام‌ها را در کیفیت مشکل‌دار "
                "یکسان کن، بعد دوباره تلاش کن. هیچ تغییری نکرد.",
                reply_markup=back_kb,
            )
            await query.answer()
            return MANAGE_QUALITIES

        if not has_ok:
            await query.answer(
                "❌ در این صفحه بازهٔ چندتایی برای تکی‌کردن نیست.",
                show_alert=True,
            )
            return MANAGE_QUALITIES

        await query.edit_message_text(
            "✂️ تکی‌کردن بازهٔ همهٔ کیفیت‌ها\n\n"
            + "\n".join(lines)
            + "\n\n⚠️ لینک تکی فعلی هر کیفیت بعد از تکی‌شدن فقط قسمت اول "
            "را می‌دهد.\n"
            "🔗 لینک فصل تغییری نمی‌کند و پنل فصل هم دونه‌دونه می‌شود.\n"
            "📥 دانلودها و گزارش‌های هر لینک روی قسمت اولش می‌ماند.",
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "✅ بله، همه را تکی کن",
                            callback_data="mg_split_group_confirm",
                            style="success",
                        ),
                        ib("◀️ بازگشت", callback_data="mg_back"),
                    ]
                ]
            ),
        )
        await query.answer()
        return MANAGE_QUALITIES

    if data.startswith("add_quality:"):
        # P17 — دکمه از صفحه‌ی جزئیات به لیست کیفیت‌ها منتقل شد؛
        # state هم همان MANAGE_QUALITIES می‌ماند.
        session_id = data.split(":", 1)[1]
        ref = db.get_upload_by_id(session_id)
        if not ref:
            await query.answer("لینک مرجع پیدا نشد.")
            return MANAGE_QUALITIES

        context.user_data["add_quality_ref"] = ref
        await query.edit_message_text(
            "📹 کیفیت جدید را انتخاب کن:",
            reply_markup=build_add_quality_keyboard(session_id),
        )
        return MANAGE_QUALITIES

    if data.startswith("aq_"):
        quality = data[3:]
        # R50: قبلاً session_id در این شاخه هرگز مقدار نمی‌گرفت و کلیک روی
        # هر کیفیت با UnboundLocalError می‌شکست. مرجع از add_quality_ref یا
        # اولین ردیف لیست کیفیت‌ها (l4) بازسازی می‌شود.
        ref = context.user_data.get("add_quality_ref") or {}
        session_id = ref.get("session_id") or ""
        if not session_id:
            rows = manage.get("l4") or []
            if rows:
                session_id = rows[0].get("session_id") or ""
        if session_id and not ref:
            ref = db.get_upload_by_id(session_id) or {}
            if ref:
                context.user_data["add_quality_ref"] = ref
        context.user_data["aq_quality"] = quality
        context.user_data["aq_waiting"] = True
        await query.edit_message_text(
            f"✅ کیفیت: {format_quality(quality)}\n\n🔢 محدوده پیام را وارد کن. "  # R52
            + MSG_IDS_HINT,
            # R23: بازگشت اینلاین به کیفیت‌های همین لینک
            reply_markup=_back_keyboard(
                f"link:{session_id}" if session_id else "level"
            ),
        )
        return MANAGE_EDIT

    await query.answer(Msg.INVALID_COMMAND)
    return MANAGE_LIST
