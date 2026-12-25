"""گیرنده‌های متنی، ورود و لغو گفتگو."""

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
    build_add_quality_keyboard,
    build_pagination_row,
    build_quality_edit_keyboard,
    ib,
    main_menu_for,
)
from ...utils import (
    build_download_link,
    clear_forward_range,
    fmt_tehran,
    format_quality,
    forward_range_step,
    forwarded_channel_message_id,
    get_database_name,
    go_to_main_menu,
    is_forwarded_message,
    is_other_season_name,
    normalize_channel_input,
    normalize_digits,
    normalize_id_list_text,
    normalize_optional_text,
    parse_id_list,
    parse_range,
    safe_edit_or_send,
    total_pages,
    validate_anime_name,
    validate_channel_input,
    validate_episode_input,
)

from .common import _episode_sort_key, _group_label, _manage, _recalc_manage_group
from .detail import show_link_detail
from .extras import jump_to_extra_hit
from .groups import show_group_list
from .list_l1 import show_link_list
from .more import more_group, more_state, show_more_settings
from .qualities import show_quality_list
from .refresh import _refresh_current

logger = logging.getLogger(__name__)


@admin_only
async def start_management(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    context.user_data["manage"] = {
        "page": 0,
        "mode": "list",
        "search_term": None,
        # B3: پیش‌فرض مرتب‌سازی لیست اول = جدیدترین (تصمیم کاربر)
        "sort": "new",
        "level": 1,
    }
    await show_link_list(update.message.chat_id, context)
    return MANAGE_LIST


@admin_only
async def handle_edit_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    if not update.message:
        return MANAGE_EDIT
    chat_id = update.message.chat_id
    manage = _manage(context)

    # فاز ۱: فوروارد پیام/فایل اول و آخر کانال — فقط در انتظار «محدوده
    # پیام کانال» (افزودن کیفیت یا ویرایش محدوده) معنا دارد.
    fwd_id = forwarded_channel_message_id(update.message)
    if fwd_id is not None:
        in_range_ctx = bool(
            context.user_data.get("aq_waiting")
        ) or context.user_data.get("edit_field") == "channel"
        if not in_range_ctx:
            await update.message.reply_text(
                "⚠️ فوروارد فقط برای ورودی «محدوده پیام کانال» است."
            )
            return MANAGE_EDIT
        step = forward_range_step(context, "manage_edit", fwd_id)
        if isinstance(step, int):
            await update.message.reply_text(
                f"📩 پیام اول کانال ثبت شد: {step}\n"
                "حالا پیام/فایل **آخر** کانال را هم فوروارد کن."
            )
            return MANAGE_EDIT
        text = step
    elif is_forwarded_message(update.message):
        await update.message.reply_text(
            "⚠️ این فوروارد از کانال نیست؛ پیام/فایل کانال را فوروارد کن "
            "یا عدد/لینک بفرست."
        )
        return MANAGE_EDIT
    else:
        if not update.message.text:
            return MANAGE_EDIT
        clear_forward_range(context, "manage_edit")
        text = update.message.text.strip()

    # --- بازه‌ای کردن قسمت‌های تکی (تنظیمات بیشترِ گروه) ---
    if context.user_data.get("merge_waiting"):
        if text.lower() == "/cancel":
            context.user_data.pop("merge_waiting", None)
            await update.message.reply_text("❌ بازه‌ای‌کردن لغو شد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        clean = normalize_digits(text).strip()
        episodes = parse_id_list(clean, allow_zero=True)
        if not episodes or len(episodes) < 2:
            await update.message.reply_text(
                "❌ محدوده معتبر نیست. مثلاً بنویس: 1-12\n"
                "دوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT
        episodes = sorted(set(episodes))

        name, season, part, _group_type, _is_cinema = more_group(manage)
        if not name:
            context.user_data.pop("merge_waiting", None)
            await update.message.reply_text("❌ ابتدا یک فصل/پارت را انتخاب کن.")
            await show_link_list(chat_id, context, manage.get("page", 0))
            return MANAGE_LIST

        res = db.merge_single_episodes(name, season, part, episodes)
        display = manage.get("display_name") or name
        label = _group_label(season, part, False)
        context.user_data.pop("merge_waiting", None)

        def _skip_reason(item: dict) -> str:
            reasons = []
            if item.get("missing"):
                reasons.append(
                    "قسمت تکیِ "
                    + "، ".join(str(e) for e in item["missing"])
                    + " پیدا نشد"
                )
            if item.get("covered"):
                reasons.append(
                    "قسمت "
                    + "، ".join(str(e) for e in item["covered"])
                    + " از قبل بازه‌ای است"
                )
            if item.get("duplicate"):
                reasons.append(
                    "قسمت "
                    + "، ".join(str(e) for e in item["duplicate"])
                    + " چند لینک تکی دارد"
                )
            if item.get("duplicate_messages"):
                reasons.append("پیام کانال تکراری دارد")
            if item.get("no_message_episodes"):
                reasons.append("لینک بدون پیام کانال دارد")
            return "؛ ".join(reasons) or "واجد شرایط نیست"

        if not res["ok"]:
            lines = [
                "❌ بازه‌ای‌کردن ممکن نیست:",
                "",
                f"🎬 {display} | {label}",
                f"📺 محدوده: {res.get('episode_range') or clean}",
                "",
            ]
            for item in res.get("skipped") or []:
                lines.append(
                    f"• {format_quality(item.get('quality') or 'نامشخص')}: "
                    f"❌ {_skip_reason(item)}"
                )
            if not res.get("skipped"):
                lines.append(
                    "در این فصل برای این محدوده لینک تکیِ کاملی پیدا نشد."
                )
            lines.append("\nهیچ تغییری نکرد.")
            new_id = await safe_edit_or_send(
                context,
                chat_id,
                "\n".join(lines),
                InlineKeyboardMarkup(
                    [[ib("◀️ بازگشت به تنظیمات بیشتر", callback_data="mg_more")]]
                ),
                manage.get("list_message_id"),
            )
            manage["list_message_id"] = new_id
            context.user_data["manage"] = manage
            await update.message.reply_text(
                "❌ بازه‌ای‌کردن ممکن نیست؛ جزئیات روی پیام پنل آمد."
            )
            return more_state(manage)

        manage["merge_episodes"] = episodes
        context.user_data["manage"] = manage
        lines = [
            "🔗 بازه‌ای کردن قسمت‌های تکی — پیش‌نمایش:",
            "",
            f"🎬 {display} | {label}",
            f"📺 محدوده: {res['episode_range']}",
            "",
        ]
        for bucket in res["buckets"]:
            bluray_note = " 🖨 بلوری" if bucket.get("bluray") else ""
            lines.append(
                f"• {format_quality(bucket.get('quality') or 'نامشخص')}{bluray_note}: "
                f"{len(bucket['sessions'])} لینک تکی ← یک لینک بازه‌ای"
            )
        for item in res.get("skipped") or []:
            lines.append(
                f"• {format_quality(item.get('quality') or 'نامشخص')}: "
                f"❌ {_skip_reason(item)} — این کیفیت دست نمی‌خورد"
            )
        lines += [
            "",
            f"جمع: {res['merged_buckets']} کیفیت بازه‌ای می‌شود و "
            f"{res['removed_links']} لینک تکی حذف می‌شود.",
            "📥 دانلودها و گزارش‌های لینک‌های تکی (جز قسمت اول) به لینک "
            "قسمت اول منتقل می‌شود.",
            "🔗 لینک فصل تغییری نمی‌کند.",
        ]
        new_id = await safe_edit_or_send(
            context,
            chat_id,
            "\n".join(lines),
            InlineKeyboardMarkup(
                [
                    [
                        ib(
                            "✅ بله، بازه‌ای کن",
                            callback_data="mg_merge_confirm",
                            style="success",
                        ),
                        ib("◀️ بازگشت", callback_data="mg_more"),
                    ]
                ]
            ),
            manage.get("list_message_id"),
        )
        manage["list_message_id"] = new_id
        context.user_data["manage"] = manage
        await update.message.reply_text("🔗 پیش‌نمایش آماده است؛ روی پیام پنل تأیید کن.")
        return more_state(manage)

    # --- ۱.۲۵: تغییر فصل/پارتِ کل گروه (تنظیمات بیشتر) ---
    if context.user_data.get("group_season_waiting"):
        if text.lower() == "/cancel":
            context.user_data.pop("group_season_waiting", None)
            await update.message.reply_text("❌ تغییر فصل لغو شد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        name, old_season, old_part, group_type, is_cinema = more_group(manage)
        if not name:
            context.user_data.pop("group_season_waiting", None)
            await update.message.reply_text("❌ ابتدا یک فصل/پارت را انتخاب کن.")
            await show_link_list(chat_id, context, manage.get("page", 0))
            return MANAGE_LIST

        new_season = normalize_digits(text).strip()
        if is_cinema and new_season in ("ندارد", "ندارد ➖", "خالی", "-"):
            new_season = ""
        if not new_season:
            await update.message.reply_text(
                "❌ فصل جدید را وارد کن (مثلاً: 2) یا «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT
        if len(new_season) > 20:
            await update.message.reply_text("❌ فصل خیلی طولانی است؛ دوباره وارد کن.")
            return MANAGE_EDIT
        if new_season == (old_season or ""):
            await update.message.reply_text(
                "این همان فصل فعلی است؛ مقدار دیگری وارد کن یا «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        res = db.rename_group_season_part(
            name, old_season, old_part, new_season=new_season
        )
        context.user_data.pop("group_season_waiting", None)
        if not res["ok"]:
            await update.message.reply_text("❌ تغییر فصل انجام نشد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        manage["season"] = res["season_num"]
        if is_cinema:
            manage["l4"] = db.get_group_links(
                name,
                res["season_num"],
                old_part,
                episode_range=None,
                anime_type=group_type,
            )
        else:
            entries = db.get_episode_entries(
                name, res["season_num"], old_part, anime_type=group_type
            )
            entries.sort(key=_episode_sort_key)
            manage["l3"] = entries
            manage["ep_page"] = 0
        context.user_data["manage"] = manage
        await update.message.reply_text(
            f"✅ فصل به «{res['season_num'] or 'ندارد'}» تغییر یافت — "
            f"{res['uploads']} لینک جابه‌جا شد.\n🔗 لینک فصل ثابت ماند."
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    if context.user_data.get("group_part_waiting"):
        if text.lower() == "/cancel":
            context.user_data.pop("group_part_waiting", None)
            await update.message.reply_text("❌ تغییر پارت لغو شد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        name, old_season, old_part, group_type, is_cinema = more_group(manage)
        if not name or is_cinema:
            context.user_data.pop("group_part_waiting", None)
            await update.message.reply_text("❌ تغییر پارت فقط برای فصل‌هاست.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        new_part = normalize_optional_text(normalize_digits(text))
        if len(new_part) > 20:
            await update.message.reply_text("❌ پارت خیلی طولانی است؛ دوباره وارد کن.")
            return MANAGE_EDIT
        if new_part == (old_part or ""):
            await update.message.reply_text(
                "این همان پارت فعلی است؛ مقدار دیگری وارد کن یا «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        res = db.rename_group_season_part(
            name, old_season, old_part, new_part=new_part
        )
        context.user_data.pop("group_part_waiting", None)
        if not res["ok"]:
            await update.message.reply_text("❌ تغییر پارت انجام نشد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        manage["part"] = res["part_num"]
        entries = db.get_episode_entries(
            name, old_season, res["part_num"], anime_type=group_type
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["ep_page"] = 0
        context.user_data["manage"] = manage
        await update.message.reply_text(
            f"✅ پارت به «{res['part_num'] or 'ندارد'}» تغییر یافت — "
            f"{res['uploads']} لینک جابه‌جا شد.\n🔗 لینک فصل ثابت ماند."
        )
        await show_more_settings(chat_id, context)
        return more_state(manage)

    # --- ۱.۲۵: ویرایش قسمت‌های بازهٔ انتخاب‌شده روی همهٔ کیفیت‌ها ---
    if context.user_data.get("group_episode_waiting"):
        if text.lower() == "/cancel":
            context.user_data.pop("group_episode_waiting", None)
            await update.message.reply_text("❌ ویرایش قسمت‌ها لغو شد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        rows = list(manage.get("l4") or [])
        if not rows:
            context.user_data.pop("group_episode_waiting", None)
            await update.message.reply_text("❌ ابتدا یک قسمت را انتخاب کن.")
            await show_link_list(chat_id, context, manage.get("page", 0))
            return MANAGE_LIST

        valid, error = validate_episode_input(text)
        free_episode = None
        if not valid:
            # R54: مثل ویرایش قسمتِ لینک‌های فرعی — کد غیرعددی مجاز است
            ref = db.get_upload_by_id(rows[0].get("session_id") or "") or {}
            if is_other_season_name(ref.get("season_num") or ""):
                from ..upload.common import is_valid_free_number

                free = " ".join(normalize_digits(text).split()).replace("٫", ".")
                if is_valid_free_number(free):
                    valid, error = True, ""
                    free_episode = free
        if not valid:
            await update.message.reply_text(
                f"❌ {error}\nدوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        normalized = (
            free_episode
            if free_episode is not None
            else normalize_id_list_text(text)
        )
        name, season, part, group_type, _is_cinema = more_group(manage)
        changed = 0
        for row in rows:
            if db.update_upload(
                row.get("session_id") or "", "episode_range", normalized
            ):
                changed += 1
        context.user_data.pop("group_episode_waiting", None)
        if not changed:
            await update.message.reply_text("❌ ویرایش قسمت‌ها انجام نشد.")
            await show_more_settings(chat_id, context)
            return more_state(manage)

        manage["episode"] = normalized
        manage["l4"] = db.get_group_links(
            name, season, part, episode_range=normalized, anime_type=group_type
        )
        entries = db.get_episode_entries(
            name, season, part, anime_type=group_type
        )
        entries.sort(key=_episode_sort_key)
        manage["l3"] = entries
        manage["ep_page"] = 0
        context.user_data["manage"] = manage
        await update.message.reply_text(
            f"✅ قسمت‌ها به «{normalized}» تغییر یافت — {changed} لینک"
        )
        await show_quality_list(chat_id, context)
        return MANAGE_QUALITIES

    # --- تغییر نام انیمه (ظاهری/واقعی) — مرحله ۵ج ---
    rename_mode = context.user_data.get("rename_waiting")
    if rename_mode:
        if text.lower() == "/cancel":
            context.user_data.pop("rename_waiting", None)
            context.user_data.pop("rename_triple", None)
            await update.message.reply_text("❌ تغییر نام لغو شد.")
            # مرحله ۵د: برگشت به همان صفحه‌ای که عملیات از آنجا شروع شد
            return await _refresh_current(chat_id, context, manage)

        valid, error = validate_anime_name(text)
        if not valid:
            await update.message.reply_text(
                f"❌ {error}\nدوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        # رفع باگ ۵د-۱: از داخل صفحهٔ فصل/فیلم فقط همین فصل درگیر می‌شود
        current_physical = manage.get("name") or ""
        if current_physical:
            members = [current_physical]
        else:
            members = list(manage.get("names") or [])

        if not members:
            context.user_data.pop("rename_waiting", None)
            context.user_data.pop("rename_triple", None)
            await update.message.reply_text("❌ نام انیمه پیدا نشد.")
            await show_link_list(chat_id, context, manage.get("page", 0))
            return MANAGE_LIST

        if rename_mode == "display":
            # R12-2: نام ظاهری در سطح عضو (نام واقعی، فصل، پارت) —
            # ادغام/جداسازی خودکار از روی برابری نام‌های ظاهری.
            triple = context.user_data.pop("rename_triple", None)
            if not triple:
                triple = (
                    manage.get("name") or "",
                    manage.get("season") or "",
                    manage.get("part") or "",
                )
            name, season, part = triple
            if not name:
                context.user_data.pop("rename_waiting", None)
                await update.message.reply_text("❌ نام انیمه پیدا نشد.")
                await show_link_list(
                    chat_id, context, manage.get("page", 0)
                )
                return MANAGE_LIST

            old_alias = db.get_display_for(name, season, part)
            if text == old_alias:
                await update.message.reply_text(
                    "نام جدید با نام ظاهری فعلی یکسان است.\n"
                    "نام دیگری وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
                )
                return MANAGE_EDIT

            group_display = manage.get("display_name") or ""
            members_now = manage.get("l2") or []
            if text == group_display and len(members_now) > 1:
                await update.message.reply_text(
                    "❌ این نام با نام ظاهری گروه فعلی یکی است —\n"
                    "برای جداسازی نام متفاوتی وارد کن "
                    "یا دکمهٔ «◀️ بازگشت» را بزن."
                )
                return MANAGE_EDIT

            # فقط برچسب سطح عضو: نام لینک‌ها و رکوردها دست نمی‌خورند
            db.set_display_for(name, season, part, text)
            context.user_data.pop("rename_waiting", None)

            before = len(members_now)
            _recalc_manage_group(manage, name, season, part)
            context.user_data["manage"] = manage
            after = len(manage.get("l2") or [])

            result = (
                "✅ نام ظاهری تغییر یافت:\n"
                f"«{old_alias}» → «{text}»\n\n"
                "🔗 نام لینک‌ها تغییری نکرد."
            )
            if after > before:
                result += (
                    f"\n🔀 حالا با {after - 1} فصل/پارت دیگر "
                    "در یک گروه است."
                )
            elif after == 1 and before > 1:
                result += "\n✂️ این فصل/پارت حالا یک انیمه جدا است."
            await update.message.reply_text(result)
            # مرحله ۵د: ماندن در همان صفحه (قسمت‌ها/کیفیت‌ها) با عنوان جدید
            return await _refresh_current(chat_id, context, manage)

        # حالت واقعی: تغییر نام لینک‌های همین فصل
        if len(members) == 1 and text == members[0]:
            await update.message.reply_text(
                "نام جدید با نام فعلی یکسان است.\n"
                "نام دیگری وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        old_display = current_physical
        uploads_count, ongoing_count = db.rename_animes(members, text)
        context.user_data.pop("rename_waiting", None)

        result = (
            "✅ نام لینک‌های همین فصل تغییر یافت:\n"
            f"«{old_display}» → «{text}»\n\n"
            f"🔗 {uploads_count} لینک تغییر نام یافت."
        )
        if ongoing_count:
            result += f"\n📺 {ongoing_count} انیمه درحال پخش هم به‌روز شد."
        await update.message.reply_text(result)

        display_map = db.get_display_map()
        new_display = display_map.get(text, text)
        manage["name"] = text
        manage["display_name"] = new_display
        manage["names"] = db.names_for_display(new_display)
        manage["l2"] = db.get_combined_groups(manage["names"])
        context.user_data["manage"] = manage
        await show_group_list(chat_id, context)
        return MANAGE_GROUPS

    if text.lower() == "/cancel":
        clear_forward_range(context)
        await update.message.reply_text("❌ ویرایش لغو شد.")
        # R12-1 (بهداشت): کلیدهای موقت در مسیر لغو هم پاک می‌شوند
        # (قبلاً فقط مسیر موفقیت آن‌ها را برمی‌داشت).
        if context.user_data.get("aq_waiting"):
            session_id = context.user_data.get(
                "add_quality_ref", {}).get("session_id")
            for key in ("aq_waiting", "aq_quality", "add_quality_ref"):
                context.user_data.pop(key, None)
            # P17 — جریان از لیست کیفیت‌ها شروع شده؛ لغو هم به همان‌جا
            # برمی‌گردد (لیست تغییری نکرده، فقط رفرش می‌شود).
            if manage.get("level") == 4:
                await show_quality_list(chat_id, context)
                return MANAGE_QUALITIES
            if session_id:
                await show_link_detail(chat_id, context, session_id)
            return MANAGE_DETAIL
        session_id = context.user_data.get("edit_session")
        for key in ("edit_session", "edit_field", "waiting_for_input"):
            context.user_data.pop(key, None)
        if session_id:
            await show_link_detail(chat_id, context, session_id)
            return MANAGE_DETAIL
        await show_link_list(
            chat_id,
            context,
            manage.get("page", 0),
        )
        return MANAGE_LIST

    if context.user_data.get("aq_waiting"):
        valid, error = validate_channel_input(text)
        if not valid:
            await update.message.reply_text(
                f"❌ {error}\nدوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        # P14: اگر دادهٔ مرحلهٔ قبل گم شده بود (جلوگیری از KeyError)
        ref = context.user_data.get("add_quality_ref")
        quality = context.user_data.get("aq_quality")
        if not ref or not quality:
            context.user_data.pop("aq_waiting", None)
            await update.message.reply_text(
                "⚠️ اطلاعات مرحلهٔ قبل در دسترس نیست. "
                "لطفاً دوباره از منوی مدیریت شروع کن."
            )
            await go_to_main_menu(context, update.message.chat_id)
            return ConversationHandler.END
        new_sid = str(uuid.uuid4())

        entry = {
            "anime_name": ref["anime_name"],
            "season_num": ref.get("season_num"),
            "part_num": ref.get("part_num"),
            "episode_range": ref["episode_range"],
            "quality": quality,
            # R22 + فاز ۱: ذخیرهٔ یکدست (لینک/فوروارد هم به بازه عددی تبدیل می‌شود)
            "channel_msg_range": normalize_channel_input(text),
            "is_ongoing": ref.get("is_ongoing", 0),
            "ongoing_anime_id": ref.get("ongoing_anime_id"),
            "anime_type": ref.get("anime_type", ""),
            "channel_chat_id": ref.get("channel_chat_id"),
            # TODO مرحله R5: کپی وضعیت پخش از لینک مرجع
            # (برای دیتابیس سفارشی بدون این خط مقدار NULL می‌شد)
            "airing_status": ref.get("airing_status"),
            "is_bluray": ref.get("is_bluray", 0),
        }

        try:
            db.save_upload(new_sid, entry, update.effective_user.id)
        except sqlite3.Error as err:
            logger.exception("ذخیره کیفیت جدید ناموفق: %s", err)
            await update.message.reply_text(Msg.SAVE_ERROR)
            return MANAGE_EDIT

        link = await build_download_link(context, new_sid)
        await update.message.reply_text(
            f"✅ کیفیت جدید با موفقیت اضافه شد!\n\n🔗 لینک:\n<code>{link}</code>",
            parse_mode="HTML",
        )

        for key in ("aq_waiting", "aq_quality", "add_quality_ref"):
            context.user_data.pop(key, None)

        # P17 — بازگشت به لیست کیفیت‌ها (l4 بازسازی می‌شود تا لینک
        # جدید دیده شود)؛ اگر به هر دلیل سطح ۴ نبود، صفحه‌ی جزئیات
        # لینک مرجع نشان داده می‌شود (رفتار قدیمی).
        manage = _manage(context)
        if manage.get("level") == 4:
            manage["l4"] = db.get_group_links(
                manage["name"],
                manage["season"],
                manage["part"],
                episode_range=None
                if manage.get("is_cinema")
                else manage.get("episode"),
                anime_type=manage.get("group_type"),
            )
            context.user_data["manage"] = manage
            await show_quality_list(chat_id, context)
            return MANAGE_QUALITIES

        await show_link_detail(chat_id, context, ref["session_id"])
        return MANAGE_DETAIL

    session_id = context.user_data.get("edit_session")
    field = context.user_data.get("edit_field")

    if not session_id or not field:
        await update.message.reply_text("❌ اطلاعات ویرایش نامعتبر است.")
        return MANAGE_LIST

    if field == "alias":
        # B1: نام ظاهری سطح *لینک* — فقط همین لینک تغییر می‌کند؛
        # بقیه لینک‌های فصل به alias فصل/نام/واقعی خودشان می‌مانند.
        link = db.get_upload_by_id(session_id)
        if not link:
            await update.message.reply_text("❌ لینک پیدا نشد.")
            return MANAGE_LIST

        valid, error = validate_anime_name(text)
        if not valid:
            await update.message.reply_text(
                f"❌ {error}\nدوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
            )
            return MANAGE_EDIT

        inherited = db.get_display_for(
            link["anime_name"],
            link.get("season_num"),
            link.get("part_num"),
        )
        own = db.get_link_display(session_id)

        if text == inherited and not own:
            await update.message.reply_text(
                "❌ این همان نام ظاهری ارثی فصل است — برای جداسازی این "
                "لینک نام متفاوتی وارد کن (یا دکمهٔ «◀️ بازگشت» را بزن)."
            )
            return MANAGE_EDIT

        if text == inherited and own:
            # وارد کردن نام ارثی وقتی alias جدا دارد = بازپیوستن به فصل
            db.clear_link_display(session_id)
            result = (
                "🔗 لینک دوباره با گروه فصل یکی شد:\n"
                f"🎭 «{inherited}»"
            )
        else:
            db.set_link_display(session_id, text)
            result = (
                "✅ نام ظاهری همین لینک تغییر یافت:\n"
                f"🎭 «{text}»\n\n"
                "✂️ در لیست اول این لینک برچسب خودش را دارد؛ اگر گروه "
                "هم‌نامی باشد پیش آن‌ها می‌رود، وگرنه یک انیمه جداست.\n"
                "🔗 بقیه لینک‌های فصل و نام واقعی دست نخوردند."
            )

        for key in ("edit_session", "edit_field", "waiting_for_input"):
            context.user_data.pop(key, None)
        await update.message.reply_text(result)
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    free_episode = None
    if field == "episode":
        valid, error = validate_episode_input(text)
        if not valid:
            # R54: ویرایش قسمتِ لینک‌های فرعی — کد غیرعددی (20.5 / 19R)
            # هم مجاز است (درخواست کاربر)؛ سریالی عادی دست‌نخورده.
            edit_link = db.get_upload_by_id(session_id)
            if is_other_season_name(
                (edit_link or {}).get("season_num") or ""
            ):
                # import تنبل — پرهیز از حلقهٔ ماژولی با پکیج آپلود
                from ..upload.common import is_valid_free_number

                free = (
                    " ".join(normalize_digits(text).split()).replace("٫", ".")
                )
                if is_valid_free_number(free):
                    valid, error = True, ""
                    free_episode = free
    elif field == "channel":
        valid, error = validate_channel_input(text)
    else:
        valid, error = True, ""

    if not valid:
        await update.message.reply_text(
            f"❌ {error}\nدوباره وارد کن یا دکمهٔ «◀️ بازگشت» را بزن."
        )
        return MANAGE_EDIT

    if field in ("channel", "episode"):
        if free_episode is not None:
            # R54: برچسب آزاد فرعی — فاصله‌های داخلی حفظ می‌شود
            text = free_episode
        elif field == "channel":
            # فاز ۱: لینک/فوروارد هم به بازهٔ عددی تبدیل می‌شود
            text = normalize_channel_input(text)
        else:
            # R22: یکدست‌سازی فهرست قسمت‌ها هنگام ذخیره
            text = normalize_id_list_text(text)
    elif field == "part":
        text = normalize_optional_text(text)
    elif field == "season":
        # R19b: تایپ «ندارد» برای *شمارهٔ سینمایی* ⇒ خالی (مثل دکمهٔ
        # «➖ شماره ندارد» و مثل پارت)؛ فصل سریالی رفتار قبلی را دارد.
        season_link = db.get_upload_by_id(session_id)
        if season_link and season_link.get("anime_type") == "سینمایی":
            text = normalize_optional_text(text)

    db_field = UPLOAD_FIELD_MAP.get(field, field)

    if db.update_upload(session_id, db_field, text):
        download_link = await build_download_link(context, session_id)
        await update.message.reply_text(
            "✅ اطلاعات با موفقیت به‌روز شد!\n\n"
            f"🔗 لینک:\n<code>{download_link}</code>",
            parse_mode="HTML",
        )
        for key in ("edit_session", "edit_field", "waiting_for_input"):
            context.user_data.pop(key, None)
        await show_link_detail(chat_id, context, session_id)
        return MANAGE_DETAIL

    await update.message.reply_text("❌ خطا در ذخیره تغییرات.")
    return MANAGE_EDIT


@admin_only
async def handle_search_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    chat_id = update.message.chat_id
    text = update.message.text.strip()
    manage = _manage(context)

    if text.lower() == "/cancel":
        await update.message.reply_text("❌ جستجو لغو شد.")
        await show_link_list(chat_id, context, manage.get("page", 0))
        return MANAGE_LIST

    manage.update({"search_term": text, "mode": "search", "page": 0})
    context.user_data["manage"] = manage
    context.user_data.pop("search_mode", None)

    # R16 «پرش مستقیم» (تصمیم کاربر): اگر جستجو دقیقاً یک نتیجهٔ
    # فصل/پارت/سینمایی یا لینک بدهد (و هیچ انیمه‌ای مستقیماً مچ نشود)،
    # همان صفحه باز می‌شود؛ وگرنه لیست سطح ۱ مثل قبل.
    hits = db.search_extra_names(text)
    scoped = [h for h in hits if h["scope"] in ("group", "link")]
    pure_l1 = db.count_anime_names(term=text, all_extras=False)
    if pure_l1 == 0 and len(scoped) == 1:
        jumped = await jump_to_extra_hit(
            update, chat_id, context, manage, scoped[0]
        )
        if jumped is not None:
            return jumped

    await update.message.reply_text(f"🔍 در حال جستجو برای '{text}'...")
    await show_link_list(chat_id, context, 0)
    return MANAGE_LIST


async def cancel_management(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    await update.message.reply_text(
        "❌ عملیات مدیریت لغو شد.",
        reply_markup=main_menu_for(update.effective_user.id),
    )
    context.user_data.pop("manage", None)
    clear_forward_range(context)
    return ConversationHandler.END
