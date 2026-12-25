"""فلوی آپلود از بخش درحال پخش."""

import asyncio
import logging
import sqlite3
import uuid
from typing import Any, Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    ALL_QUALITIES,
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
    ONGOING_UPLOAD_AIRING,
    ONGOING_UPLOAD_SELECT,
    ONGOING_UPLOAD_SINGLE_QUALITY,
    ONGOING_UPLOAD_SINGLE_RANGE,
    MSG_IDS_HINT,
    Msg,
)
from ...database import db
from ...decorators import admin_only
from ...keyboards import (
    UPLOAD_CANCEL_INLINE,
    ONGOING_CANCEL_MENU,
    ONGOING_PART_MENU,
    airing_status_keyboard,
    build_pagination_row,
    db_select_page1_keyboard,
    db_select_page2_keyboard,
    ib,
    main_menu_for,
    quality_multiselect_keyboard,
)
from ...utils import (
    is_other_season_name, season_part_text, part_word_for,  # R53
    display_other_season,  # R55
    
    format_quality,  # R52
    normalize_digits,  # R54
    register_panel_message,
    build_download_link,
    build_group_link,
    clear_forward_range,
    fmt_tehran,
    forward_range_step,
    forwarded_channel_message_id,
    get_default_channel_chat_id,
    go_to_ongoing_list,
    is_forwarded_message,
    normalize_channel_input,
    normalize_id_list_text,
    normalize_optional_text,
    safe_edit_or_send,
    total_pages,
    validate_channel_input,
    validate_episode_input,
)

from .cancel import handle_ongoing_text_cancel
from ..upload.common import (
    CANCEL_TEXT,
    MULTISELECT_PROMPT,
    PAGE1_TEXT,
    PAGE2_TEXT,
    close_question_message,
    delete_answer_message,
    episode_question_text_for,
    set_question_message,
)
from .views import show_ongoing_anime_list

# فاز ۴: اعلان قسمت جدید به دنبال‌کننده‌ها (در سرویس یونا تعریف شده)
from ...services.yuna_panel import notify_new_episode

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# آپلود قسمت جدید
# ---------------------------------------------------------------------------
async def start_ongoing_upload(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    context.user_data.pop("ongoing_upload", None)
    await show_ongoing_upload_select(update.message.chat_id, context, 0)
    return ONGOING_UPLOAD_SELECT


async def show_ongoing_upload_select(
    chat_id: int,
    context: ContextTypes.DEFAULT_TYPE,
    page: int = 0,
    message_id: Optional[int] = None,
) -> None:
    items = db.get_ongoing_animes(page=page, active_only=True)
    total = db.count_ongoing_animes(active_only=True)
    pages = total_pages(total, config.PAGE_SIZE)

    if not items:
        text = (
            "📤 آپلود قسمت جدید\n\n"
            "هنوز هیچ انیمه فعالِ درحال پخشی ثبت نشده است.\n"
            "اول از بخش مدیریت، انیمه را ثبت کن."
        )
        keyboard = [
            [ib("➕ افزودن انیمه", callback_data="og_add")],
            [ib("🏠 بازگشت", callback_data="ogup_back_menu")],
        ]
    else:
        lines = ["📤 برای آپلود قسمت جدید، انیمه را انتخاب کن:\n"]
        keyboard = []

        for idx, item in enumerate(items, start=1):
            season = item.get("season_num") or "نامشخص"
            part = item.get("part_num") or "ندارد"
            if is_other_season_name(item.get("season_num")):
                # R53: فرعی‌ها «OVA | 1» — بدون کلمهٔ «پارت»
                lines.append(
                    f"{idx}. 🎬 {item['anime_name']} | "
                    + season_part_text(
                        item.get("season_num"), item.get("part_num"))
                )
            else:
                lines.append(
                    f"{idx}. 🎬 {item['anime_name']} | فصل {season} | پارت {part}"
                )
            # ۲.۰.۱: آخرین قسمت آپلودشدهٔ همین عنوان
            last_ep = db.get_last_uploaded_episode(
                item["anime_name"], item.get("season_num"), item.get("part_num")
            )
            if last_ep:
                lines.append(f"   📺 آخرین قسمت آپلودشده: {last_ep}")
            short = item["anime_name"]
            if len(short) > 22:
                short = short[:19] + "..."
            keyboard.append(
                [
                    ib(f"{idx}. {short}", "primary", callback_data=f"ogup_sel:{item['id']}")
                ]
            )

        lines.append(f"\n📄 صفحه {page + 1} از {pages}")
        text = "\n".join(lines)

        nav = build_pagination_row(
            page,
            pages,
            f"ogup_page:{page - 1}",
            "ogup_refresh",
            f"ogup_page:{page + 1}",
        )
        if nav:
            keyboard.append(nav)

        keyboard.append(
            [
                ib("🎬 مدیریت انیمه‌ها", callback_data="ogup_manage"),
                ib("🏠 بازگشت", callback_data="ogup_back_menu"),
            ]
        )

    await safe_edit_or_send(
        context, chat_id, text, InlineKeyboardMarkup(keyboard), message_id
    )
    context.user_data["ongoing_upload_page"] = page


async def _send_ongoing_episode_question(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    upload: dict,
) -> None:
    """۲.۰: سؤال قسمت دقیقاً مثل آپلود معمولی («لغو آپلود» اینلاین)."""
    qtext = (
        f"🎬 انیمه انتخاب‌شده: {upload.get('anime_name', '')}\n\n"
        + episode_question_text_for(upload.get("season_num") or "")
    )
    sent = await context.bot.send_message(
        chat_id=user_id, text=qtext, reply_markup=UPLOAD_CANCEL_INLINE
    )
    register_panel_message(context, sent.message_id)
    set_question_message(context, sent.message_id)


async def _cancel_ongoing_upload_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """لغو با متن «لغو آپلود» (مثل فلوی معمولی) — برگشت به لیست درحال پخش."""
    context.user_data.pop("ongoing_upload", None)
    await update.message.reply_text("❌ آپلود لغو شد.")
    await go_to_ongoing_list(context, update.message.chat_id)
    return ONGOING_LIST


async def prompt_ongoing_db_or_episode(
    query: Any,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: انتخاب دیتابیس دقیقاً مثل آپلود معمولی — صفحهٔ ۱ (اصلی) با
    دکمهٔ دیتابیس‌های سفارشی و لغو؛ مثل معمولی تک‌دیتابیسی هم رد نمی‌شود."""
    upload = context.user_data.get("ongoing_upload", {})
    anime_name = upload.get("anime_name", "")
    await query.edit_message_text(
        f"🎬 انیمه انتخاب‌شده: {anime_name}\n\n" + PAGE1_TEXT,
        reply_markup=db_select_page1_keyboard(
            config.DATABASES, bool(db.get_custom_databases())
        ),
    )
    return ONGOING_UPLOAD_DB_SELECT


@admin_only
async def select_ongoing_database(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: همان هندلر دیتابیس آپلود معمولی (dbsel/dbsel_pg1/dbsel_pg2/
    dbsel_c/dbsel_cancel) ولی روی ongoing_upload و برگشت به فلوی درحال پخش."""
    query = update.callback_query
    if not query or not query.data:
        return ONGOING_UPLOAD_DB_SELECT

    data = query.data
    upload = context.user_data.setdefault("ongoing_upload", {})

    if data == "dbsel_cancel":
        # R23: اول تأیید بگیر (مثل آپلود معمولی)
        from ..upload.cancel import ask_cancel_confirm

        await ask_cancel_confirm(update, context)
        await query.answer()
        return None  # state همان DB_SELECT می‌ماند

    if data == "dbsel_pg2":
        custom_databases = db.get_custom_databases()
        if not custom_databases:
            await query.answer(
                "📭 دیتابیس سفارشی وجود ندارد.", show_alert=True
            )
            return ONGOING_UPLOAD_DB_SELECT
        await query.edit_message_text(
            PAGE2_TEXT,
            reply_markup=db_select_page2_keyboard(custom_databases),
        )
        await query.answer()
        return ONGOING_UPLOAD_DB_SELECT

    if data == "dbsel_pg1":
        await query.edit_message_text(
            f"🎬 انیمه انتخاب‌شده: {upload.get('anime_name', '')}\n\n"
            + PAGE1_TEXT,
            reply_markup=db_select_page1_keyboard(
                config.DATABASES, bool(db.get_custom_databases())
            ),
        )
        await query.answer()
        return ONGOING_UPLOAD_DB_SELECT

    if data.startswith("dbsel_c:"):
        custom_databases = db.get_custom_databases()
        try:
            idx = int(data.split(":", 1)[1])
        except ValueError:
            idx = -1
        if idx < 0 or idx >= len(custom_databases):
            await query.answer("❌ دیتابیس نامعتبر.", show_alert=True)
            return ONGOING_UPLOAD_DB_SELECT

        row = custom_databases[idx]
        upload["channel_chat_id"] = row["chat_id"]
        upload["db_name"] = row["name"]

        await query.edit_message_text(
            f"🗄️ دیتابیس انتخاب‌شده: {row['name']}"
        )
        sent = await context.bot.send_message(
            chat_id=query.from_user.id,
            text=(
                "⏳ وضعیت پخش این انیمه چیست؟\n"
                "(برای نمایش در جزئیات لینک ذخیره می‌شود)"
            ),
            reply_markup=airing_status_keyboard(),
        )
        register_panel_message(context, sent.message_id)
        await query.answer()
        return ONGOING_UPLOAD_AIRING

    # دیتابیس‌های اصلی: dbsel:<idx> — نوع برای انیمه درحال پخش همیشه سریالی
    try:
        idx = int(data.split(":", 1)[1])
    except ValueError:
        idx = -1
    if idx < 0 or idx >= len(config.DATABASES):
        await query.answer("❌ دیتابیس نامعتبر.", show_alert=True)
        return ONGOING_UPLOAD_DB_SELECT

    dbx = config.DATABASES[idx]
    upload["channel_chat_id"] = dbx["chat_id"]
    upload["db_name"] = dbx["name"]

    await query.edit_message_text(
        f"🗄️ دیتابیس انتخاب‌شده: {dbx['name']}\n"
        "🏷️ نوع انیمه (خودکار): سریالی"
    )
    await _send_ongoing_episode_question(context, query.from_user.id, upload)
    await query.answer()
    return ONGOING_UPLOAD_EPISODE


@admin_only
async def ongoing_airing_status(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: وضعیت پخش برای دیتابیس سفارشی — مثل CUSTOM_AIRING معمولی،
    بعد مستقیم سؤال قسمت (نوع انیمه برای درحال پخش همیشه سریالی است)."""
    query = update.callback_query
    if not query or not query.data:
        return ONGOING_UPLOAD_AIRING

    if query.data == "dbsel_cancel":
        from ..upload.cancel import ask_cancel_confirm

        await ask_cancel_confirm(update, context)
        await query.answer()
        return None

    if query.data == "airing:ongoing":
        value = "درحال پخش"
    elif query.data == "airing:finished":
        value = "اتمام پخش"
    else:
        return ONGOING_UPLOAD_AIRING

    upload = context.user_data.setdefault("ongoing_upload", {})
    upload["airing_status"] = value
    await query.answer()
    await query.edit_message_text(f"✅ وضعیت پخش: {value}")
    await _send_ongoing_episode_question(context, query.from_user.id, upload)
    return ONGOING_UPLOAD_EPISODE


@admin_only
async def handle_ongoing_upload_select_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query

    chat_id = query.message.chat_id
    data = query.data

    if data == "ogup_back_menu":
        await query.edit_message_text("✅ به منوی انیمه‌های درحال پخش برگشتید.")
        await go_to_ongoing_list(context, chat_id)
        await query.answer()
        return ONGOING_LIST

    if data == "ogup_manage":
        context.user_data["ongoing_manage"] = {"page": 0}
        await show_ongoing_anime_list(chat_id, context, 0)
        await query.answer()
        return ONGOING_LIST

    if data == "og_add":
        context.user_data["ongoing_new"] = {}
        await query.edit_message_text("➕ نام انیمه درحال پخش را وارد کن:")
        await query.answer()
        return ONGOING_CREATE_NAME

    if data == "ogup_refresh":
        page = context.user_data.get("ongoing_upload_page", 0)
        await show_ongoing_upload_select(chat_id, context, page, query.message.message_id)
        await query.answer()
        return ONGOING_UPLOAD_SELECT

    if data.startswith("ogup_page:"):
        page = max(0, int(data.split(":", 1)[1]))
        await show_ongoing_upload_select(chat_id, context, page, query.message.message_id)
        await query.answer()
        return ONGOING_UPLOAD_SELECT

    if data.startswith("ogup_sel:"):
        anime_id = int(data.split(":", 1)[1])
        item = db.get_ongoing_anime(anime_id)
        if not item:
            await query.answer("❌ انیمه پیدا نشد.")
            return ONGOING_UPLOAD_SELECT
        if item["status"] != "active":
            await query.answer("❌ این انیمه غیرفعال است.", show_alert=True)
            return ONGOING_UPLOAD_SELECT

        context.user_data["ongoing_upload"] = {
            "ongoing_anime_id": item["id"],
            "anime_name": item["anime_name"],
            "season_num": item.get("season_num"),
            "part_num": item.get("part_num"),
        }
        await query.answer()
        return await prompt_ongoing_db_or_episode(query, context)

    await query.answer(Msg.INVALID_COMMAND)
    return ONGOING_UPLOAD_SELECT


@admin_only
async def receive_ongoing_upload_episode(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: دریافت قسمت دقیقاً مثل receive_episode_range معمولی — سؤال
    بسته می‌شود، بعد چندانتخابی کیفیت (MULTISELECT_PROMPT)."""
    if not update.message or not update.message.text:
        return ONGOING_UPLOAD_EPISODE

    text = update.message.text.strip()
    if text == CANCEL_TEXT:
        return await _cancel_ongoing_upload_text(update, context)
    cancel_state = await handle_ongoing_text_cancel(update, context, text)
    if cancel_state is not None:
        return cancel_state

    text = normalize_digits(text)
    valid, error = validate_episode_input(text)
    upload = context.user_data.get("ongoing_upload")
    # R54: برای فرعی‌ها کد قسمت می‌تواند غیرعددی باشد (20.5 / 19R)
    free_episode = None
    if not valid and upload and is_other_season_name(
        upload.get("season_num") or ""
    ):
        # import تنبل — پرهیز از حلقهٔ ماژولی با پکیج آپلود اصلی
        from ..upload.common import is_valid_free_number

        free = " ".join(text.split()).replace("٫", ".")
        if is_valid_free_number(free):
            valid, error = True, ""
            free_episode = free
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
        return ONGOING_UPLOAD_EPISODE

    if not upload:
        await update.message.reply_text("❌ اطلاعات انیمه پیدا نشد. دوباره شروع کن.")
        await go_to_ongoing_list(context, update.message.chat_id)
        return ONGOING_LIST

    # R22: ذخیرهٔ یکدست (ارقام انگلیسی، بدون فاصله)؛ R54: برچسب آزاد
    # فرعی فاصله‌های داخلی‌اش را نگه می‌دارد.
    upload["episode_range"] = (
        free_episode
        if free_episode is not None
        else normalize_id_list_text(text)
    )
    upload["mq_selected"] = []
    upload["qualities"] = []

    # R18: سؤال قسمت بسته + پیام جواب پاک می‌شود (مثل معمولی)
    await close_question_message(context, update.message.chat_id, text)
    sent = await update.message.reply_text(
        MULTISELECT_PROMPT,
        reply_markup=quality_multiselect_keyboard(
            [], bluray=upload.get("is_bluray", 0)
        ),
    )
    register_panel_message(context, sent.message_id)
    await delete_answer_message(context, update.message)
    return ONGOING_UPLOAD_MULTI_QUALITY


@admin_only
async def ongoing_multiselect_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: چندانتخابی کیفیت دقیقاً مثل multiselect_callback معمولی
    (mqs/bluray_toggle/mqs_go/mqs_cancel) روی ongoing_upload."""
    query = update.callback_query
    if not query or not query.data:
        return ONGOING_UPLOAD_MULTI_QUALITY

    data = query.data
    upload = context.user_data.setdefault("ongoing_upload", {})

    if data == "mqs_cancel":
        # R23: اول تأیید بگیر (جلوگیری از لمس اشتباهی)
        from ..upload.cancel import ask_cancel_confirm

        await query.answer()
        await ask_cancel_confirm(update, context)
        return None  # state همان MULTI_QUALITY می‌ماند

    if data == "mqs_go":
        selected = list(upload.get("mq_selected") or [])
        if not selected:
            await query.answer(
                "❌ حداقل یک کیفیت را انتخاب کن.", show_alert=True
            )
            return ONGOING_UPLOAD_MULTI_QUALITY

        await query.answer()
        upload["mq_queue"] = list(selected)
        upload["qualities"] = []

        await query.edit_message_text(
            f"✅ کیفیت‌های انتخاب‌شده: {', '.join(selected)}"
        )
        sent = await context.bot.send_message(
            chat_id=query.from_user.id,
            text=f"📐 محدوده پیام‌های «{selected[0]}» را وارد کن. " + MSG_IDS_HINT,
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)
        return ONGOING_UPLOAD_MULTI_RANGE

    if data == "bluray_toggle":
        # B20: تاگل بلوری برای همهٔ لینک‌های این آپلود
        await query.answer()
        new_value = 0 if upload.get("is_bluray") else 1
        upload["is_bluray"] = new_value
        await query.edit_message_text(
            MULTISELECT_PROMPT,
            reply_markup=quality_multiselect_keyboard(
                list(upload.get("mq_selected") or []), bluray=new_value
            ),
        )
        return ONGOING_UPLOAD_MULTI_QUALITY

    # mqs:<index>
    await query.answer()
    try:
        idx = int(data.split(":", 1)[1])
    except ValueError:
        return ONGOING_UPLOAD_MULTI_QUALITY

    if idx < 0 or idx >= len(ALL_QUALITIES):
        return ONGOING_UPLOAD_MULTI_QUALITY

    quality = ALL_QUALITIES[idx]
    selected = list(upload.get("mq_selected") or [])
    if quality in selected:
        selected.remove(quality)
    else:
        selected.append(quality)

    upload["mq_selected"] = selected
    await query.edit_message_text(
        MULTISELECT_PROMPT,
        reply_markup=quality_multiselect_keyboard(
            selected, bluray=upload.get("is_bluray", 0)
        ),
    )
    return ONGOING_UPLOAD_MULTI_QUALITY


@admin_only
async def receive_ongoing_multi_range(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """۲.۰: محدودهٔ پیام هر کیفیت به ترتیب انتخاب — مثل
    multi_quality_channel_range معمولی (صف mq_queue + فوروارد دومرحله‌ای)."""
    if not update.message:
        return ONGOING_UPLOAD_MULTI_RANGE

    # فاز ۱: فوروارد پیام/فایل اول و آخر کانال (دومرحله‌ای)
    fwd_id = forwarded_channel_message_id(update.message)
    if fwd_id is not None:
        step = forward_range_step(context, "og_multi", fwd_id)
        if isinstance(step, int):
            await update.message.reply_text(
                f"📩 پیام اول کانال ثبت شد: {step}\n"
                "حالا پیام/فایل **آخر** کانال را هم فوروارد کن.",
                reply_markup=UPLOAD_CANCEL_INLINE,
            )
            return ONGOING_UPLOAD_MULTI_RANGE
        text = step
    elif is_forwarded_message(update.message):
        await update.message.reply_text(
            "⚠️ این فوروارد از کانال نیست؛ پیام/فایل کانال را فوروارد کن "
            "یا عدد/لینک بفرست.",
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        return ONGOING_UPLOAD_MULTI_RANGE
    else:
        if not update.message.text:
            return ONGOING_UPLOAD_MULTI_RANGE
        clear_forward_range(context, "og_multi")
        text = update.message.text.strip()
        if text == CANCEL_TEXT:
            return await _cancel_ongoing_upload_text(update, context)
        cancel_state = await handle_ongoing_text_cancel(update, context, text)
        if cancel_state is not None:
            return cancel_state
        text = normalize_digits(text)

    valid, error = validate_channel_input(text)
    if not valid:
        await update.message.reply_text(
            f"❌ {error}\nدوباره وارد کن:",
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        return ONGOING_UPLOAD_MULTI_RANGE

    upload = context.user_data.setdefault("ongoing_upload", {})
    queue = list(upload.get("mq_queue") or [])
    if not queue:
        return ONGOING_UPLOAD_MULTI_RANGE

    quality = queue.pop(0)
    upload["mq_queue"] = queue
    upload.setdefault("qualities", []).append(
        {
            "quality": quality,
            # R22 + فاز ۱: ذخیرهٔ یکدست (لینک/فوروارد هم به بازه عددی تبدیل می‌شود)
            "channel_msg_range": normalize_channel_input(text),
        }
    )

    # R18: پرامپت محدودهٔ پیام بسته می‌شود («✅ ثبت شد: …» بدون دکمه)
    await close_question_message(context, update.message.chat_id, text)

    if queue:
        sent = await update.message.reply_text(
            f"📐 محدوده پیام‌های «{queue[0]}» را وارد کن. " + MSG_IDS_HINT,
            reply_markup=UPLOAD_CANCEL_INLINE,
        )
        register_panel_message(context, sent.message_id)
        set_question_message(context, sent.message_id)
        await delete_answer_message(context, update.message)
        return ONGOING_UPLOAD_MULTI_RANGE

    await show_ongoing_upload_confirm(update.message, context)
    await delete_answer_message(context, update.message)
    return ONGOING_UPLOAD_CONFIRM


async def show_ongoing_upload_confirm(
    update_or_query: Any,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    upload = context.user_data.get("ongoing_upload", {})
    part_display = upload.get("part_num") or "ندارد"
    # R53: فرعی‌ها (OVA/ONA/Special/Spin-off) شماره دارند نه پارت
    if is_other_season_name(upload.get("season_num")):
        # R55: نمایش استاندارد («اسپین آف» قدیمی ⇒ «Spin-off»)
        season_line = (
            f"🎞️ فرعی: {display_other_season(upload.get('season_num'))}"
        )
        part_line_txt = f"🔢 شماره: {part_display}"
    else:
        season_line = f"🎞️ فصل: {upload.get('season_num') or 'نامشخص'}"
        part_line_txt = f"📦 پارت: {part_display}"
    db_line = (
        f"🗄️ دیتابیس: {upload.get('db_name')}\n" if upload.get(
            "db_name") else ""
    )

    lines = [
        "📋 خلاصه آپلود قسمت جدید:",
        f"{db_line}🎬 انیمه: {upload.get('anime_name')}",
        f"{season_line}",
        f"{part_line_txt}",
        f"📺 قسمت: {upload.get('episode_range')}",
        f"🖨 بلوری: {'✅ بله' if upload.get('is_bluray') else '❌ خیر'}",
        "",
    ]

    if upload.get("qualities"):
        lines.append("کیفیت‌ها:")
        for idx, item in enumerate(upload["qualities"], start=1):
            lines.append(
                f"{idx}. {format_quality(item['quality'])} → محدوده {item['channel_msg_range']}"  # R52
            )
    else:
        lines.append(f"📹 کیفیت: {format_quality(upload.get('quality'))}")  # R52
        lines.append(f"🔢 محدوده پیام: {upload.get('channel_msg_range')}")

    if upload.get("airing_status"):
        lines.insert(2, f"⏳ وضعیت پخش: {upload['airing_status']}")

    lines.append("\nآیا اطلاعات صحیح است؟")

    keyboard = [
        [
            ib("✅ تأیید", callback_data="confirm_save"),
            ib("❌ انصراف", callback_data="cancel_confirm"),
        ]
    ]

    text = "\n".join(lines)
    markup = InlineKeyboardMarkup(keyboard)

    if hasattr(update_or_query, "edit_message_text"):
        await update_or_query.edit_message_text(text, reply_markup=markup)
    elif hasattr(update_or_query, "reply_text"):
        await update_or_query.reply_text(text, reply_markup=markup)
    elif getattr(update_or_query, "message", None):
        await update_or_query.message.reply_text(text, reply_markup=markup)


@admin_only
async def confirm_ongoing_upload(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    await query.answer()

    if query.data == "cancel_confirm":
        context.user_data.pop("ongoing_upload", None)
        await query.edit_message_text(Msg.UPLOAD_CANCELLED_INLINE)
        await go_to_ongoing_list(context, query.message.chat_id)
        return ONGOING_LIST

    upload = context.user_data.get("ongoing_upload")
    if not upload:
        await query.edit_message_text("❌ اطلاعات آپلود پیدا نشد.")
        await go_to_ongoing_list(context, query.message.chat_id)
        return ONGOING_LIST

    admin_id = query.from_user.id
    links_text = ""

    # R26: لینک پایدار همین فصل/پارت
    group_link_text = ""
    group_url = ""
    try:
        group_link = db.get_or_create_group_link(
            upload["anime_name"],
            upload.get("season_num"),
            upload.get("part_num"),
            "سریالی",
        )
        group_url = await build_group_link(
            context, group_link["share_code"]
        )
        group_link_text = (
            f"{Msg.GROUP_LINK_TITLE}\n<code>{group_url}</code>\n\n"
        )
    except sqlite3.Error as err:
        logger.warning("ساخت لینک فصل ناموفق بود: %s", err)
    channel_chat_id = upload.get("channel_chat_id")
    if channel_chat_id is None:
        channel_chat_id = get_default_channel_chat_id()

    try:
        if upload.get("qualities"):
            for q in upload["qualities"]:
                session_id = str(uuid.uuid4())
                entry = {
                    "anime_name": upload["anime_name"],
                    "season_num": upload.get("season_num"),
                    "part_num": upload.get("part_num"),
                    "episode_range": upload["episode_range"],
                    "quality": q["quality"],
                    "channel_msg_range": q["channel_msg_range"],
                    "is_ongoing": 1,
                    "ongoing_anime_id": upload.get("ongoing_anime_id"),
                    "anime_type": "سریالی",
                    "airing_status": upload.get("airing_status"),
                    "channel_chat_id": channel_chat_id,
                    "is_bluray": 1 if upload.get("is_bluray") else 0,
                }
                db.save_upload(session_id, entry, admin_id)
                link = await build_download_link(context, session_id)
                links_text += f"🔗 {format_quality(q['quality'])}: <code>{link}</code>\n"  # R52
        else:
            session_id = str(uuid.uuid4())
            entry = {
                "anime_name": upload["anime_name"],
                "season_num": upload.get("season_num"),
                "part_num": upload.get("part_num"),
                "episode_range": upload["episode_range"],
                "quality": upload["quality"],
                "channel_msg_range": upload["channel_msg_range"],
                "is_ongoing": 1,
                "ongoing_anime_id": upload.get("ongoing_anime_id"),
                "anime_type": "سریالی",
                    "airing_status": upload.get("airing_status"),
                "channel_chat_id": channel_chat_id,
                "is_bluray": 1 if upload.get("is_bluray") else 0,
            }
            db.save_upload(session_id, entry, admin_id)
            link = await build_download_link(context, session_id)
            links_text = f"🔗 لینک: <code>{link}</code>\n"
    except sqlite3.Error as err:
        logger.exception("خطا در ذخیره آپلود درحال پخش: %s", err)
        if query.message:
            await query.message.reply_text(Msg.SAVE_ERROR)
        return ONGOING_UPLOAD_CONFIRM

    anime_name = upload["anime_name"]
    episode_range = upload["episode_range"]
    context.user_data.clear()

    await query.edit_message_text(Msg.UPLOAD_SAVED)
    await context.bot.send_message(
        chat_id=query.from_user.id,
        text=(
            "✅ قسمت جدید با موفقیت ثبت شد!\n\n"
            f"🎬 {anime_name}\n"
            f"📺 قسمت: {episode_range}\n\n"
            f"{group_link_text}"
            f"{links_text}"
        ),
        parse_mode="HTML",
    )

    # فاز ۴: اعلان قسمت جدید به دنبال‌کننده‌های همین عنوان (پس‌زبانه؛
    # پاسخ آپلود منتظر ارسال‌ها نمی‌ماند، با فاصلهٔ ۱ ثانیه بین پیام‌ها)
    ongoing_id = upload.get("ongoing_anime_id")
    if ongoing_id:
        asyncio.create_task(
            notify_new_episode(
                context.bot,
                context,
                int(ongoing_id),
                anime_name,
                episode_range,
                group_url or None,
            )
        )

    await go_to_ongoing_list(context, query.message.chat_id)
    return ONGOING_LIST


# ============================================================================
# ۲.۰: لغو فلوی آپلود قسمت درحال‌پخش — مثل آپلود معمولی اول تأیید می‌گیرد
# (cancel_prompt/cancel_yes/cancel_no به‌صورت fallback گفتگو وصل‌اند) ولی
# خروج به لیست درحال پخش است نه منوی اصلی.
# ============================================================================
@admin_only
async def ongoing_cancel_prompt(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """دکمهٔ اینلاین «لغو آپلود» فلوی درحال پخش: اول تأیید (R23)."""
    from ..upload.cancel import ask_cancel_confirm

    query = update.callback_query
    if query:
        await query.answer()
        await ask_cancel_confirm(update, context)
    return None


@admin_only
async def ongoing_cancel_yes(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """تأیید لغو: پیام تأیید به «لغو شد» تبدیل و لیست درحال پخش می‌آید."""
    query = update.callback_query
    await query.answer()
    try:
        await query.edit_message_text(Msg.UPLOAD_CANCELLED_INLINE)
    except TelegramError:
        pass
    context.user_data.pop("ongoing_upload", None)
    context.user_data.pop("cancel_confirm_mid", None)
    if query.message:
        await go_to_ongoing_list(context, query.message.chat_id)
    return ONGOING_LIST


@admin_only
async def ongoing_cancel_no(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """انصراف از لغو: فقط پیام تأیید پاک می‌شود (آپلود ادامه دارد)."""
    query = update.callback_query
    await query.answer("👍 آپلود ادامه دارد.")
    if query.message:
        try:
            await context.bot.delete_message(
                chat_id=query.message.chat_id,
                message_id=query.message.message_id,
            )
        except TelegramError:
            pass
    context.user_data.pop("cancel_confirm_mid", None)
    return None
