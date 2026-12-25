import asyncio
import logging
import re

from telegram.error import BadRequest, TelegramError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from .config import config
from .constants import (
    ANIME_NAME,
    ANIME_TYPE,
    BROADCAST_CONFIRM,
    BROADCAST_INPUT,
    CONFIRM,
    CUSTOM_AIRING,
    DB_SELECT,
    EPISODE_RANGE,
    GROUP_PANEL_EPISODES,
    GROUP_PANEL_QUALITIES,
    MANAGE_DETAIL,
    MANAGE_EDIT,
    MANAGE_EPISODES,
    MANAGE_EXTRA_TEXT,
    MANAGE_GROUPS,
    MANAGE_LIST,
    MANAGE_QUALITIES,
    MANAGE_SEARCH,
    MANAGE_STATS,
    MANAGE_SUMMARY_PHOTO,
    MANAGE_SUMMARY_PHOTO_ID,
    MANAGE_SUMMARY_TEXT,
    MOVIE_NUM,
    MULTI_QUALITY,
    MULTI_QUALITY_CHANNEL,
    ONGOING_CREATE_NAME,
    ONGOING_CREATE_PART,
    ONGOING_CREATE_SEASON,
    ONGOING_DETAIL,
    ONGOING_EDIT,
    ONGOING_LIST,
    ONGOING_SEARCH,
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
    PART_NUM,
    POST_MANAGE_DETAIL,
    POST_MANAGE_EDIT,
    POST_MANAGE_LIST,
    POST_MANAGE_SEARCH,
    POST_UPLOAD_MESSAGES,
    POST_UPLOAD_NAME,
    SEASON_NUM,
    SETTINGS_ADMIN,
    SETTINGS_CHANNEL,
    SETTINGS_DB_CHAT,
    SETTINGS_API_URL,
    SETTINGS_CAPTION_TEXT,
    SETTINGS_FEATURED_CAT,
    SETTINGS_FEATURED_NAME,
    SETTINGS_FEATURED_PART_LINK,
    SETTINGS_FEATURED_PART_TITLE,
    SETTINGS_YUNA_STICKER,
    SETTINGS_YUNA_STICKER_CAT,
    SETTINGS_YUNA_TEXT,
    SETTINGS_SUMMARY_PHOTO_CHAT,
    SETTINGS_DB_NAME,
    SETTINGS_DURATION,
    SETTINGS_PANEL,
    SETTINGS_BUTTON,
    WAIT_REPORT_DETAIL,
    WAIT_REPORT_TEXT,
    YUNA_ADMIN_PANEL,
    YUNA_BUTTON,
)
from .keyboards import quality_pattern_string
from .handlers.backup import handle_backup
from .handlers.base import (
    cancel_report_detail,
    receive_report_detail,
    report_more_cancel,
    report_more_save,
    receive_report_text,
    report_detail_prompt,
    request_more_report_info,
    recheck_callback,
    report_cancel,
    report_skip,
    start,
    start_report,
)
from .handlers.broadcast import (
    cancel_broadcast,
    confirm_broadcast,
    receive_broadcast_message,
    start_broadcast,
)
from .handlers.management import (
    cancel_management,
    handle_edit_input,
    handle_extra_text,
    handle_management_callback,
    handle_search_input,
    handle_summary_photo,
    handle_summary_photo_id,
    handle_summary_text,
    start_management,
)
from .handlers.ongoing import (
    cancel_ongoing,
    confirm_ongoing_upload,
    handle_ongoing_edit_input,
    handle_ongoing_manage_callback,
    handle_ongoing_upload_mode_callback,
    handle_ongoing_upload_select_callback,
    ongoing_multi_ask_more_callback,
    ongoing_multi_quality_callback,
    ongoing_single_quality_callback,
    ogup_bluray_mode,
    ogup_bluray_single,
    ogup_bluray_multi,
    receive_ongoing_create_name,
    receive_ongoing_create_part,
    receive_ongoing_create_season,
    receive_ongoing_multi_range,
    receive_ongoing_search,
    receive_ongoing_single_range,
    receive_ongoing_upload_episode,
    select_ongoing_database,
    start_ongoing,
)
from .handlers.posts import (
    cancel_posts,
    handle_post_manage_callback,
    preview_post,  # noqa: F401  (B4 — برای تست/صادرسازی)
    receive_post_messages,
    receive_post_name,
    receive_post_rename,
    receive_post_search,
    start_posts,
)
from .handlers.stats import handle_stats_callback, show_stats
from .handlers.upload import (
    cancel_from_inline,
    cancel_upload,
    confirm_cancel_no,
    confirm_cancel_yes,
    confirm_upload,
    movie_num_callback,
    multi_quality_channel_range,
    multiselect_callback,
    part_callback,
    receive_airing_status,
    receive_anime_name,
    receive_anime_type,
    receive_anime_type_callback,
    receive_episode_range,
    receive_movie_num,
    receive_part_num,
    receive_season_num,
    season_callback,
    select_database,
    start_upload,
)
from .handlers.settings import (
    cancel_settings,
    open_settings,
    receive_admin_input,
    receive_channel_input,
    receive_db_chat_input,
    receive_db_name_input,
    receive_api_url_input,
    receive_caption_text_input,
    receive_featured_cat,
    receive_featured_name,
    receive_featured_part_link,
    receive_featured_part_title,
    receive_yuna_sticker_input,
    receive_yuna_sticker_cat_input,
    receive_yuna_text_input,
    receive_summary_photo_chat,
    receive_duration_input,
    settings_callback,
)
from .services.group_panel import handle_group_panel_callback
from .services.yuna_admin import handle_yuna_admin_callback, show_yuna_admin
from .services.yuna_panel import (
    handle_featured_callback,
    handle_yuna_callback,
    run_proactive_batch,
    yuna_pending_text,
    yuna_trigger,
)
from .services.panels import (
    PANEL_BUTTONS_PATTERN,
    panel_gate,
    register_panels,
    stale_callback_answer,
)


logger = logging.getLogger(__name__)


def _build_upload_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^آپلود$"), start_upload),
        ],
        states={
            # صفحه ۱ (اصلی) / صفحه ۲ (سفارشی) انتخاب دیتابیس
            DB_SELECT: [
                CallbackQueryHandler(
                    select_database,
                    pattern=(
                        r"^(dbsel:\d+|dbsel_pg1|dbsel_pg2"
                        r"|dbsel_c:\d+|dbsel_cancel)$"
                    ),
                )
            ],
            # سؤال وضعیت پخش فقط برای دیتابیس‌های سفارشی (R7)
            CUSTOM_AIRING: [
                CallbackQueryHandler(
                    receive_airing_status,
                    pattern=r"^(airing:ongoing|airing:finished)$",
                )
            ],
            ANIME_TYPE: [
                # B11: دکمه‌های inline نوع انیمه
                CallbackQueryHandler(
                    receive_anime_type_callback,
                    pattern=r"^uptype:",
                ),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_anime_type),
            ],
            ANIME_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_anime_name)
            ],
            MOVIE_NUM: [
                CallbackQueryHandler(
                    movie_num_callback,
                    # R53: mdup = پاسخ «همان است یا جدا؟»
                    pattern=r"^(mn:\d+|mn:none|mdup:same|mdup:new)$"
                ),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_movie_num),
            ],
            SEASON_NUM: [
                CallbackQueryHandler(
                    season_callback,
                    # R53: sn_other مقدار فارسی («Spin-off») هم می‌گیرد
                    pattern=r"^(sn:\d+|sn:other|sn_back|sn_other:.+)$",
                ),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_season_num),
            ],
            PART_NUM: [
                CallbackQueryHandler(
                    part_callback,
                    pattern=r"^(pn:\d+|pn:none|mdup:same|mdup:new)$",
                ),
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_part_num),
            ],
            EPISODE_RANGE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, receive_episode_range)
            ],
            # چندانتخابی کیفیت + ثبت انتخاب‌ها
            MULTI_QUALITY: [
                CallbackQueryHandler(
                    multiselect_callback,
                    pattern=(
                        r"^(mqs:\d+|mqs_go|mqs_cancel"
                        r"|bluray_toggle)$"
                    ),
                )
            ],
            # پرسش محدوده پیام هر کیفیت، به ترتیب انتخاب
            MULTI_QUALITY_CHANNEL: [
                # فاز ۱: فوروارد پیام/فایل کانال قبل از متن چک می‌شود
                MessageHandler(filters.FORWARDED, multi_quality_channel_range),
                MessageHandler(filters.TEXT & ~filters.COMMAND, multi_quality_channel_range)
            ],
            CONFIRM: [
                CallbackQueryHandler(
                    confirm_upload,
                    pattern=r"^(confirm_save|next_ep|up_done"
                    r"|cancel_confirm)$",
                ),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^لغو آپلود$"), cancel_upload),
            CallbackQueryHandler(
                cancel_from_inline,
                pattern=r"^(dbsel_cancel|cancel_multi|cancel_prompt)$",
            ),
            # R23: تأیید/انصراف لغو آپلود
            CallbackQueryHandler(
                confirm_cancel_yes, pattern=r"^cancel_yes$"
            ),
            CallbackQueryHandler(
                confirm_cancel_no, pattern=r"^cancel_no$"
            ),
        ],
        allow_reentry=True,
    )


def _build_ongoing_conversation(quality_pattern: str) -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex(
                "^انیمه‌های درحال پخش$"), start_ongoing),
        ],
        states={
            ONGOING_LIST: [
                CallbackQueryHandler(handle_ongoing_manage_callback),
            ],
            ONGOING_DETAIL: [
                CallbackQueryHandler(handle_ongoing_manage_callback),
            ],
            ONGOING_SEARCH: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_search,
                ),
                CallbackQueryHandler(handle_ongoing_manage_callback),
            ],
            ONGOING_CREATE_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_create_name,
                ),
            ],
            ONGOING_CREATE_SEASON: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_create_season,
                ),
            ],
            ONGOING_CREATE_PART: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_create_part,
                ),
            ],
            ONGOING_EDIT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    handle_ongoing_edit_input,
                ),
            ],
            ONGOING_UPLOAD_SELECT: [
                CallbackQueryHandler(handle_ongoing_upload_select_callback),
            ],
            ONGOING_UPLOAD_DB_SELECT: [
                CallbackQueryHandler(
                    select_ongoing_database,
                    pattern=r"^(og_dbsel:\d+|og_dbsel_cancel)$",
                ),
            ],
            ONGOING_UPLOAD_EPISODE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_upload_episode,
                ),
            ],
            ONGOING_UPLOAD_MODE: [
                CallbackQueryHandler(
                    handle_ongoing_upload_mode_callback,
                    pattern=r"^(ogup_mode:(std3|multi|single)|ogup_cancel)$",
                ),
                CallbackQueryHandler(
                    ogup_bluray_mode,
                    pattern="^ogup_bluray$",
                ),
            ],
            ONGOING_UPLOAD_SINGLE_QUALITY: [
                CallbackQueryHandler(
                    ongoing_single_quality_callback,
                    pattern=f"^(ogup_q:({quality_pattern})|ogup_cancel)$",
                ),
                CallbackQueryHandler(
                    ogup_bluray_single,
                    pattern="^ogup_bluray$",
                ),
            ],
            ONGOING_UPLOAD_SINGLE_RANGE: [
                MessageHandler(
                    filters.FORWARDED, receive_ongoing_single_range
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_single_range,
                ),
            ],
            ONGOING_UPLOAD_MULTI_QUALITY: [
                CallbackQueryHandler(
                    ongoing_multi_quality_callback,
                    pattern=f"^(ogup_mq:({quality_pattern})|ogup_cancel)$",
                ),
                CallbackQueryHandler(
                    ogup_bluray_multi,
                    pattern="^ogup_bluray$",
                ),
            ],
            ONGOING_UPLOAD_MULTI_RANGE: [
                MessageHandler(
                    filters.FORWARDED, receive_ongoing_multi_range
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_ongoing_multi_range,
                ),
            ],
            ONGOING_UPLOAD_MULTI_ASK: [
                CallbackQueryHandler(
                    ongoing_multi_ask_more_callback,
                    pattern=r"^(ogup_add_more|ogup_finish|ogup_cancel)$",
                ),
            ],
            ONGOING_UPLOAD_CONFIRM: [
                CallbackQueryHandler(
                    confirm_ongoing_upload,
                    pattern=r"^(ogup_confirm|ogup_cancel_confirm)$",
                ),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^لغو$"), cancel_ongoing),
            MessageHandler(filters.Regex(
                "^بازگشت به منوی اصلی$"), cancel_ongoing),
            MessageHandler(filters.COMMAND, cancel_ongoing),
        ],
        allow_reentry=True,
    )


def _build_management_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex(
                "^مدیریت فایل‌ها$"), start_management),
        ],
        states={
            # سطح ۱ اسامی + سطح ۵ جزئیات + ویرایش/جستجو (R5)
            MANAGE_LIST: [
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_DETAIL: [
                CallbackQueryHandler(handle_management_callback),
            ],
            # سطوح ۲-۴ سلسله‌مراتب (مرحله ۴ — R5)
            MANAGE_GROUPS: [
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_EPISODES: [
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_QUALITIES: [
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_EDIT: [
                MessageHandler(filters.FORWARDED, handle_edit_input),
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               handle_edit_input),
                # رفع باگ ۵د-۲: دکمه‌ها در حالت انتظار تایپ هم بی‌پاسخ نمانند
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_SEARCH: [
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               handle_search_input),
                # رفع باگ ۵د-۲: دکمه‌ها در حالت انتظار جستجو هم بی‌پاسخ نمانند
                CallbackQueryHandler(handle_management_callback),
            ],
            # R9: زنجیره «افزودن قسمت جدید» — بازاستفاده از هندلرهای آپلود
            EPISODE_RANGE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               receive_episode_range),
            ],
            MULTI_QUALITY: [
                CallbackQueryHandler(
                    multiselect_callback,
                    pattern=(
                        r"^(mqs:\d+|mqs_go|mqs_cancel"
                        r"|bluray_toggle)$"
                    ),
                ),
            ],
            MULTI_QUALITY_CHANNEL: [
                MessageHandler(filters.FORWARDED, multi_quality_channel_range),
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               multi_quality_channel_range),
            ],
            CONFIRM: [
                CallbackQueryHandler(
                    confirm_upload,
                    pattern=(
                        r"^(confirm_save|next_ep|up_done"
                        r"|cancel_confirm)$"
                    ),
                ),
            ],
            # R10: انتظار متن / عکس خلاصه داستان فصل
            MANAGE_SUMMARY_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               handle_summary_text),
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_SUMMARY_PHOTO_ID: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    handle_summary_photo_id,
                ),
                CallbackQueryHandler(handle_management_callback),
            ],
            MANAGE_SUMMARY_PHOTO: [
                MessageHandler(filters.PHOTO, handle_summary_photo),
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               handle_summary_text),
                CallbackQueryHandler(handle_management_callback),
            ],
            # R16: انتظار متن «اسم(های) جستجوی اضافی» — پنل 📛 فهرست اسم‌ها
            MANAGE_EXTRA_TEXT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               handle_extra_text),
                CallbackQueryHandler(handle_management_callback),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^لغو$"), cancel_management),
            MessageHandler(filters.COMMAND, cancel_management),
            # لغو مخصوص فلوی آپلود (حالت R9)
            MessageHandler(filters.Regex("^لغو آپلود$"), cancel_upload),
            CallbackQueryHandler(
                cancel_from_inline,
                pattern=r"^(dbsel_cancel|cancel_multi|cancel_prompt)$",
            ),
            # R23: تأیید/انصراف لغو آپلود
            CallbackQueryHandler(
                confirm_cancel_yes, pattern=r"^cancel_yes$"
            ),
            CallbackQueryHandler(
                confirm_cancel_no, pattern=r"^cancel_no$"
            ),
        ],
        allow_reentry=True,
    )


def _build_stats_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^آمار$"), show_stats),
        ],
        states={
            MANAGE_STATS: [
                CallbackQueryHandler(handle_stats_callback),
            ],
        },
        fallbacks=[
            MessageHandler(filters.COMMAND, lambda u,
                           c: ConversationHandler.END),
        ],
        allow_reentry=True,
    )


def _build_broadcast_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^📢 پیام همگانی$"), start_broadcast),
        ],
        states={
            BROADCAST_INPUT: [
                MessageHandler(
                    filters.ALL & ~filters.COMMAND,
                    receive_broadcast_message,
                ),
            ],
            BROADCAST_CONFIRM: [
                CallbackQueryHandler(
                    confirm_broadcast,
                    pattern=r"^(bc_confirm|bc_cancel)$",
                ),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^لغو$"), cancel_broadcast),
            MessageHandler(filters.COMMAND, cancel_broadcast),
        ],
        allow_reentry=True,
    )


def _build_post_conversation() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[
            MessageHandler(filters.Regex("^📝 پست‌ها$"), start_posts),
        ],
        states={
            POST_UPLOAD_NAME: [
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               receive_post_name),
            ],
            POST_UPLOAD_MESSAGES: [
                MessageHandler(filters.ALL & ~filters.COMMAND,
                               receive_post_messages),
            ],
            POST_MANAGE_LIST: [
                CallbackQueryHandler(handle_post_manage_callback),
            ],
            POST_MANAGE_DETAIL: [
                CallbackQueryHandler(handle_post_manage_callback),
            ],
            POST_MANAGE_EDIT: [
                # B4: انتظار متن «نام جدید پست»
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               receive_post_rename),
            ],
            POST_MANAGE_SEARCH: [
                # فاز ۱: انتظار متن جست‌وجوی نام پست
                MessageHandler(filters.TEXT & ~filters.COMMAND,
                               receive_post_search),
                CallbackQueryHandler(handle_post_manage_callback),
            ],
        },
        fallbacks=[
            MessageHandler(filters.Regex("^لغو$"), cancel_posts),
            MessageHandler(filters.Regex(
                "^بازگشت به منوی اصلی$"), cancel_posts),
            MessageHandler(filters.COMMAND, cancel_posts),
        ],
        allow_reentry=True,
    )


def _build_settings_conversation() -> ConversationHandler:
    """R2 — پنل تنظیمات (فقط مالک): callbackهای st:* در همه stateها."""

    def _st_callback() -> CallbackQueryHandler:
        return CallbackQueryHandler(
            settings_callback,
            pattern=r"^st:",
        )

    return ConversationHandler(
        entry_points=[
            MessageHandler(
                filters.Regex(f"^{re.escape(SETTINGS_BUTTON)}$"),
                open_settings,
            ),
        ],
        states={
            SETTINGS_PANEL: [
                _st_callback(),
            ],
            SETTINGS_ADMIN: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_admin_input,
                ),
                _st_callback(),
            ],
            SETTINGS_CHANNEL: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_channel_input,
                ),
                _st_callback(),
            ],
            SETTINGS_DURATION: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_duration_input,
                ),
                _st_callback(),
            ],
            SETTINGS_DB_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_db_name_input,
                ),
                _st_callback(),
            ],
            SETTINGS_DB_CHAT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_db_chat_input,
                ),
                _st_callback(),
            ],
            # R33: کانال نگهداری عکس خلاصه‌ها
            SETTINGS_SUMMARY_PHOTO_CHAT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_summary_photo_chat,
                ),
                _st_callback(),
            ],
            # R45: آدرس عمومی API
            SETTINGS_API_URL: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_api_url_input,
                ),
                _st_callback(),
            ],
            # R55: متن کپشن سفارشی فایل‌ها
            SETTINGS_CAPTION_TEXT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_caption_text_input,
                ),
                _st_callback(),
            ],
            # ب۵: متن تازه‌ی یونا («✍️ متن‌های یونا» در تنظیمات مالک)
            SETTINGS_YUNA_TEXT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_yuna_text_input,
                ),
                _st_callback(),
            ],
            # فاز ۲: ساخت/ویرایش پک پست ویژه (اسم ← دسته ← پارت)
            SETTINGS_FEATURED_NAME: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_featured_name,
                ),
                _st_callback(),
            ],
            SETTINGS_FEATURED_CAT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_featured_cat,
                ),
                _st_callback(),
            ],
            SETTINGS_FEATURED_PART_TITLE: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_featured_part_title,
                ),
                _st_callback(),
            ],
            SETTINGS_FEATURED_PART_LINK: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_featured_part_link,
                ),
                _st_callback(),
            ],
            # ب۵: استیکر یونا (فوروارد استیکر یا متن file_id)
            # filters.Sticker یک کلاس است (check_update ندارد)؛ نمونه‌ی ALL لازم است.
            SETTINGS_YUNA_STICKER: [
                MessageHandler(
                    filters.Sticker.ALL,
                    receive_yuna_sticker_input,
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_yuna_sticker_input,
                ),
                _st_callback(),
            ],
            # ب۵+: اسم دسته‌ی تازه‌ی استیکر یونا (متن مالک)
            SETTINGS_YUNA_STICKER_CAT: [
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_yuna_sticker_cat_input,
                ),
                _st_callback(),
            ],
        },
        fallbacks=[
            MessageHandler(
                filters.Regex("^(لغو|بازگشت به منوی اصلی)$"),
                cancel_settings,
            ),
            MessageHandler(filters.COMMAND, cancel_settings),
        ],
        allow_reentry=True,
    )


def _build_report_detail_conversation() -> ConversationHandler:
    """R35: «✍️ توضیح دقیق‌تر» — فقط برای کاربر گزارش‌دهنده.

    جدا از مکالمهٔ گزارش خرابی است تا کلیک ادمین روی «🔎 دقیقاً مشکل
    چیه؟» با آن قاطی نشود (handler گروه -1 هم به این دست نمی‌زند).
    """
    return ConversationHandler(
        entry_points=[
            CallbackQueryHandler(
                report_detail_prompt, pattern=r"^report_more_write:\d+$"
            )
        ],
        states={
            WAIT_REPORT_DETAIL: [
                CallbackQueryHandler(
                    report_more_save, pattern=r"^report_more_save:\d+$"
                ),
                CallbackQueryHandler(
                    report_more_cancel, pattern=r"^report_more_cancel:\d+$"
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_report_detail,
                ),
            ],
        },
        fallbacks=[MessageHandler(filters.COMMAND, cancel_report_detail)],
        conversation_timeout=300,
        allow_reentry=True,
    )


def _build_report_conversation() -> ConversationHandler:
    """R8+: گزارش خرابی لینک — پس از زدن دکمه، توضیحات خواسته می‌شود.

    تایم‌اوت ۳ دقیقه: اگر کاربر متن نفرستد، حالت پاک می‌شود و
    پیام‌های بعدی او (مثل لینک جدید) گیر نمی‌کنند.
    """
    return ConversationHandler(
        entry_points=[
            CallbackQueryHandler(start_report, pattern=r"^report:")
        ],
        states={
            WAIT_REPORT_TEXT: [
                CallbackQueryHandler(
                    report_skip, pattern=r"^report_skip$"
                ),
                CallbackQueryHandler(
                    report_cancel, pattern=r"^report_cancel$"
                ),
                MessageHandler(
                    filters.TEXT & ~filters.COMMAND,
                    receive_report_text,
                ),
            ],
        },
        fallbacks=[],
        conversation_timeout=180,
    )


async def _global_error_handler(
    update: object, context: ContextTypes.DEFAULT_TYPE
) -> None:
    """P7: خطای غیرمنتظره ⇒ لاگ کامل + اطلاع خصوصی به مالک."""
    error = context.error
    # B24: query منقضیٔ callback (کلیک وسط یک کار سنگین) رویدادی گذرا و
    # بی‌خطر است — فقط لاگ؛ اطلاع «خطای غیرمنتظره» برای مالک نفرست.
    if isinstance(error, BadRequest) and (
        "query is too old" in str(error).lower()
    ):
        logger.info("callback query منقضی بود: %s", error)
        return
    logger.error("خطای غیرمنتظره", exc_info=error)
    if config.OWNER_ID:
        try:
            await context.bot.send_message(
                config.OWNER_ID,
                (
                    "⚠️ خطای غیرمنتظره در ربات:\n"
                    f"{type(error).__name__}: {error}"
                )[:4000],
            )
        except TelegramError:
            logger.warning("ارسال اطلاع خطا به مالک ممکن نشد")


def _build_yuna_admin_conversation() -> ConversationHandler:
    """فاز ب۳: بخش ادمین یونا («🌿 یونا» در منوی اصلی) — الگوی آمار."""
    return ConversationHandler(
        entry_points=[
            MessageHandler(
                filters.Regex(rf"^{re.escape(YUNA_BUTTON)}$"), show_yuna_admin
            ),
        ],
        states={
            YUNA_ADMIN_PANEL: [
                CallbackQueryHandler(
                    handle_yuna_admin_callback, pattern=r"^yadmin:"
                ),
            ],
        },
        fallbacks=[
            MessageHandler(
                filters.COMMAND,
                lambda u, c: ConversationHandler.END,
            ),
        ],
        allow_reentry=True,
    )


def _build_group_panel_conversation() -> ConversationHandler:
    """R26: پنل کاربرِ لینک فصل (کیفیت‌ها ⇄ قسمت‌ها).

    بدون fallback: `?start` بعدی به‌طور طبیعی مکالمه را جای‌گزین می‌کند و
    دکمه‌های بی‌صاحب به `stale_callback_answer` می‌رسند.
    """
    panel_cb = CallbackQueryHandler(
        handle_group_panel_callback, pattern=r"^gp_"
    )
    return ConversationHandler(
        entry_points=[panel_cb],
        states={
            GROUP_PANEL_QUALITIES: [panel_cb],
            GROUP_PANEL_EPISODES: [panel_cb],
        },
        fallbacks=[],
        allow_reentry=True,
        per_chat=False,
    )


async def _yuna_proactive_loop(bot) -> None:
    """فاز ب۵ (بند ۷ طراحی): نوبت روزانه‌ی پیام گاه‌به‌گاه یونا.

    اولین نوبت کمی بعد از استارت، بعد هر ۲۴ ساعت. سقف روزانه و
    فاصله‌ی هر کاربر داخل run_proactive_batch رعایت می‌شود؛ خطای یک
    نوبت حلقه را نمی‌کشد.
    """
    await asyncio.sleep(120)
    while True:
        try:
            await run_proactive_batch(bot)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — حلقه نباید بمیرد
            logger.warning("نوبت پیام گاه‌به‌گاه یونا خطا داد", exc_info=True)
        await asyncio.sleep(24 * 3600)


async def _post_init(application: Application) -> None:
    application.create_task(_yuna_proactive_loop(application.bot))


def build_application() -> Application:
    application = (
        Application.builder().token(config.BOT_TOKEN).post_init(_post_init).build()
    )

    quality_pattern = quality_pattern_string()

    # P16 — گیتِ پنل‌ها (group -1): با هر دکمه‌ی پنل، اول state همه‌ی
    # پنل‌های بازِ همان کاربر پاک می‌شود تا پنل مقصد تمیز باز شود و
    # catch-all پنل قبلی دکمه‌های پنل جدید را نبلعد.
    application.add_handler(
        MessageHandler(filters.Regex(PANEL_BUTTONS_PATTERN), panel_gate),
        group=-1,
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(
        CallbackQueryHandler(recheck_callback, pattern=r"^recheck:")
    )
    report_conv = _build_report_conversation()
    application.add_handler(report_conv)

    # R37: «🔎 دقیقاً مشکل چیه؟» (ادمین در آمار) **باید قبل از** مکالمهٔ
    # گزارش‌دهنده ثبت شود؛ قبلاً برعکس بود و کلیک ادمین به مکالمهٔ
    # «توضیح دقیق‌تر» می‌رسید و پیام «این دکمه برای گزارش‌دهنده…» می‌داد.
    application.add_handler(
        CallbackQueryHandler(
            request_more_report_info, pattern=r"^report_more:\d+$"
        ),
        group=0,
    )

    # R37: مکالمهٔ گزارش‌دهنده (نوشتن / ثبت / انصراف)
    application.add_handler(_build_report_detail_conversation())

    # R50: «✅ ثبت توضیح» و «❌ انصراف» حتی **بیرون** از مکالمه هم کار
    # کنند (مثلاً انصراف از همان پیام اولِ درخواست ادمین). قبلاً فقط
    # داخل state مکالمه match می‌شدند و بیرون از آن به «پنل بسته شده»
    # می‌رسیدند. ثبت‌شده بعد از مکالمه تا مسیر داخل مکالمه دست‌نخورده بماند.
    application.add_handler(
        CallbackQueryHandler(
            report_more_save, pattern=r"^report_more_save:\d+$"
        )
    )
    application.add_handler(
        CallbackQueryHandler(
            report_more_cancel, pattern=r"^report_more_cancel:\d+$"
        )
    )

    upload_conv = _build_upload_conversation()
    ongoing_conv = _build_ongoing_conversation(quality_pattern)
    management_conv = _build_management_conversation()
    stats_conv = _build_stats_conversation()
    broadcast_conv = _build_broadcast_conversation()
    post_conv = _build_post_conversation()
    settings_conv = _build_settings_conversation()

    application.add_handler(upload_conv)
    application.add_handler(ongoing_conv)
    application.add_handler(management_conv)
    application.add_handler(stats_conv)
    application.add_handler(broadcast_conv)
    application.add_handler(post_conv)
    application.add_handler(settings_conv)
    application.add_handler(_build_group_panel_conversation())
    # فاز ۲: زنجیرهٔ «✅ خوندم» پست ویژه (پیام گاه‌به‌گاه یونا)
    application.add_handler(
        CallbackQueryHandler(handle_featured_callback, pattern=r"^feat_read:")
    )

    # فاز ب۳: بخش ادمین یونا از دکمه‌ی «🌿 یونا»ی منوی اصلی باز می‌شود.
    # هندلر دومِ بیرون مکالمه برای دکمه‌ی «مشاهده درخواست» در اعلان‌های
    # درخواست تازه است (الگوی R50+)؛ وقتی مکالمه فعال است همان اولی می‌گیرد.
    yuna_admin_conv = _build_yuna_admin_conversation()
    application.add_handler(yuna_admin_conv)
    application.add_handler(
        CallbackQueryHandler(handle_yuna_admin_callback, pattern=r"^yadmin:")
    )

    application.add_handler(
        MessageHandler(filters.Regex("^💾 بک‌آپ$"), handle_backup)
    )

    # فاز ب۳: گیرنده‌ی متن پرامپت‌های معلق یونا (ثبت درخواست کاربر و
    # لینکِ انجام‌شدنِ ادمین). بعد از همه‌ی مکالمه‌ها و قبل از تریگر
    # «یونا» ثبت می‌شود؛ اگر پرامپتی معلق نباشد تریگر را واگذار می‌کند.
    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
            yuna_pending_text,
        )
    )

    # فاز ب: پنل یونا — کال‌بک‌ها اختصاصی‌اند؛ تریگر متنی «یونا» عمداً
    # بعد از همه‌ی مکالمه‌ها ثبت می‌شود تا وسط فلوهای فعال (گزارش و...)
    # متن کاربر به همان فلو برسد، نه به پنل.
    application.add_handler(
        CallbackQueryHandler(handle_yuna_callback, pattern=r"^yuna:")
    )
    application.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE,
            yuna_trigger,
        )
    )

    # P16 — پاسخ به callbackهای بی‌صاحب (دکمه‌های پنل‌های بسته‌شده).
    # باید آخرین هندلر group 0 باشد تا فقط آن‌هایی را بگیرد که هیچ
    # هندلر دیگری match نشده است.
    application.add_handler(CallbackQueryHandler(stale_callback_answer))

    # P16 — ثبت پنل‌ها برای گیتِ بالا (report هم هست: اگر وسط گزارش
    # دکمه‌ی پنلی زده شود، state گزارش هم پاک شود).
    register_panels(
        application,
        {
            "report": report_conv,
            "upload": upload_conv,
            "ongoing": ongoing_conv,
            "management": management_conv,
            "stats": stats_conv,
            "broadcast": broadcast_conv,
            "post": post_conv,
            "settings": settings_conv,
            "yuna_admin": yuna_admin_conv,
        },
    )

    # P7: هندلر سراسری خطا
    application.add_error_handler(_global_error_handler)

    return application
