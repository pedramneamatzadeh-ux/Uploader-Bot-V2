"""باز کردن پنل + dispatcher چهار بخش."""

import asyncio
import logging
import re
import threading
from typing import Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes, ConversationHandler

from ...config import config
from ...constants import (
    SETTINGS_ADMIN,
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
    SETTINGS_CHANNEL,
    SETTINGS_DB_CHAT,
    SETTINGS_DB_NAME,
    SETTINGS_DURATION,
    SETTINGS_PANEL,
    Msg,
)
from ...database import db
from ...decorators import owner_only
from ...keyboards import (
    ib,
    main_menu_for,
    settings_admins_keyboard,
    settings_channels_keyboard,
    settings_confirm_keyboard,
    settings_databases_keyboard,
    settings_duration_keyboard,
    settings_duration_menu_keyboard,
    settings_input_keyboard,
    settings_panel_keyboard,
    settings_summary_photo_keyboard,
)
from ...utils import go_to_main_menu, normalize_digits, register_panel_message

from .common import (
    DURATION_KINDS,
    _msg as _m,
    _msgs_equal,
    _api_text,
    _api_token_rows,
    _api_tokens,
    _MAX_DURATION_SECONDS,
    _admin_names,
    _admins_text,
    _channel_titles,
    _channels_text,
    ensure_channel_titles,
    _dbs_text,
    _duration_text,
    _photo_channel_titles,
    _photo_channels,
    _save_photo_channels,
    _summary_photo_chat_text,
    ensure_summary_photo_titles,
    _panel_text,
    _safe_edit,
    _show_prompt,
    _show_section,
    _store_prompt,
)

logger = logging.getLogger(__name__)


# ============================================================================
# نقطه ورود + router اصلی
# ============================================================================
@owner_only
async def open_settings(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    context.user_data.pop("st_msg", None)
    context.user_data.pop("st_chat", None)
    context.user_data.pop("st_new_db", None)

    sent = await update.message.reply_text(
        _panel_text(),
        reply_markup=settings_panel_keyboard(),
    )
    register_panel_message(context, sent.message_id)
    return SETTINGS_PANEL


@owner_only
async def settings_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    query = update.callback_query
    try:
        return await _dispatch_settings(context, query)
    finally:
        # پاسخ callback فقط یک بار؛ شاخه‌های alert خودشان زده‌اند
        try:
            await query.answer()
        except Exception:
            logger.debug(
                "answerCallbackQuery ناموفق بود", exc_info=True
            )


# ============================================================================
# R45 — دکمه‌های بخش «🔌 API» (مدیریت توکن فقط‌خواندنی)
# ============================================================================
API_MAX_TOKENS = 5


# ============================================================================
# R46 — بخش «🧾 کپشن فایل‌ها» (ارسال فایل‌های آپلود بدون کپشن)
# ============================================================================
def _caption_enabled() -> bool:
    return bool(getattr(config, "SEND_WITHOUT_CAPTION", True))


def _caption_short(text: str, limit: int = 30) -> str:
    clean = str(text or "").replace("\n", " ").strip()
    return clean if len(clean) <= limit else clean[:limit] + "…"


def _caption_text() -> str:
    """R55: صفحهٔ «🧾 کپشن فایل‌ها» — حالت + فهرست متن‌های ذخیره‌شده."""
    from ...services.captions import caption_mode_label

    captions = db.get_file_captions()
    selected_ids = set(getattr(config, "CAPTION_SELECTED_IDS", None) or [])
    fixed_id = int(getattr(config, "CAPTION_FIXED_ID", 0) or 0)
    lines = [
        _m("CAPTION_TITLE"),
        "─" * 26,
        _m("CAPTION_STATUS_FMT").format(mode=caption_mode_label()),
        "",
    ]
    if captions:
        lines.append(_m("CAPTION_LIST_TITLE").format(count=len(captions)))
        for idx, cap in enumerate(captions, 1):
            marks = ""
            if cap["id"] == fixed_id:
                marks += " 📌"
            if cap["id"] in selected_ids:
                marks += " ✅"
            lines.append(
                f"{idx}. {_caption_short(cap['text'])}{marks}"
                f" — 📥 {cap.get('uses', 0)}"
            )
    else:
        lines.append(_m("CAPTION_LIST_EMPTY"))
    lines += ["─" * 26, _m("CAPTION_VARS_NOTE"), _m("CAPTION_NOTE")]
    return "\n".join(lines)


# R55: حداکثر متنی که در کیبورد می‌آید (فهرست متن همه را نشان می‌دهد)
CAPTION_KB_MAX = 10


def _caption_keyboard() -> InlineKeyboardMarkup:
    """R55: کیبورد «🧾 کپشن فایل‌ها» — حالت‌ها + متن‌ها + پیش‌نمایش."""
    from ...services.captions import (
        MODE_CHANNEL,
        MODE_FIXED,
        MODE_NONE,
        MODE_RANDOM_ALL,
        MODE_RANDOM_SELECTED,
        effective_caption_mode,
    )

    mode = effective_caption_mode()
    captions = db.get_file_captions()
    selected_ids = set(getattr(config, "CAPTION_SELECTED_IDS", None) or [])
    fixed_id = int(getattr(config, "CAPTION_FIXED_ID", 0) or 0)

    def mode_btn(label: str, value: str):
        active = mode == value
        return ib(
            ("✅ " if active else "") + label,
            callback_data=f"st:cap_mode:{value}",
            style="success" if active else "primary",
        )

    rows = [
        [
            mode_btn(_m("CAPTION_MODE_NONE"), MODE_NONE),
            mode_btn(_m("CAPTION_MODE_CHANNEL"), MODE_CHANNEL),
        ],
        [
            mode_btn(_m("CAPTION_MODE_FIXED"), MODE_FIXED),
            mode_btn(_m("CAPTION_MODE_RANDOM_SELECTED"), MODE_RANDOM_SELECTED),
        ],
        [mode_btn(_m("CAPTION_MODE_RANDOM_ALL"), MODE_RANDOM_ALL)],
        [
            ib(
                "➕ افزودن متن کپشن",
                callback_data="st:cap_add",
                style="success",
            )
        ],
    ]

    for idx, cap in enumerate(captions[:CAPTION_KB_MAX], 1):
        cid = cap["id"]
        rows.append(
            [
                ib(
                    f"{idx}. {_caption_short(cap['text'], 18)}",
                    callback_data=f"st:cap_show:{cid}",
                    style="primary",
                )
            ]
        )
        is_fixed = cid == fixed_id
        is_selected = cid in selected_ids
        rows.append(
            [
                ib(
                    "✅ انتخاب" if is_selected else "⬜ انتخاب",
                    callback_data=f"st:cap_sel:{cid}",
                    style="success" if is_selected else "primary",
                ),
                ib(
                    "ثابت ✅" if is_fixed else "📌 ثابت",
                    callback_data=f"st:cap_fix:{cid}",
                    style="success" if is_fixed else "primary",
                ),
                ib(
                    "🗑 حذف",
                    callback_data=f"st:cap_del:{cid}",
                    style="danger",
                ),
            ]
        )

    rows.append(
        [ib("👁 پیش‌نمایش کپشن فعال", callback_data="st:cap_preview", style="primary")]
    )
    rows.append([ib("🔙 بازگشت", callback_data="st:panel")])
    return InlineKeyboardMarkup(rows)


# ============================================================================
# ب۵ — بخش «🌿 یونا» در تنظیمات مالک: پیام گاه‌به‌گاه + متن‌های چرخان یونا
# (تصمیم مالک بند ۰.۹: دسته‌بندی بر اساس موقعیت، مشاهده/حذف/افزودن؛
# متن‌های پیش‌فرض در کد می‌مانند و ویرایش مالک در settings با کلید
# yuna_texts روی آن‌ها سوار می‌شود — bot/yuna_texts.py)
# ============================================================================
def _yuna_section_text() -> str:
    from ...services.yuna_panel import PROACTIVE_DAILY_CAP, proactive_settings
    from ...yuna_stickers import list_categories, registered_categories, total_stickers
    from ...yuna_texts import TEXT_CATEGORIES, get_overrides

    settings = proactive_settings()
    overrides = get_overrides()
    sticker_total = total_stickers()
    lines = [
        "🌿 یونا — تنظیمات",
        "─" * 26,
        "💌 پیام گاه‌به‌گاه: "
        + ("روشن ✅" if settings["enabled"] else "خاموش 🔕"),
        f"⏳ فاصله هر کاربر: {settings['interval_days']} روز"
        f" • سقف روزانه: {PROACTIVE_DAILY_CAP} نفر"
        f" • امروز: {db.count_yuna_proactive_today()} پیام",
        "🎨 استیکرها (فقط پیام گاه‌به‌گاه): "
        + (
            f"{sticker_total} استیکر در {registered_categories()} دسته ثبت شده"
            if sticker_total
            else "هیچ‌کدام ثبت نشده"
        )
        + f" (از {len(list_categories())} دسته)"
        + f"\n📊 درصد ارسال استیکر: {settings['sticker_percent']}٪",
        "",
        f"✍️ متن‌ها: {len(TEXT_CATEGORIES)} دسته"
        + (
            f" • {len(overrides)} دسته ویرایش مالک فعال"
            if overrides
            else " • همه پیش‌فرض کد"
        ),
        f"📨 پست ویژه کانال: {db.count_featured_packs(active_only=True)}"
        f" پک فعال از {db.count_featured_packs()} پک",
    ]
    return "\n".join(lines)


def _yuna_section_keyboard() -> InlineKeyboardMarkup:
    from ...services.yuna_panel import (
        PROACTIVE_INTERVAL_CHOICES,
        STICKER_PERCENT_CHOICES,
        proactive_settings,
    )

    settings = proactive_settings()
    interval = settings["interval_days"]
    sticker_percent = settings["sticker_percent"]
    rows = [
        [
            ib(
                "💌 پیام گاه‌به‌گاه: روشن ✅"
                if settings["enabled"]
                else "💌 پیام گاه‌به‌گاه: خاموش 🔕",
                callback_data="st:ytoggle",
                style="success" if settings["enabled"] else "danger",
            )
        ],
        [
            ib(
                ("✅ " if interval == days else "") + f"{days} روز",
                callback_data=f"st:yinterval:{days}",
                style="success" if interval == days else "primary",
            )
            for days in PROACTIVE_INTERVAL_CHOICES
        ],
        [
            ib(
                ("✅ " if sticker_percent == pct else "") + f"{pct}٪",
                callback_data=f"st:ystk_pct:{pct}",
                style="success" if sticker_percent == pct else "primary",
            )
            for pct in STICKER_PERCENT_CHOICES
        ],
        [ib("📨 ارسال آزمایشی به من", callback_data="st:ytest", style="primary")],
    ]
    rows.append(
        [ib("🎨 استیکرهای موقعیت‌محور یونا", callback_data="st:ystk", style="primary")]
    )
    rows.append(
        [ib("✍️ دسته‌های متن‌ها", callback_data="st:ytcats", style="success")]
    )
    rows.append(
        [ib("📨 پست‌های ویژه کانال", callback_data="st:feat", style="primary")]
    )
    rows.append([ib("🔙 بازگشت", callback_data="st:panel")])
    return InlineKeyboardMarkup(rows)


# ============================================================================
# فاز ۲: پک‌های پست ویژهٔ کانال (پیشنهاد در پیام گاه‌به‌گاه یونا)
# ============================================================================
FEAT_DEFAULT_CATEGORIES = ["معرفی انیمه", "آموزشی", "اطلاع‌رسانی", "سرگرمی"]
_FEAT_PAGE_SIZE = 10


def _feat_page_count() -> int:
    return max(1, -(-db.count_featured_packs() // _FEAT_PAGE_SIZE))


def _clamp_feat_page(page) -> int:
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 0
    return min(max(page, 0), _feat_page_count() - 1)


def _clear_feat_pending(context) -> None:
    for key in ("st_feat_mode", "st_feat_title", "st_feat_pack", "st_feat_part_title"):
        context.user_data.pop(key, None)


def _feat_list_text(page: int = 0) -> str:
    page = _clamp_feat_page(page)
    total_pages = _feat_page_count()
    packs = db.list_featured_packs(page)
    lines = [
        "📨 پست‌های ویژهٔ کانال",
        "─" * 26,
        "این پک‌ها گاهی در پیام گاه‌به‌گاهِ یونا به کاربرها پیشنهاد می‌شوند.",
        f"📄 صفحه {page + 1} از {total_pages} • هر صفحه {_FEAT_PAGE_SIZE} پک",
        "",
    ]
    if not packs:
        lines.append("هنوز پکی ثبت نشده است.")
    for offset, pack in enumerate(packs):
        idx = page * _FEAT_PAGE_SIZE + offset + 1
        icon = "🟢" if pack["status"] == "active" else "🔴"
        lines.append(
            f"{idx}. {icon} {pack['title']} — 🏷 {pack['category'] or '—'}"
            f" — 📚 {pack['parts_count']} پارت"
        )
    return "\n".join(lines)


def _feat_list_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    page = _clamp_feat_page(page)
    total_pages = _feat_page_count()
    packs = db.list_featured_packs(page)
    rows = []
    for pack in packs:
        icon = "🟢" if pack["status"] == "active" else "🔴"
        short = pack["title"]
        if len(short) > 30:
            short = short[:27] + "…"
        rows.append(
            [
                ib(
                    f"{icon} {short} ({pack['parts_count']} پارت)",
                    callback_data=f"st:feat_view:{pack['id']}",
                    style="primary",
                )
            ]
        )
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib("⬅️ قبلی", callback_data=f"st:feat_page:{page - 1}",
                   style="primary")
            )
        nav.append(
            ib(f"📄 {page + 1}/{total_pages}",
               callback_data=f"st:feat_page:{page}", style="primary")
        )
        if page < total_pages - 1:
            nav.append(
                ib("بعدی ➡️", callback_data=f"st:feat_page:{page + 1}",
                   style="primary")
            )
        rows.append(nav)
    rows.append(
        [ib("➕ پک تازه", callback_data="st:feat_new", style="success")]
    )
    rows.append([ib("🔙 بازگشت به یونا", callback_data="st:yuna")])
    return InlineKeyboardMarkup(rows)


def _feat_detail_text(pack_id: int) -> str:
    pack = db.get_featured_pack(pack_id)
    if not pack:
        return "❌ پک پیدا نشد."
    parts = db.get_featured_parts(pack_id)
    status_text = "فعال ✅" if pack["status"] == "active" else "غیرفعال 🔴"
    lines = [
        "📨 جزئیات پک پست ویژه",
        "─" * 26,
        f"📛 اسم گروهی: {pack['title']}",
        f"🏷 دسته: {pack['category'] or '—'}",
        f"📊 وضعیت: {status_text}",
        f"📚 تعداد پارت: {len(parts)}",
        "",
        "پارت‌ها:",
    ]
    if not parts:
        lines.append("هنوز پارتی ندارد — با «افزودن پارت» شروع کن.")
    for part in parts:
        lines.append(f"{part['part_order']}. {part['title']}")
        lines.append(f"   {part['url']}")
    lines += [
        "",
        f"👤 ثبت‌کننده: {pack['admin_id']}",
        f"📅 تاریخ ساخت: {pack['created_at']}",
    ]
    return "\n".join(lines)


def _feat_detail_keyboard(pack_id: int) -> InlineKeyboardMarkup:
    pack = db.get_featured_pack(pack_id)
    active = bool(pack) and pack["status"] == "active"
    toggle_label = "🚫 غیرفعال کن" if active else "✅ فعال کن"
    toggle_style = "danger" if active else "success"
    return InlineKeyboardMarkup(
        [
            [
                ib(toggle_label, callback_data=f"st:feat_toggle:{pack_id}",
                   style=toggle_style),
                ib("🗑️ حذف پک", callback_data=f"st:feat_del:{pack_id}",
                   style="danger"),
            ],
            [
                ib("✏️ تغییر اسم گروهی",
                   callback_data=f"st:feat_rename:{pack_id}",
                   style="primary"),
                ib("🏷 تغییر دسته",
                   callback_data=f"st:feat_cat:{pack_id}",
                   style="primary"),
            ],
            [
                ib("➕ افزودن پارت", callback_data=f"st:feat_addpart:{pack_id}",
                   style="success")
            ],
            [ib("🔙 بازگشت به فهرست", callback_data="st:feat")],
        ]
    )


def _feat_cat_text() -> str:
    return (
        "🏷 دستهٔ پک را انتخاب کن:\n\n"
        "یکی از دسته‌های آماده را بزن یا دستهٔ تازه بساز."
    )


def _feat_cat_keyboard(back_callback: str = "st:feat") -> InlineKeyboardMarkup:
    rows = [
        [
            ib(cat, callback_data=f"st:feat_catset:{cat}", style="primary")
        ]
        for cat in FEAT_DEFAULT_CATEGORIES
    ]
    rows.append(
        [ib("✏️ دستهٔ تازه", callback_data="st:feat_catcustom",
            style="success")]
    )
    rows.append([ib("🔙 بازگشت", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)


def _feat_finish_category_db(context, category: str, admin_id) -> Optional[int]:
    """ثبت دسته و (در ساخت) ساخت پک. mode/آی‌دی پک در user_data می‌ماند
    تا فراخواننده فلو (پرسش پارت اول یا نمایش جزئیات) را ادامه دهد."""
    mode = context.user_data.get("st_feat_mode")
    if mode == "create":
        title = str(context.user_data.get("st_feat_title") or "").strip()
        if not title:
            return None
        pack_id = db.create_featured_pack(title, category, admin_id)
        context.user_data["st_feat_mode"] = "add_part"
        context.user_data["st_feat_pack"] = pack_id
        return pack_id
    pack_id = context.user_data.get("st_feat_pack")
    if pack_id:
        db.update_featured_pack(int(pack_id), category=category)
    return int(pack_id) if pack_id else None


def _yuna_stickers_text() -> str:
    from ...yuna_stickers import list_categories, total_stickers

    categories = list_categories()
    lines = [
        "🎨 استیکرهای یونا — دسته‌های موقعیت‌محور",
        "─" * 26,
        "روی هر دسته بزن تا استیکرهایش را ببینی، اضافه یا حذف کنی.",
        "ربات هر استیکر را سر جای خودش می‌فرستد (خوشامد ← سلام، پیام شب ← خواب‌آلود…).",
        f"مجموع: {total_stickers()} استیکر در {len(categories)} دسته",
        "",
    ]
    for idx, cat in enumerate(categories, 1):
        count = len(cat["file_ids"])
        mark = " ✅" if count else ""
        custom = " • دسته‌ی تو" if cat["custom"] else ""
        lines.append(f"{idx}. {cat['label']}{custom}: {count} استیکر{mark}")
    return "\n".join(lines)


def _yuna_stickers_keyboard() -> InlineKeyboardMarkup:
    from ...yuna_stickers import list_categories

    rows = []
    for cat in list_categories():
        count = len(cat["file_ids"])
        rows.append(
            [
                ib(
                    f"{cat['label']}: {count} استیکر" + (" ✅" if count else ""),
                    callback_data=f"st:ystkcat:{cat['key']}",
                    style="success" if count else "primary",
                )
            ]
        )
    rows.append(
        [ib("➕ دسته‌ی تازه", callback_data="st:ystk_newcat", style="success")]
    )
    rows.append([ib("🔙 بازگشت به یونا", callback_data="st:yuna")])
    return InlineKeyboardMarkup(rows)


def _yuna_sticker_category_text(key: str) -> str:
    from ...yuna_stickers import category_label, get_file_ids, is_custom_category

    file_ids = get_file_ids(key)
    lines = [
        f"🎨 دسته‌ی «{category_label(key)}»",
        "─" * 26,
        f"استیکرهای ثبت‌شده: {len(file_ids)}"
        + ("\n(فعلاً هیچ استیکری در این دسته نیست)" if not file_ids else ""),
    ]
    for idx, fid in enumerate(file_ids, 1):
        short = fid if len(fid) <= 18 else fid[:18] + "…"
        lines.append(f"{idx}. {short}")
    if is_custom_category(key):
        lines.append("")
        lines.append("این دسته را خودت ساختی؛ حذفش می‌کند و همه‌ی استیکرهایش می‌روند.")
    return "\n".join(lines)


def _yuna_sticker_category_keyboard(key: str) -> InlineKeyboardMarkup:
    from ...yuna_stickers import get_file_ids, is_custom_category

    file_ids = get_file_ids(key)
    rows = [
        [ib("➕ افزودن استیکر", callback_data=f"st:ystk_add:{key}", style="primary")]
    ]
    for idx in range(len(file_ids)):
        rows.append(
            [
                ib(
                    f"🗑 حذف استیکر {idx + 1}",
                    callback_data=f"st:ystk_del:{key}:{idx}",
                    style="danger",
                )
            ]
        )
    if file_ids:
        rows.append(
            [
                ib(
                    "🧹 پاک‌کردن همه‌ی این دسته",
                    callback_data=f"st:ystk_clear:{key}",
                    style="danger",
                )
            ]
        )
    if is_custom_category(key):
        rows.append(
            [
                ib(
                    "🗑 حذف این دسته",
                    callback_data=f"st:ystk_catdel:{key}",
                    style="danger",
                )
            ]
        )
    rows.append([ib("🔙 استیکرها", callback_data="st:ystk")])
    return InlineKeyboardMarkup(rows)


_YUNA_TEXT_CATS_PAGE_SIZE = 10  # صفحه‌بندی فهرست دسته‌های متن‌ها: هر صفحه ۱۰ دسته


def _yuna_categories_page_count() -> int:
    from ...yuna_texts import TEXT_CATEGORIES

    return max(1, -(-len(TEXT_CATEGORIES) // _YUNA_TEXT_CATS_PAGE_SIZE))


def _clamp_yuna_categories_page(page) -> int:
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 0
    return min(max(page, 0), _yuna_categories_page_count() - 1)


def _yuna_categories_text(page: int = 0) -> str:
    from ...yuna_texts import TEXT_CATEGORIES, get_overrides, get_pool

    page = _clamp_yuna_categories_page(page)
    total_pages = _yuna_categories_page_count()
    overrides = get_overrides()
    lines = [
        "✍️ متن‌های یونا — دسته‌ها",
        "─" * 26,
        "روی هر دسته بزن تا متن‌هایش را ببینی، حذف یا اضافه کنی."
        + (
            f" ({len(overrides)} دسته الان ویرایش مالک دارد)"
            if overrides
            else " (فعلاً همه پیش‌فرض کد است)"
        ),
        f"📄 صفحه {page + 1} از {total_pages} • هر صفحه {_YUNA_TEXT_CATS_PAGE_SIZE} دسته",
        "",
    ]
    start = page * _YUNA_TEXT_CATS_PAGE_SIZE
    visible = TEXT_CATEGORIES[start : start + _YUNA_TEXT_CATS_PAGE_SIZE]
    for offset, (key, label) in enumerate(visible):
        idx = start + offset + 1
        mark = " ✏️" if key in overrides else ""
        lines.append(f"{idx}. {label}{mark}: {len(get_pool(key))} متن")
    return "\n".join(lines)


def _yuna_categories_keyboard(page: int = 0) -> InlineKeyboardMarkup:
    from ...yuna_texts import TEXT_CATEGORIES, get_overrides, get_pool

    page = _clamp_yuna_categories_page(page)
    total_pages = _yuna_categories_page_count()
    overrides = get_overrides()
    start = page * _YUNA_TEXT_CATS_PAGE_SIZE
    visible = TEXT_CATEGORIES[start : start + _YUNA_TEXT_CATS_PAGE_SIZE]
    rows = []
    for key, label in visible:
        mark = " ✏️" if key in overrides else ""
        rows.append(
            ib(
                f"{label}{mark} ({len(get_pool(key))})",
                callback_data=f"st:ytcat:{key}",
                style="primary",
            )
        )
    keyboard = [rows[i : i + 2] for i in range(0, len(rows), 2)]
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib(
                    "⬅️ قبلی",
                    callback_data=f"st:ytcatsp:{page - 1}",
                    style="primary",
                )
            )
        nav.append(
            ib(
                f"📄 {page + 1}/{total_pages}",
                callback_data=f"st:ytcatsp:{page}",
                style="primary",
            )
        )
        if page < total_pages - 1:
            nav.append(
                ib(
                    "بعدی ➡️",
                    callback_data=f"st:ytcatsp:{page + 1}",
                    style="primary",
                )
            )
        keyboard.append(nav)
    keyboard.append([ib("🔙 بازگشت", callback_data="st:yuna")])
    return InlineKeyboardMarkup(keyboard)


def _yuna_category_text(key: str) -> str:
    from ...yuna_texts import category_label, get_pool, has_override

    pool = get_pool(key)
    lines = [
        f"✍️ {category_label(key)}",
        "─" * 26,
        "وضعیت: "
        + (
            "ویرایش مالک فعال است ✏️"
            if has_override(key)
            else "پیش‌فرض کد (هنوز ویرایش نکرده‌ای)"
        ),
        f"متن‌های فعلی ({len(pool)}):",
        "",
    ]
    shown = pool[:10]
    for idx, text in enumerate(shown, 1):
        lines.append(f"{idx}. {_caption_short(text, 140)}")
    if len(pool) > len(shown):
        lines.append(f"… و {len(pool) - len(shown)} متن دیگر")
    return "\n".join(lines)


def _yuna_category_keyboard(key: str) -> InlineKeyboardMarkup:
    from ...yuna_texts import get_pool, has_override

    pool = get_pool(key)
    rows = []
    for idx in range(min(len(pool), 10)):
        rows.append(
            [
                ib(
                    f"🗑 حذف متن {idx + 1}",
                    callback_data=f"st:ytdel:{key}:{idx}",
                    style="danger",
                )
            ]
        )
    rows.append(
        [ib("➕ افزودن متن تازه", callback_data=f"st:ytadd:{key}", style="success")]
    )
    if has_override(key):
        rows.append(
            [
                ib(
                    "↩️ بازنشانی به پیش‌فرض کد",
                    callback_data=f"st:ytreset:{key}",
                    style="primary",
                )
            ]
        )
    rows.append([ib("🔙 بازگشت به دسته‌ها", callback_data="st:ytcats")])
    return InlineKeyboardMarkup(rows)


def _api_keyboard() -> InlineKeyboardMarkup:
    """کیبورد صفحهٔ API: ساخت/لغو توکن، آدرس، تست، بازگشت."""
    rows = []
    tokens = _api_token_rows()
    if len(tokens) < API_MAX_TOKENS:
        rows.append(
            [
                ib(
                    "➕ ساخت توکن",
                    callback_data="st:api_new",
                    style="success",
                )
            ]
        )
    for token in tokens:
        label = token.get("label") or "بدون نام"
        rows.append(
            [
                ib(
                    f"🗑 لغو {label} · {token['id'][-6:]}",
                    callback_data=f"st:api_rev:{token['id']}",
                    style="primary",
                )
            ]
        )
    rows.append(
        [
            ib("🌐 تنظیم آدرس", callback_data="st:api_url"),
            ib("📡 تست اتصال", callback_data="st:api_test", style="primary"),
        ]
    )
    if tokens:
        rows.append(
            [
                ib(
                    "♻️ لغو همهٔ توکن‌ها",
                    callback_data="st:api_reset",
                    style="danger",
                )
            ]
        )
    rows.append([ib("🔙 بازگشت", callback_data="st:panel")])
    return InlineKeyboardMarkup(rows)


def _api_token_message(raw: str) -> tuple:
    """R45: پیام حاوی توکن خام + دکمهٔ حذف همان پیام (ضد لو رفتن)."""
    text = (
        f"{_m('API_TOKEN_CREATED')}\n\n"
        f"`{raw}`\n\n"
        f"{_m('API_SECRET_WARNING')}"
    )
    markup = InlineKeyboardMarkup(
        [[ib("🧹 حذف این پیام", callback_data="st:api_wipe", style="danger")]]
    )
    return text, markup


async def _start_api_server() -> tuple:
    """R45/R53: اجرای سرور API در همان پروسه — idempotent و با نگهبان.

    R53: دیگر با هر «تست» سرور جدید ساخته نمی‌شود؛ `runner.ensure_running`
    اگر /healthz پاسخ می‌دهد دست نمی‌زند، اگر نه سرور را بالا می‌آورد.
    خروجی: (موفق؟، پیام خطا، وضعیت کامل dict)
    """
    import asyncio

    def _boot():
        from ...api import runner

        result = runner.ensure_running(
            config.api_host, config.api_port, config.api_database_path
        )
        runner.start_watchdog()
        return result

    try:
        result = await asyncio.get_running_loop().run_in_executor(None, _boot)
    except ModuleNotFoundError:
        return False, "پکیج bot.api در نصب موجود نیست (زیپ ناقص/قدیمی)", {}
    except Exception as err:      # noqa: BLE001
        return False, str(err), {}

    ok = bool(result.get("healthy"))
    return ok, result.get("error") or "", result


def _probe_api(url: str) -> dict:
    """R45: تست واقعی اتصال به API (فقط GET /healthz و /v1/channels)."""
    import json as _json
    import urllib.error
    import urllib.request

    payload = {"reachable": False, "authorized": False, "channels": 0,
               "records": 0, "error": "", "code": None}
    try:
        with urllib.request.urlopen(f"{url}/healthz", timeout=3) as response:
            payload["reachable"] = response.status == 200
            payload["code"] = response.status
    except urllib.error.HTTPError as err:
        payload["reachable"] = err.code == 200
        payload["code"] = err.code
        if not payload["reachable"]:
            payload["error"] = f"/healthz → HTTP {err.code}"
            return payload
    except Exception as err:      # noqa: BLE001
        # R53: خطای شبکه ⇒ فارسی روشن (refused/timeout/DNS)
        from ...api.runner import _net_error_text

        payload["error"] = f"/healthz بی‌پاسخ — {_net_error_text(err)}"
        return payload

    # نکته: توکن خام در دیتابیس ذخیره نمی‌شود (فقط هش)، پس تست بدون توکن
    # فقط ۴۰۱ می‌گیرد. کد ۴۰۱ یعنی سرور سالم است ولی مجوز نداده؛ این خطا
    # نیست. کد ۲۰۰ یعنی سرور در همان حالتِ محافظت‌شده پاسخ داده است.
    try:
        with urllib.request.urlopen(f"{url}/v1/channels", timeout=3) as response:
            data = _json.loads(response.read().decode("utf-8"))
        payload["authorized"] = True
        payload["channels"] = int(data.get("meta", {}).get("count", 0))
        payload["records"] = sum(int(c.get("records") or 0)
                                 for c in data.get("channels", []))
    except urllib.error.HTTPError as err:
        if err.code == 401:
            payload["code"] = 401
            payload["authorized"] = False
        else:
            payload["error"] = f"/v1/channels → HTTP {err.code}"
    except Exception as err:      # noqa: BLE001
        from ...api.runner import _net_error_text

        payload["error"] = f"/v1/channels بی‌پاسخ — {_net_error_text(err)}"
    return payload


def _api_storage_for_api():
    from ...api.store import Storage

    return Storage(config.api_database_path)


DURATION_SETTING_KEYS = {
    "files": "delete_after_seconds",
    "posts": "delete_after_seconds_posts",
    "summary": "delete_after_seconds_summary",
    "panel": "delete_after_seconds_panel",
}


def _save_duration(kind: str, seconds: int) -> None:
    """R27: ذخیرهٔ زمان حذف برای هدف انتخابی (فایل/پست/پنل)."""
    db.set_setting(
        DURATION_SETTING_KEYS.get(kind, "delete_after_seconds"), seconds
    )


async def _dispatch_settings(context, query) -> int:
    data = (query.data or "").strip()
    if not data.startswith("st:"):
        return SETTINGS_PANEL
    action = data[3:]

    # --- بازگشت به پنل / بستن ---
    if action in ("panel", "refresh"):
        _store_prompt(context, query)
        await _safe_edit(
            query, _panel_text(), settings_panel_keyboard()
        )
        return SETTINGS_PANEL

    if action == "cancel":
        context.user_data.pop("st_new_db", None)
        _store_prompt(context, query)
        await _safe_edit(
            query, _panel_text(), settings_panel_keyboard()
        )
        return SETTINGS_PANEL

    if action == "back":
        context.user_data.pop("st_msg", None)
        context.user_data.pop("st_chat", None)
        context.user_data.pop("st_new_db", None)
        await _safe_edit(query, "✅ به منوی اصلی بازگشتید.", None)
        if query.message:
            await go_to_main_menu(context, query.message.chat_id)
        return ConversationHandler.END

    # --- زیرمنوها ---
    if action == "admins":
        return await _show_section(
            context, query,
            _admins_text(),
            settings_admins_keyboard(
                list(config.ADMIN_IDS or []),
                config.OWNER_ID,
                names=_admin_names(),  # R23: دو ستون آیدی/اسم
            ),
        )

    if action == "channels":
        # R23b: برای کانال‌های قدیمی، عنوان را از تلگرام می‌گیرد
        titles = await ensure_channel_titles(context)
        return await _show_section(
            context, query,
            _channels_text(),
            settings_channels_keyboard(
                list(config.REQUIRED_CHANNELS or []),
                names=titles,  # R23: دو ستون آیدی/اسم
            ),
        )

    if action == "duration":
        # R27: اول هدف (فایل/پست/پنل) انتخاب می‌شود
        return await _show_section(
            context, query,
            "⏱ کدام زمان حذف را می‌خواهی تنظیم کنی؟",
            settings_duration_menu_keyboard(),
        )

    if action == "dbs":
        return await _show_section(
            context, query,
            _dbs_text(),
            settings_databases_keyboard(db.get_custom_databases()),
        )

    # --- R33/R34: کانال‌های عکس خلاصه (چندتایی، مثل ادمین‌ها) ---
    if action == "sumphoto":
        titles = await ensure_summary_photo_titles(context)
        return await _show_section(
            context, query,
            _summary_photo_chat_text(),
            settings_summary_photo_keyboard(_photo_channels(), titles),
        )

    if action == "sumphoto_set":
        await _show_prompt(
            context, query, Msg.ADD_SUMMARY_PHOTO_CHAT_PROMPT
        )
        return SETTINGS_SUMMARY_PHOTO_CHAT

    if action.startswith("sumphoto_del_yes:"):
        raw = action.split(":", 1)[1]
        chats = _photo_channels()
        titles = await ensure_summary_photo_titles(context)
        if raw.isdigit() and int(raw) < len(chats):
            removed = chats.pop(int(raw))
            _save_photo_channels(chats)
            text = (
                f"🗑 کانال {removed} حذف شد.\n\n{_summary_photo_chat_text()}"
            )
        else:
            text = (
                "❌ کانال نامعتبر بود.\n\n" + _summary_photo_chat_text()
            )
        return await _show_section(
            context, query,
            text,
            settings_summary_photo_keyboard(_photo_channels(), titles),
        )

    if action.startswith("sumphoto_del:"):
        raw = action.split(":", 1)[1]
        chats = _photo_channels()
        if not raw.isdigit() or int(raw) >= len(chats):
            await query.answer("❌ کانال نامعتبر.", show_alert=True)
            return SETTINGS_PANEL
        titles = await ensure_summary_photo_titles(context)
        label = titles.get(str(chats[int(raw)])) or str(chats[int(raw)])
        await _safe_edit(
            query,
            f"❓ مطمئنی می‌خواهی کانال {label} از فهرست عکس خلاصه‌ها "
            "حذف شود؟\n\n(خودِ کانال و عکس‌هایش دست‌نخورده می‌مانند؛ "
            "فقط ربات دیگر از آن کپی نمی‌کند.)",
            settings_confirm_keyboard(
                f"st:sumphoto_del_yes:{raw}", "st:sumphoto"
            ),
        )
        return SETTINGS_PANEL

    # --- افزودن ادمین ---
    if action == "adm_add":
        await _show_prompt(context, query, Msg.ADD_ADMIN_PROMPT)
        return SETTINGS_ADMIN

    # --- تأیید/حذف ادمین ---
    if action.startswith("adm_del_yes:"):
        raw = action.split(":", 1)[1]
        ids = list(config.ADMIN_IDS or [])
        if raw.isdigit() and int(raw) in ids:
            ids = [item for item in ids if item != int(raw)]
            db.set_setting("admin_ids", ids)
            text = f"{Msg.ADMIN_REMOVED}\n\n{_admins_text()}"
        else:
            text = f"{Msg.ADMIN_ID_INVALID}\n\n{_admins_text()}"
        return await _show_section(
            context, query,
            text,
            settings_admins_keyboard(
                list(config.ADMIN_IDS or []),
                config.OWNER_ID,
                names=_admin_names(),  # R23: دو ستون آیدی/اسم
            ),
        )

    if action.startswith("adm_del:"):
        raw = action.split(":", 1)[1]
        if not raw.isdigit():
            await query.answer(Msg.ADMIN_ID_INVALID, show_alert=True)
            return SETTINGS_PANEL
        await _safe_edit(
            query,
            f"❓ مطمئنی می‌خواهی ادمین {raw} حذف شود؟",
            settings_confirm_keyboard(
                f"st:adm_del_yes:{raw}", "st:admins"
            ),
        )
        return SETTINGS_PANEL

    # --- افزودن کانال ---
    if action == "ch_add":
        await _show_prompt(context, query, Msg.ADD_CHANNEL_PROMPT)
        return SETTINGS_CHANNEL

    # --- تأیید/حذف کانال ---
    if action.startswith("ch_del_yes:"):
        raw = action.split(":", 1)[1]
        channels = list(config.REQUIRED_CHANNELS or [])
        if raw.isdigit() and int(raw) < len(channels):
            removed = channels.pop(int(raw))
            db.set_setting("required_channels", channels)
            text = f"{Msg.CHANNEL_REMOVED} ({removed})\n\n{_channels_text()}"
        else:
            text = f"{Msg.CHANNEL_INVALID}\n\n{_channels_text()}"
        return await _show_section(
            context, query,
            text,
            settings_channels_keyboard(
                list(config.REQUIRED_CHANNELS or []),
                names=await ensure_channel_titles(context),
            ),
        )

    if action.startswith("ch_del:"):
        raw = action.split(":", 1)[1]
        channels = list(config.REQUIRED_CHANNELS or [])
        if not raw.isdigit() or int(raw) >= len(channels):
            await query.answer(Msg.CHANNEL_INVALID, show_alert=True)
            return SETTINGS_PANEL
        label = channels[int(raw)]
        await _safe_edit(
            query,
            f"❓ مطمئنی می‌خواهی کانال {label} حذف شود؟",
            settings_confirm_keyboard(
                f"st:ch_del_yes:{raw}", "st:channels"
            ),
        )
        return SETTINGS_PANEL

    # --- مدت حذف ---
    if action.startswith("dur_menu:"):
        kind = action.split(":", 1)[1]
        if kind not in DURATION_KINDS:
            await query.answer(Msg.DURATION_INVALID, show_alert=True)
            return SETTINGS_PANEL
        return await _show_section(
            context, query,
            _duration_text(kind),
            settings_duration_keyboard(kind),
        )

    if action.startswith("dur:"):
        parts = action.split(":")
        if len(parts) != 3:
            await query.answer(Msg.DURATION_INVALID, show_alert=True)
            return SETTINGS_PANEL
        kind, raw = parts[1], parts[2]
        if (
            kind not in DURATION_KINDS
            or not raw.isdigit()
            or int(raw) < 1
            or int(raw) > _MAX_DURATION_SECONDS
        ):
            await query.answer(Msg.DURATION_INVALID, show_alert=True)
            return SETTINGS_PANEL
        _save_duration(kind, int(raw))
        text = f"{Msg.DURATION_SET}\n\n{_duration_text(kind)}"
        return await _show_section(
            context, query,
            text,
            settings_duration_keyboard(kind),
        )

    if action.startswith("dur_custom"):
        parts = action.split(":")
        kind = parts[1] if len(parts) > 1 else "files"
        if kind not in DURATION_KINDS:
            kind = "files"
        context.user_data["st_duration_kind"] = kind
        await _show_prompt(context, query, Msg.ADD_DURATION_PROMPT)
        return SETTINGS_DURATION

    # --- دیتابیس‌های سفارشی ---
    if action == "db_add":
        context.user_data.pop("st_new_db", None)
        await _show_prompt(context, query, Msg.ADD_DB_NAME_PROMPT)
        return SETTINGS_DB_NAME

    if action.startswith("db_del_yes:"):
        raw = action.split(":", 1)[1]
        target = None
        if raw.isdigit():
            target = next(
                (
                    row
                    for row in db.get_custom_databases()
                    if row["id"] == int(raw)
                ),
                None,
            )
        if target and db.delete_custom_database(target["id"]):
            text = f"{Msg.DB_REMOVED}\n\n{_dbs_text()}"
        else:
            text = f"{Msg.CHANNEL_CHECK_FAILED}\n\n{_dbs_text()}"
        return await _show_section(
            context, query,
            text,
            settings_databases_keyboard(db.get_custom_databases()),
        )

    if action.startswith("db_del:"):
        raw = action.split(":", 1)[1]
        row = None
        if raw.isdigit():
            row = next(
                (
                    item
                    for item in db.get_custom_databases()
                    if item["id"] == int(raw)
                ),
                None,
            )
        if not row:
            await query.answer(
                Msg.CHANNEL_CHECK_FAILED, show_alert=True
            )
            return SETTINGS_PANEL
        await _safe_edit(
            query,
            (
                f"❓ دیتابیس «{row['name']}» از لیست حذف شود؟\n\n"
                "فقط از لیست انتخاب حذف می‌شود؛ "
                "فایل‌های موجود در کانال پاک نمی‌شوند."
            ),
            settings_confirm_keyboard(
                f"st:db_del_yes:{raw}", "st:dbs"
            ),
        )
        return SETTINGS_PANEL

    # --- R45: بخش API (فقط خواندن) ---
    if action == "api":
        return await _show_section(context, query, _api_text(), _api_keyboard())

    if action == "caption":
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    if action == "caption_toggle":
        # R46 (سازگاری با دکمه‌های قدیمی در چت): کلید ساده ⇒ دو حالت پایه
        enabled = not _caption_enabled()
        db.set_setting("send_without_caption", enabled)
        config.SEND_WITHOUT_CAPTION = enabled
        # R55: حالت جدید هم هم‌گام می‌شود
        db.set_setting("caption_mode", "none" if enabled else "channel")
        try:
            await query.answer(
                _m("CAPTION_TOGGLED_ON") if enabled else _m("CAPTION_TOGGLED_OFF")
            )
        except TelegramError:
            pass
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    # --- R55: حالت‌ها و متن‌های کپشن سفارشی ---
    if action.startswith("cap_mode:"):
        from ...services.captions import VALID_MODES, caption_mode_label

        value = action.split(":", 1)[1]
        if value in VALID_MODES:
            db.set_setting("caption_mode", value)
        try:
            await query.answer(
                _m("CAPTION_MODE_SET_FMT").format(mode=caption_mode_label())
            )
        except TelegramError:
            pass
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    if action == "cap_add":
        if db.count_file_captions() >= db.MAX_FILE_CAPTIONS:
            try:
                await query.answer(_m("CAPTION_TEXT_LIMIT"), show_alert=True)
            except TelegramError:
                pass
            return await _show_section(
                context, query, _caption_text(), _caption_keyboard()
            )
        await _show_prompt(context, query, _m("CAPTION_ASK_TEXT"))
        return SETTINGS_CAPTION_TEXT

    if action.startswith("cap_sel:"):
        try:
            cid = int(action.split(":", 1)[1])
        except ValueError:
            cid = 0
        selected = list(getattr(config, "CAPTION_SELECTED_IDS", None) or [])
        if cid and db.get_file_caption(cid):
            if cid in selected:
                selected.remove(cid)
                toast = _m("CAPTION_SEL_OFF")
            else:
                selected.append(cid)
                toast = _m("CAPTION_SEL_ON")
            db.set_setting("caption_selected_ids", selected)
        else:
            toast = _m("CAPTION_DELETED")
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    if action.startswith("cap_fix:"):
        try:
            cid = int(action.split(":", 1)[1])
        except ValueError:
            cid = 0
        cap_row = db.get_file_caption(cid) if cid else None
        if cap_row:
            db.set_setting("caption_fixed_id", cid)
            db.set_setting("caption_mode", "fixed")
            toast = _m("CAPTION_FIXED_SET")
        else:
            toast = _m("CAPTION_DELETED")
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    if action.startswith("cap_del:"):
        try:
            cid = int(action.split(":", 1)[1])
        except ValueError:
            cid = 0
        removed = db.delete_file_caption(cid) if cid else False
        if removed:
            # از انتخاب‌شده‌ها/ثابت هم پاک شود
            selected = [
                i
                for i in (getattr(config, "CAPTION_SELECTED_IDS", None) or [])
                if i != cid
            ]
            db.set_setting("caption_selected_ids", selected)
            if int(getattr(config, "CAPTION_FIXED_ID", 0) or 0) == cid:
                db.set_setting("caption_fixed_id", 0)
            toast = _m("CAPTION_DELETED")
        else:
            toast = _m("CAPTION_DELETED")
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _caption_text(), _caption_keyboard()
        )

    if action.startswith("cap_show:"):
        try:
            cid = int(action.split(":", 1)[1])
        except ValueError:
            cid = 0
        captions = db.get_file_captions()
        cap_row = next((c for c in captions if c["id"] == cid), None)
        if cap_row:
            num = next(
                (i for i, c in enumerate(captions, 1) if c["id"] == cid), 0
            )
            toast = _m("CAPTION_SHOW_FMT").format(
                num=num, text=cap_row["text"], uses=cap_row.get("uses", 0)
            )
        else:
            toast = _m("CAPTION_DELETED")
        try:
            # show_alert تا متن کامل (بدون محدودیت toast) دیده شود
            await query.answer(toast, show_alert=True)
        except TelegramError:
            pass
        return SETTINGS_PANEL

    if action == "cap_preview":
        from ...services.captions import (
            caption_mode_label,
            effective_caption_mode,
            pick_caption,
            render_caption_text,
        )

        picked = pick_caption()
        if picked:
            sample = {
                "anime_name": "Sample Anime",
                "season_num": "1",
                "part_num": "2",
                "quality": "1080p",
                "episode_range": "1-12",
            }
            toast = _m("CAPTION_PREVIEW_FMT").format(
                text=render_caption_text(picked["text"], sample)
            )
        else:
            toast = _m("CAPTION_PREVIEW_EMPTY").format(mode=caption_mode_label())
        try:
            await query.answer(toast, show_alert=True)
        except TelegramError:
            pass
        return SETTINGS_PANEL

    # --- ب۵: بخش «🌿 یونا» (پیام گاه‌به‌گاه + متن‌های یونا + استیکر) ---
    if action == "yuna":
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action == "ytoggle":
        from ...services.yuna_panel import proactive_settings

        enabled = not proactive_settings()["enabled"]
        db.set_setting("yuna_proactive_enabled", enabled)
        try:
            await query.answer(
                "💌 پیام گاه‌به‌گاه یونا روشن شد"
                if enabled
                else "🔕 پیام گاه‌به‌گاه یونا خاموش شد"
            )
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action.startswith("yinterval:"):
        from ...services.yuna_panel import PROACTIVE_INTERVAL_CHOICES

        try:
            days = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            days = 0
        if days in PROACTIVE_INTERVAL_CHOICES:
            db.set_setting("yuna_proactive_interval_days", days)
            toast = f"⏳ فاصله هر کاربر: {days} روز"
        else:
            toast = "❌ فاصله نامعتبر بود."
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action.startswith("ystk_pct:"):
        from ...services.yuna_panel import STICKER_PERCENT_CHOICES

        try:
            pct = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pct = -1
        if pct in STICKER_PERCENT_CHOICES:
            db.set_setting("yuna_sticker_percent", pct)
            toast = f"📊 درصد ارسال استیکر پیام گاه‌به‌گاه: {pct}٪"
        else:
            toast = "❌ درصد نامعتبر بود."
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action == "ytest":
        from ...services.yuna_panel import send_yuna_tip

        sent_ok = await send_yuna_tip(
            context.bot, query.from_user.id, context=context, record=False
        )
        try:
            await query.answer(
                "📨 پیام آزمایشی فرستاده شد" if sent_ok else "❌ ارسال آزمایشی ناموفق بود",
                show_alert=not sent_ok,
            )
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action == "ystick":
        # سازگاری با دکمه‌های قدیمی: ثبت در دسته‌ی پیش‌فرض hello
        from ...yuna_stickers import DEFAULT_CATEGORY, category_label

        context.user_data["st_yuna_sticker_cat"] = DEFAULT_CATEGORY
        await _show_prompt(
            context,
            query,
            f"🎨 استیکر یونا برای دسته‌ی «{category_label(DEFAULT_CATEGORY)}» را بفرست "
            "(فوروارد کن) یا آیدی فایلش (file_id) را بنویس.\n\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_YUNA_STICKER

    if action == "ysticker_del":
        # سازگاری با دکمه‌ی قدیمی: پاک‌کردن دسته‌ی پیش‌فرض hello
        from ...yuna_stickers import DEFAULT_CATEGORY, clear_category

        clear_category(DEFAULT_CATEGORY)
        try:
            await query.answer("🗑 استیکرهای دسته‌ی سلام حذف شد.")
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_section_text(), _yuna_section_keyboard()
        )

    if action == "ystk":
        return await _show_section(
            context, query, _yuna_stickers_text(), _yuna_stickers_keyboard()
        )

    if action.startswith("ystkcat:"):
        from ...yuna_stickers import is_known_category

        key = action.split(":", 1)[1]
        if not is_known_category(key):
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return SETTINGS_PANEL
        return await _show_section(
            context,
            query,
            _yuna_sticker_category_text(key),
            _yuna_sticker_category_keyboard(key),
        )

    if action.startswith("ystk_add:"):
        from ...yuna_stickers import category_label, is_known_category

        key = action.split(":", 1)[1]
        if not is_known_category(key):
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return SETTINGS_PANEL
        context.user_data["st_yuna_sticker_cat"] = key
        await _show_prompt(
            context,
            query,
            f"🎨 استیکر یونا برای دسته‌ی «{category_label(key)}» را بفرست "
            "(فوروارد کن) یا آیدی فایلش (file_id) را بنویس.\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_YUNA_STICKER

    if action.startswith("ystk_del:"):
        from ...yuna_stickers import remove_sticker

        parts = action.split(":")
        key = parts[1] if len(parts) > 1 else ""
        try:
            idx = int(parts[2]) if len(parts) > 2 else -1
        except ValueError:
            idx = -1
        toast = (
            "🗑 استیکر حذف شد."
            if remove_sticker(key, idx)
            else "❌ این استیکر پیدا نشد."
        )
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context,
            query,
            _yuna_sticker_category_text(key),
            _yuna_sticker_category_keyboard(key),
        )

    if action.startswith("ystk_clear:"):
        from ...yuna_stickers import clear_category, is_known_category

        key = action.split(":", 1)[1]
        toast = (
            "🧹 استیکرهای این دسته پاک شد."
            if is_known_category(key) and clear_category(key)
            else "❌ این دسته پیدا نشد."
        )
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context,
            query,
            _yuna_sticker_category_text(key),
            _yuna_sticker_category_keyboard(key),
        )

    if action == "ystk_newcat":
        await _show_prompt(
            context,
            query,
            "🏷 اسم دسته‌ی تازه‌ی استیکر را بنویس (مثلاً «😴 خواب‌آلود»).\n"
            "بعد از ساخت، از صفحه‌ی دسته استیکرهایش را ثبت کن.\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_YUNA_STICKER_CAT

    if action.startswith("ystk_catdel:"):
        from ...yuna_stickers import category_label, is_custom_category

        key = action.split(":", 1)[1]
        if not is_custom_category(key):
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return SETTINGS_PANEL
        confirm_keyboard = InlineKeyboardMarkup(
            [
                [
                    ib(
                        "آره، حذفش کن",
                        callback_data=f"st:ystk_catdel_yes:{key}",
                        style="danger",
                    )
                ],
                [ib("🔙 برگردیم", callback_data=f"st:ystkcat:{key}")],
            ]
        )
        return await _show_section(
            context,
            query,
            f"🗑 دسته‌ی «{category_label(key)}» با همه‌ی استیکرهایش حذف شود؟",
            confirm_keyboard,
        )

    if action.startswith("ystk_catdel_yes:"):
        from ...yuna_stickers import delete_custom_category

        key = action.split(":", 1)[1]
        toast = (
            "🗑 دسته حذف شد."
            if delete_custom_category(key)
            else "❌ این دسته پیدا نشد."
        )
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query, _yuna_stickers_text(), _yuna_stickers_keyboard()
        )

    if action == "ytcats":
        page = _clamp_yuna_categories_page(
            context.user_data.get("st_yuna_cats_page", 0)
        )
        context.user_data["st_yuna_cats_page"] = page
        return await _show_section(
            context,
            query,
            _yuna_categories_text(page),
            _yuna_categories_keyboard(page),
        )

    if action.startswith("ytcatsp:"):
        page = _clamp_yuna_categories_page(action.split(":", 1)[1])
        context.user_data["st_yuna_cats_page"] = page
        return await _show_section(
            context,
            query,
            _yuna_categories_text(page),
            _yuna_categories_keyboard(page),
        )

    if action.startswith("ytcat:"):
        from ...yuna_texts import TEXT_CATEGORIES

        key = action.split(":", 1)[1]
        if key not in {cat_key for cat_key, _ in TEXT_CATEGORIES}:
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return SETTINGS_PANEL
        return await _show_section(
            context,
            query,
            _yuna_category_text(key),
            _yuna_category_keyboard(key),
        )

    # --- فاز ۲: پک‌های پست ویژهٔ کانال ---
    if action == "feat":
        _clear_feat_pending(context)
        return await _show_section(
            context, query, _feat_list_text(0), _feat_list_keyboard(0)
        )

    if action.startswith("feat_page:"):
        try:
            page = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            page = 0
        page = _clamp_feat_page(page)
        context.user_data["st_feat_page"] = page
        return await _show_section(
            context, query, _feat_list_text(page), _feat_list_keyboard(page)
        )

    if action == "feat_new":
        _clear_feat_pending(context)
        context.user_data["st_feat_mode"] = "create"
        await _show_prompt(
            context,
            query,
            "📨 اسم نمایشی پک تازه را بفرست:\n\n"
            "همین اسم بالای پک به کاربر نشان داده می‌شود "
            "(مثلاً «معرفی کامل Frieren»).\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_FEATURED_NAME

    if action.startswith("feat_view:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        if not db.get_featured_pack(pack_id):
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        _clear_feat_pending(context)
        return await _show_section(
            context, query,
            _feat_detail_text(pack_id), _feat_detail_keyboard(pack_id),
        )

    if action.startswith("feat_toggle:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        pack = db.get_featured_pack(pack_id)
        if not pack or not db.toggle_featured_pack(pack_id):
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        fresh = db.get_featured_pack(pack_id)
        toast = (
            "✅ پک فعال شد و در پیام‌های گاه‌به‌گاه پیشنهاد می‌شود."
            if fresh and fresh["status"] == "active"
            else "🔕 پک غیرفعال شد؛ دیگر پیشنهاد نمی‌شود."
        )
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        return await _show_section(
            context, query,
            _feat_detail_text(pack_id), _feat_detail_keyboard(pack_id),
        )

    if action.startswith("feat_rename:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        pack = db.get_featured_pack(pack_id)
        if not pack:
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        context.user_data["st_feat_mode"] = "rename"
        context.user_data["st_feat_pack"] = pack_id
        await _show_prompt(
            context,
            query,
            f"✏️ اسم گروهی فعلی: {pack['title']}\n\n"
            "اسم تازه را بفرست. برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_FEATURED_NAME

    if action.startswith("feat_cat:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        if not db.get_featured_pack(pack_id):
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        context.user_data["st_feat_mode"] = "edit_cat"
        context.user_data["st_feat_pack"] = pack_id
        return await _show_section(
            context, query, _feat_cat_text(),
            _feat_cat_keyboard(back_callback=f"st:feat_view:{pack_id}"),
        )

    if action.startswith("feat_catset:"):
        category = action.split(":", 1)[1].strip()
        mode = context.user_data.get("st_feat_mode")
        admin_id = (
            query.from_user.id
            if query and getattr(query, "from_user", None)
            else (config.OWNER_ID or 0)
        )
        pack_id = _feat_finish_category_db(context, category, admin_id)
        if not pack_id:
            return await _show_section(
                context, query, _feat_list_text(0), _feat_list_keyboard(0)
            )
        if mode == "create":
            await _show_prompt(
                context,
                query,
                "📨 اسم پارت اول را بفرست:\n\n"
                "مثلاً «پارت ۱: معرفی» یا «قسمت اول».",
            )
            return SETTINGS_FEATURED_PART_TITLE
        _clear_feat_pending(context)
        return await _show_section(
            context, query,
            _feat_detail_text(pack_id), _feat_detail_keyboard(pack_id),
        )

    if action == "feat_catcustom":
        await _show_prompt(
            context,
            query,
            "🏷 اسم دستهٔ تازه را بفرست:\n\n"
            "مثلاً «معرفی انیمه»، «آموزشی» یا هر دستهٔ دیگری.\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_FEATURED_CAT

    if action.startswith("feat_addpart:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        if not db.get_featured_pack(pack_id):
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        context.user_data["st_feat_mode"] = "add_part"
        context.user_data["st_feat_pack"] = pack_id
        await _show_prompt(
            context,
            query,
            "📨 اسم این پارت را بفرست:",
        )
        return SETTINGS_FEATURED_PART_TITLE

    if action.startswith("feat_del_yes:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        if db.delete_featured_pack(pack_id):
            try:
                await query.answer("🗑️ پک حذف شد.")
            except TelegramError:
                pass
        _clear_feat_pending(context)
        return await _show_section(
            context, query, _feat_list_text(0), _feat_list_keyboard(0)
        )

    if action.startswith("feat_del:"):
        try:
            pack_id = int(action.split(":", 1)[1])
        except (TypeError, ValueError):
            pack_id = 0
        pack = db.get_featured_pack(pack_id)
        if not pack:
            await query.answer("❌ پک پیدا نشد.", show_alert=True)
            return SETTINGS_PANEL
        return await _show_section(
            context, query,
            "🗑️ حذف پک پست ویژه؟\n\n"
            f"📛 {pack['title']} ({len(db.get_featured_parts(pack_id))} پارت)\n"
            "همهٔ پارت‌هایش هم حذف می‌شوند و دیگر پیشنهاد نخواهد شد.",
            InlineKeyboardMarkup(
                [
                    [
                        ib("✅ بله، حذف کن",
                           callback_data=f"st:feat_del_yes:{pack_id}",
                           style="danger"),
                        ib("◀️ بازگشت",
                           callback_data=f"st:feat_view:{pack_id}"),
                    ]
                ]
            ),
        )

    if action.startswith("ytadd:"):
        from ...yuna_texts import TEXT_CATEGORIES, category_label

        key = action.split(":", 1)[1]
        if key not in {cat_key for cat_key, _ in TEXT_CATEGORIES}:
            await query.answer(Msg.INVALID_COMMAND, show_alert=True)
            return SETTINGS_PANEL
        context.user_data["st_yuna_cat"] = key
        await _show_prompt(
            context,
            query,
            f"✍️ متن تازه برای دسته‌ی «{category_label(key)}» را بفرست.\n\n"
            "کوتاه بنویس (مثل بقیه‌ی متن‌های یونا).\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_YUNA_TEXT

    if action.startswith("ytdel:"):
        from ...yuna_texts import get_pool, save_category_texts

        parts = action.split(":")
        key = parts[1] if len(parts) > 1 else ""
        try:
            idx = int(parts[2]) if len(parts) > 2 else -1
        except ValueError:
            idx = -1
        pool = get_pool(key) if key else []
        if not (0 <= idx < len(pool)):
            toast = "❌ این متن پیدا نشد."
        elif len(pool) <= 1:
            toast = "⚠️ آخرین متن دسته را نمی‌توان حذف کرد."
        else:
            pool.pop(idx)
            save_category_texts(key, pool)
            toast = "🗑 متن حذف شد."
        try:
            await query.answer(toast)
        except TelegramError:
            pass
        if not pool:
            page = _clamp_yuna_categories_page(
                context.user_data.get("st_yuna_cats_page", 0)
            )
            return await _show_section(
                context,
                query,
                _yuna_categories_text(page),
                _yuna_categories_keyboard(page),
            )
        return await _show_section(
            context, query, _yuna_category_text(key), _yuna_category_keyboard(key)
        )

    if action.startswith("ytreset_yes:"):
        from ...yuna_texts import reset_category

        key = action.split(":", 1)[1]
        reset_category(key)
        try:
            await query.answer("↩️ به پیش‌فرض کد برگشت.")
        except TelegramError:
            pass
        return await _show_section(
            context,
            query,
            _yuna_category_text(key),
            _yuna_category_keyboard(key),
        )

    if action.startswith("ytreset:"):
        key = action.split(":", 1)[1]
        await _safe_edit(
            query,
            "❓ ویرایش مالک این دسته پاک شود و متن‌ها به پیش‌فرض کد برگردند؟",
            settings_confirm_keyboard(
                f"st:ytreset_yes:{key}", f"st:ytcat:{key}"
            ),
        )
        return SETTINGS_PANEL

    if action == "api_new":
        try:
            from ...api import store
        except ModuleNotFoundError:
            # R48: نسخهٔ قدیمی/ناقصِ نصب — پیام روشن به‌جای «خطای غیرمنتظره»
            return await _show_section(
                context, query, _m("API_MODULE_MISSING"), _api_keyboard()
            )

        storage = _api_storage_for_api()
        store.ensure_api_schema(db)
        active = [t for t in store.list_tokens(storage) if not t["revoked_at"]]
        if len(active) >= API_MAX_TOKENS:
            # هم آلرت کوتاه، هم توضیح در همان پیام (اگر پنل قدیمی باشد)
            await query.answer(_m("API_TOKEN_LIMIT"), show_alert=True)
            return await _show_section(
                context, query,
                f"{_m('API_TOKEN_LIMIT')}\n\n{_api_text()}",
                _api_keyboard(),
            )
        raw, info = store.create_token(storage, label="popmeta")
        text, markup = _api_token_message(raw)
        context.user_data["api_last_token_id"] = info["id"]
        _store_prompt(context, query)
        # R45: همان پیام پنل ثبت شود تا گیت پنل‌ها/حذف این پیام محرمانه را
        # به‌عنوان پیام فعال بشناسد و دکمهٔ «🔙 بازگشت» هم همان را ادیت کند.
        if query.message:
            register_panel_message(context, query.message.message_id)
        # R45: پیام توکن همیشه جای پیام پنل را می‌گیرد تا چت دو پیامه نشود؛
        # _safe_edit خودش در صورت شکست ادیت، پیام تازه می‌فرستد.
        await _safe_edit(query, text, markup)
        return SETTINGS_PANEL

    if action.startswith("api_rev:"):
        try:
            from ...api import store
        except ModuleNotFoundError:
            return await _show_section(
                context, query, _m("API_MODULE_MISSING"), _api_keyboard()
            )

        token_id = action.split(":", 1)[1]
        storage = _api_storage_for_api()
        ok = store.revoke_token(storage, token_id)
        text = _m("API_TOKEN_REVOKED" if ok else "API_TOKEN_NOT_FOUND")
        return await _show_section(
            context, query, f"{text}\n\n{_api_text()}", _api_keyboard()
        )

    if action == "api_reset":
        await _safe_edit(
            query,
            _m("API_RESET_CONFIRM"),
            settings_confirm_keyboard("st:api_reset_yes", "st:api"),
        )
        return SETTINGS_PANEL

    if action == "api_reset_yes":
        try:
            from ...api import store
        except ModuleNotFoundError:
            return await _show_section(
                context, query, _m("API_MODULE_MISSING"), _api_keyboard()
            )

        storage = _api_storage_for_api()
        count = store.revoke_all_tokens(storage)
        text = f"{_m('API_RESET_DONE')} ({count} توکن)\n\n{_api_text()}"
        return await _show_section(context, query, text, _api_keyboard())

    if action == "api_url":
        await _show_prompt(context, query, _m("API_PROMPT_URL"))
        return SETTINGS_API_URL

    if action == "api_test":
        # R53: تست دولایه — اول سرور داخلی، بعد (اگر تنظیم شده) آدرس عمومی.
        # اگر سرور پایین باشد همین‌جا بالا می‌آید و نگهبان روشن می‌شود.
        local_url = config.api_local_url
        public_url = (config.API_PUBLIC_URL or "").strip()

        started, start_error, run_info = await _start_api_server()
        if not started:
            logger.info("اجرای درون‌پروسهٔ API: %s", start_error)

        result_local = await asyncio.get_running_loop().run_in_executor(
            None, _probe_api, local_url
        )
        result_public = None
        if public_url and public_url.rstrip("/") != local_url.rstrip("/"):
            result_public = await asyncio.get_running_loop().run_in_executor(
                None, _probe_api, public_url
            )

        info = _api_tokens()
        restarted_note = ""
        if run_info.get("started") or run_info.get("restarted"):
            restarted_note = "\n" + _m("API_TEST_RESTARTED")

        local_ok = bool(result_local["reachable"] and not result_local["error"])
        public_ok = (
            bool(result_public["reachable"] and not result_public["error"])
            if result_public is not None
            else None
        )

        if local_ok and public_ok in (True, None):
            url = public_url or local_url
            result = result_public or result_local
            text = _m("API_TEST_OK").format(
                url=url,
                active=info["active"],
                used=info["used"],
                records=result["records"] or 0,
                channels=result["channels"] or 0,
            ) + restarted_note
            if not result["authorized"]:
                text += (
                    "\n🔐 پاسخ /v1/channels: ۴۰۱ (سرور سالم و محافظت‌شده "
                    "است؛ برای دادهٔ واقعی از POPMeta-Bot با توکن صدا بزن.)"
                )
        elif local_ok and public_ok is False:
            # R53: سرور سالم است؛ مشکل از مسیر بیرونی/دامنه است
            text = _m("API_TEST_LOCAL_OK_PUBLIC_FAIL").format(
                error=result_public["error"] or "بدون پاسخ"
            ) + restarted_note
        elif not local_ok and public_ok is True:
            text = _m("API_TEST_LOCAL_FAIL_PUBLIC_OK").format(
                url=public_url,
                error=result_local["error"] or "بدون پاسخ",
            )
        else:
            # هیچ‌کدام پاسخ نداد — اگر پورت اشغال ولی بی‌پاسخ است پیام ویژه
            if run_info.get("port_busy") or (not started and "پورت" in (start_error or "")):
                text = _m("API_TEST_PORT_BUSY_DEAD").format(
                    port=config.api_port,
                    error=start_error or result_local["error"] or "بی‌پاسخ",
                )
            else:
                text = _m("API_TEST_LOCAL_DOWN").format(
                    port=config.api_port,
                    error=start_error or result_local["error"] or "بدون پاسخ",
                ) + restarted_note
        return await _show_section(
            context, query, f"{text}\n\n{_api_text()}", _api_keyboard()
        )

    if action == "api_wipe":
        try:
            await query.delete_message()
        except TelegramError:
            await _safe_edit(query, _m("API_TOKEN_CREATED"), None)
        return SETTINGS_PANEL

    # --- ناشناخته ---
    await query.answer(Msg.INVALID_COMMAND, show_alert=True)
    return SETTINGS_PANEL
