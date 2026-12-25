"""گیرنده‌های متنی بخش‌ها."""

import logging
import re
from typing import Optional

from telegram import Update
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
    SETTINGS_CHANNEL,
    SETTINGS_DB_CHAT,
    SETTINGS_DB_NAME,
    SETTINGS_DURATION,
    SETTINGS_PANEL,
    SETTINGS_SUMMARY_PHOTO_CHAT,
    Msg,
)
from ...database import db
from ...decorators import owner_only
from telegram import InlineKeyboardMarkup

from ...keyboards import (
    ib,
    main_menu_for,
    settings_admins_keyboard,
    settings_channels_keyboard,
    settings_confirm_keyboard,
    settings_databases_keyboard,
    settings_duration_keyboard,
    settings_input_keyboard,
    settings_panel_keyboard,
    settings_summary_photo_keyboard,
)
from ...utils import go_to_main_menu, normalize_digits

from .common import (
    _MAX_DURATION_SECONDS,
    _admin_names,
    _admins_text,
    _channel_titles,
    _channels_text,
    _dbs_text,
    _photo_channel_titles,
    _photo_channels,
    _save_photo_channels,
    _summary_photo_chat_text,
    _duration_text,
    _edit_by_id,
    _forwarded_user_id,
    _handle_text_cancel,
    _panel_text,
    _precheck_chat,
    _resolve_chat_target,
    _retry_input,
)

logger = logging.getLogger(__name__)


# ============================================================================
# stateهای ورودی متنی
# ============================================================================
@owner_only
async def receive_admin_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    message = update.message
    target = _forwarded_user_id(message)
    if target is None:
        text = normalize_digits((message.text or "").strip())
        if re.fullmatch(r"\d+", text):
            target = int(text)

    if target is None or target <= 0:
        await _retry_input(
            update, context, Msg.ADMIN_ID_INVALID, Msg.ADD_ADMIN_PROMPT
        )
        return SETTINGS_ADMIN

    if config.OWNER_ID is not None and target == config.OWNER_ID:
        await _retry_input(
            update, context, Msg.ADMIN_IS_OWNER, Msg.ADD_ADMIN_PROMPT
        )
        return SETTINGS_ADMIN

    ids = list(config.ADMIN_IDS or [])
    if target in ids:
        await _retry_input(
            update, context, Msg.ADMIN_ALREADY, Msg.ADD_ADMIN_PROMPT
        )
        return SETTINGS_ADMIN

    ids.append(target)
    db.set_setting("admin_ids", ids)

    text = f"{Msg.ADMIN_ADDED} ({target})\n\n{_admins_text()}"
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        text,
        settings_admins_keyboard(
            list(config.ADMIN_IDS or []),
            config.OWNER_ID,
            names=_admin_names(),
        ),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_channel_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    message = update.message
    target = _resolve_chat_target(message)
    if target is None:
        await _retry_input(
            update, context, Msg.CHANNEL_INVALID, Msg.ADD_CHANNEL_PROMPT
        )
        return SETTINGS_CHANNEL

    chat_id, error = await _precheck_chat(context, target)
    if error is not None:
        await _retry_input(
            update, context, error, Msg.ADD_CHANNEL_PROMPT
        )
        return SETTINGS_CHANNEL

    channels = list(config.REQUIRED_CHANNELS or [])
    if str(chat_id) in [str(item) for item in channels]:
        await _retry_input(
            update, context, Msg.CHANNEL_ALREADY, Msg.ADD_CHANNEL_PROMPT
        )
        return SETTINGS_CHANNEL

    channels.append(chat_id)
    db.set_setting("required_channels", channels)

    # R23: عنوان کانال برای نمایش دو ستونی (ستون اسم) ذخیره می‌شود
    try:
        chat_obj = await context.bot.get_chat(chat_id)
        title = (
            getattr(chat_obj, "title", None)
            or getattr(chat_obj, "username", None)
            or ""
        )
        if title:
            titles = dict(_channel_titles())
            titles[str(chat_id)] = title
            db.set_setting("required_channel_titles", titles)
    except TelegramError:
        logger.debug("ذخیرهٔ عنوان کانال ناموفق بود", exc_info=True)

    text = f"{Msg.CHANNEL_ADDED}\n\n{_channels_text()}"
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        text,
        settings_channels_keyboard(
            list(config.REQUIRED_CHANNELS or []),
            names=_channel_titles(),
        ),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_duration_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    text = normalize_digits((update.message.text or "").strip())
    if not re.fullmatch(r"\d+", text):
        await _retry_input(
            update, context,
            Msg.DURATION_INVALID,
            Msg.ADD_DURATION_PROMPT,
        )
        return SETTINGS_DURATION

    value = int(text)
    if value < 1 or value > _MAX_DURATION_SECONDS:
        await _retry_input(
            update, context,
            Msg.DURATION_INVALID,
            Msg.ADD_DURATION_PROMPT,
        )
        return SETTINGS_DURATION

    # R29: ذخیره برای هدف انتخاب‌شده — با همان نگاشتِ panel.py
    # (قبلاً «خلاصه» نداشت و هر مقدار دلخواهِ خلاصه، روی زمان فایل‌ها
    # می‌نشست: باگ گزارش‌شده).
    from .panel import DURATION_SETTING_KEYS

    kind = context.user_data.pop("st_duration_kind", "files")
    if kind not in DURATION_SETTING_KEYS:
        kind = "files"

    db.set_setting(DURATION_SETTING_KEYS[kind], value)

    full = f"{Msg.DURATION_SET}\n\n{_duration_text(kind)}"
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        full,
        settings_duration_keyboard(kind),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_caption_text_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """R55: دریافت متن کپشن سفارشی فایل‌ها از مالک (پنل «🧾 کپشن فایل‌ها»)."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from .common import _msg
    from .panel import _caption_keyboard, _caption_text

    text = (update.message.text or "").strip()
    if not text:
        await _retry_input(
            update, context, _msg("CAPTION_TEXT_EMPTY"), _msg("CAPTION_ASK_TEXT")
        )
        return SETTINGS_CAPTION_TEXT
    if len(text) > 1000:
        await _retry_input(
            update, context, _msg("CAPTION_TEXT_TOO_LONG"), _msg("CAPTION_ASK_TEXT")
        )
        return SETTINGS_CAPTION_TEXT
    if db.count_file_captions() >= db.MAX_FILE_CAPTIONS:
        # سقف در لحظهٔ فشردن دکمه هم چک شده؛ این‌جا مسابقه‌ها را هم می‌گیرد
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _msg("CAPTION_TEXT_LIMIT"),
            _caption_keyboard(),
        )
        return SETTINGS_PANEL

    if any(cap["text"] == text for cap in db.get_file_captions()):
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _msg("CAPTION_TEXT_DUP") + "\n\n" + _caption_text(),
            _caption_keyboard(),
        )
        return SETTINGS_PANEL

    db.add_file_caption(text)
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        _msg("CAPTION_TEXT_SAVED") + "\n\n" + _caption_text(),
        _caption_keyboard(),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_api_url_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """R45: دریافت آدرس عمومی API از مالک (پنل تنظیمات → 🔌 API)."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from .common import _msg
    from .panel import _api_keyboard
    try:
        from ...api import store
    except ModuleNotFoundError:
        # R49: نصب ناقص ⇒ پیام روشن، بدون AttributeError/ImportError
        await _retry_input(
            update, context, _msg("API_MODULE_MISSING"), _msg("API_PROMPT_URL")
        )
        return SETTINGS_API_URL

    text = (update.message.text or "").strip().rstrip("/")
    normalized = config._normalize_api_url(text)
    if not normalized:
        await _retry_input(
            update, context, _msg("API_URL_INVALID"), _msg("API_PROMPT_URL")
        )
        return SETTINGS_API_URL

    db.set_setting("api_public_url", normalized)
    db.set_setting("api_enabled", True)
    store.ensure_api_schema(db)

    try:
        from .common import _api_text

        body = f"✅ آدرس API ثبت شد: {normalized}\n\n{_api_text()}"
    except Exception:       # noqa: BLE001
        body = f"✅ آدرس API ثبت شد: {normalized}"

    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        body,
        _api_keyboard(),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_db_name_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    text = (update.message.text or "").strip()
    if not 1 <= len(text) <= 60:
        await _retry_input(
            update, context, Msg.DB_NAME_INVALID, Msg.ADD_DB_NAME_PROMPT
        )
        return SETTINGS_DB_NAME

    names = [row["name"] for row in db.get_custom_databases()]
    if text in names:
        await _retry_input(
            update, context,
            Msg.DB_NAME_DUPLICATE,
            Msg.ADD_DB_NAME_PROMPT,
        )
        return SETTINGS_DB_NAME

    context.user_data["st_new_db"] = text
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        Msg.ADD_DB_CHAT_PROMPT,
        settings_input_keyboard(),
    )
    return SETTINGS_DB_CHAT


@owner_only
@owner_only
async def receive_summary_photo_chat(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """R33: دریافت کانال نگهداری عکس خلاصه‌ها (آیدی/@username/فوروارد)."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    prompt = Msg.ADD_SUMMARY_PHOTO_CHAT_PROMPT
    target = _resolve_chat_target(update.message)
    if target is None:
        await _retry_input(update, context, Msg.DB_CHAT_INVALID, prompt)
        return SETTINGS_SUMMARY_PHOTO_CHAT

    chat_id, error = await _precheck_chat(context, target)
    if error is not None:
        await _retry_input(update, context, error, prompt)
        return SETTINGS_SUMMARY_PHOTO_CHAT

    chats = list(_photo_channels())
    if int(chat_id) in chats:
        await _retry_input(
            update, context, "⚠️ این کانال قبلاً اضافه شده است.", prompt
        )
        return SETTINGS_SUMMARY_PHOTO_CHAT

    chats.append(int(chat_id))
    _save_photo_channels(chats)

    # عنوان کانال را همان‌جا ذخیره می‌کنیم تا پنل مثل «ادمین‌ها» دو ستونه شود
    try:
        info = await context.bot.get_chat(int(chat_id))
        title = getattr(info, "title", None) or getattr(info, "username", None)
    except Exception:
        title = None
    if title:
        titles = dict(_photo_channel_titles())
        titles[str(chat_id)] = title
        db.set_setting("summary_photo_chat_titles", titles)

    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        f"✅ کانال عکس خلاصه اضافه شد:\n\n{_summary_photo_chat_text()}",
        settings_summary_photo_keyboard(_photo_channels(), _photo_channel_titles()),
    )
    return SETTINGS_PANEL


async def receive_db_chat_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    name = context.user_data.get("st_new_db")
    if not name:
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _panel_text(),
            settings_panel_keyboard(),
        )
        return SETTINGS_PANEL

    message = update.message
    target = _resolve_chat_target(message)
    if target is None:
        await _retry_input(
            update, context, Msg.DB_CHAT_INVALID, Msg.ADD_DB_CHAT_PROMPT
        )
        return SETTINGS_DB_CHAT

    chat_id, error = await _precheck_chat(context, target)
    if error is not None:
        await _retry_input(
            update, context, error, Msg.ADD_DB_CHAT_PROMPT
        )
        return SETTINGS_DB_CHAT

    try:
        db.save_custom_database(
            name, chat_id, created_by=update.effective_user.id
        )
    except Exception:
        logger.exception("ذخیره دیتابیس سفارشی ناموفق: %s", name)
        await _retry_input(
            update, context, Msg.SAVE_ERROR, Msg.ADD_DB_NAME_PROMPT
        )
        return SETTINGS_DB_NAME

    context.user_data.pop("st_new_db", None)

    text = f"{Msg.DB_ADDED} «{name}»\n\n{_dbs_text()}"
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        text,
        settings_databases_keyboard(db.get_custom_databases()),
    )
    return SETTINGS_PANEL


# ============================================================================
# ب۵: گیرنده‌های بخش «🌿 یونا» — متن تازه‌ی یونا و استیکر یونا
# ============================================================================
@owner_only
async def receive_yuna_text_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """ب۵: دریافت متن تازه برای یک دسته از «✍️ متن‌های یونا»."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from ...yuna_texts import (
        TEXT_CATEGORIES,
        category_label,
        get_pool,
        save_category_texts,
    )
    from .panel import _yuna_category_keyboard, _yuna_category_text

    key = str(context.user_data.get("st_yuna_cat") or "")
    if key not in {cat_key for cat_key, _ in TEXT_CATEGORIES}:
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _panel_text(),
            settings_panel_keyboard(),
        )
        return SETTINGS_PANEL

    prompt = (
        f"✍️ متن تازه برای دسته‌ی «{category_label(key)}» را بفرست.\n\n"
        "برای انصراف «لغو» را بفرست."
    )
    text = (update.message.text or "").strip()
    if not text:
        await _retry_input(update, context, "❌ متن نمی‌تواند خالی باشد — دوباره بفرست.", prompt)
        return SETTINGS_YUNA_TEXT
    if len(text) > 500:
        await _retry_input(update, context, "❌ متن حداکثر ۵۰۰ نویسه است — کوتاه‌تر بفرست.", prompt)
        return SETTINGS_YUNA_TEXT

    pool = get_pool(key)
    if text in pool:
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            "⚠️ همین متن قبلاً در این دسته هست.\n\n" + _yuna_category_text(key),
            _yuna_category_keyboard(key),
        )
        return SETTINGS_PANEL

    pool.append(text)
    save_category_texts(key, pool)
    context.user_data.pop("st_yuna_cat", None)
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        "✅ متن تازه اضافه شد.\n\n" + _yuna_category_text(key),
        _yuna_category_keyboard(key),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_yuna_sticker_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """ب۵+: دریافت استیکر یونا برای یک دسته‌ی موقعیت‌محور.

    دسته از قبل در user_data (کلید st_yuna_sticker_cat) مشخص شده؛
    پیش‌فرض hello است تا فلو قدیمی تک‌استیکر هم کار کند. ثبت موفق در
    hello همچنین کلید قدیمی yuna_sticker_file_id را به‌روز می‌کند.
    """
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        context.user_data.pop("st_yuna_sticker_cat", None)
        return cancel_state

    from ...yuna_stickers import (
        DEFAULT_CATEGORY,
        category_label,
        is_known_category,
        register_sticker,
    )
    from .panel import (
        _yuna_sticker_category_keyboard,
        _yuna_sticker_category_text,
    )

    key = str(context.user_data.get("st_yuna_sticker_cat") or "")
    if not is_known_category(key):
        key = DEFAULT_CATEGORY
    label = category_label(key)
    prompt = (
        f"🎨 استیکر یونا برای دسته‌ی «{label}» را بفرست (فوروارد کن) "
        "یا آیدی فایلش (file_id) را بنویس.\nبرای انصراف «لغو» را بفرست."
    )

    message = update.message
    sticker = getattr(message, "sticker", None) if message else None
    file_id = str(getattr(sticker, "file_id", "") or "").strip()
    if not file_id:
        text = ((message.text if message else "") or "").strip()
        if text and len(text) <= 300 and not any(ch.isspace() for ch in text):
            file_id = text
    if not file_id:
        await _retry_input(
            update,
            context,
            "❌ استیکر یا آیدی فایل معتبر نفرستادی — یک استیکر را فوروارد کن یا file_id را بنویس.",
            prompt,
        )
        return SETTINGS_YUNA_STICKER

    if not register_sticker(key, file_id):
        await _retry_input(
            update,
            context,
            "❌ این استیکر در این دسته ثبت نشد (شاید قبلاً ثبت شده باشد).",
            prompt,
        )
        return SETTINGS_YUNA_STICKER

    context.user_data.pop("st_yuna_sticker_cat", None)
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        f"✅ استیکر در دسته‌ی «{label}» ثبت شد.\n\n"
        + _yuna_sticker_category_text(key),
        _yuna_sticker_category_keyboard(key),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_yuna_sticker_cat_input(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """ب۵+: دریافت اسم دسته‌ی تازه‌ی استیکر یونا از مالک."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from ...yuna_stickers import add_custom_category
    from .panel import _yuna_stickers_keyboard, _yuna_stickers_text

    message = update.message
    label = ((message.text if message else "") or "").strip()
    prompt = "🏷 اسم دسته‌ی تازه‌ی استیکر را بنویس (مثلاً «😴 خواب‌آلود»).\nبرای انصراف «لغو» را بفرست."
    new_key = add_custom_category(label) if label else ""
    if not new_key:
        await _retry_input(
            update,
            context,
            "❌ این اسم معتبر نیست یا قبلاً دسته‌ای با این اسم ساخته‌ای.",
            prompt,
        )
        return SETTINGS_YUNA_STICKER_CAT

    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        "✅ دسته‌ی تازه ساخته شد؛ حالا استیکرش را ثبت کن.\n\n"
        + _yuna_stickers_text(),
        _yuna_stickers_keyboard(),
    )
    return SETTINGS_PANEL


# ============================================================================
# فاز ۲: گیرنده‌های ساخت/ویرایش پک پست ویژه
# ============================================================================
_FEAT_LINK_RE = re.compile(r"^(https?://)?(t\.me|telegram\.me)/\S+$", re.IGNORECASE)
_FEAT_CAT_PROMPT = "🏷 اسم دستهٔ تازه را بفرست (مثلاً «معرفی انیمه» یا «آموزشی»).\nبرای انصراف «لغو» را بفرست."
_FEAT_PART_TITLE_PROMPT = "📨 اسم این پارت را بفرست:\n\nبرای انصراف «لغو» را بفرست."


def _feat_back_keyboard(pack_id) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[
            ib(
                "◀️ بازگشت",
                callback_data=f"st:feat_view:{pack_id}",
            )
        ]]
    )


@owner_only
async def receive_featured_name(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """فاز ۲: اسم نمایشی پک (ساخت: mode=create ← بعدش دسته؛ ویرایش: rename)."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from .panel import (
        _clear_feat_pending,
        _feat_cat_keyboard,
        _feat_cat_text,
        _feat_detail_keyboard,
        _feat_detail_text,
    )

    text = (update.message.text or "").strip()
    if not text:
        await _retry_input(
            update, context,
            "❌ اسم نمی‌تواند خالی باشد — دوباره بفرست.",
            "📨 اسم نمایشی پک را بفرست:\n\nبرای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_FEATURED_NAME
    if len(text) > 80:
        await _retry_input(
            update, context,
            "❌ اسم حداکثر ۸۰ نویسه است — کوتاه‌تر بفرست.",
            "📨 اسم نمایشی پک را بفرست:\n\nبرای انصراف «لغو» را بفرست.",
        )
        return SETTINGS_FEATURED_NAME

    if context.user_data.get("st_feat_mode") == "rename":
        pack_id = context.user_data.get("st_feat_pack")
        if pack_id:
            db.update_featured_pack(int(pack_id), title=text)
        _clear_feat_pending(context)
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            "✅ اسم پک تغییر کرد.\n\n" + _feat_detail_text(int(pack_id)),
            _feat_detail_keyboard(int(pack_id)),
        )
        return SETTINGS_PANEL

    # ساخت تازه: اسم نگه داشته می‌شود تا انتخاب دسته پک را بسازد
    context.user_data["st_feat_title"] = text
    context.user_data["st_feat_mode"] = "create"
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        _feat_cat_text(),
        _feat_cat_keyboard(back_callback="st:feat"),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_featured_cat(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """فاز ۲: دستهٔ سفارشی پک (متن مالک) — ساخت پک یا تغییر دسته."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from .panel import (
        _clear_feat_pending,
        _feat_detail_keyboard,
        _feat_detail_text,
        _feat_finish_category_db,
        _feat_list_keyboard,
        _feat_list_text,
    )

    text = (update.message.text or "").strip()
    if not text or len(text) > 40:
        await _retry_input(
            update, context,
            "❌ اسم دسته باید بین ۱ تا ۴۰ نویسه باشد — دوباره بفرست.",
            _FEAT_CAT_PROMPT,
        )
        return SETTINGS_FEATURED_CAT

    mode = context.user_data.get("st_feat_mode")
    pack_id = _feat_finish_category_db(
        context, text, update.effective_user.id
    )
    if not pack_id:
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _feat_list_text(0),
            _feat_list_keyboard(0),
        )
        return SETTINGS_PANEL

    if mode == "create":
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _FEAT_PART_TITLE_PROMPT,
            _feat_back_keyboard(pack_id),
        )
        return SETTINGS_FEATURED_PART_TITLE

    _clear_feat_pending(context)
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        "✅ دستهٔ پک تغییر کرد.\n\n" + _feat_detail_text(pack_id),
        _feat_detail_keyboard(pack_id),
    )
    return SETTINGS_PANEL


@owner_only
async def receive_featured_part_title(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """فاز ۲: اسم پارت تازه — بعدش لینک پارت پرسیده می‌شود."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    text = (update.message.text or "").strip()
    if not text or len(text) > 100:
        await _retry_input(
            update, context,
            "❌ اسم پارت باید بین ۱ تا ۱۰۰ نویسه باشد — دوباره بفرست.",
            _FEAT_PART_TITLE_PROMPT,
        )
        return SETTINGS_FEATURED_PART_TITLE

    context.user_data["st_feat_part_title"] = text
    pack_id = context.user_data.get("st_feat_pack")
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        "🔗 حالا لینک این پارت را بفرست:\n"
        "لینک پست کانال (https://t.me/...) یا لینک پیام کانال.\n\n"
        "برای انصراف «لغو» را بفرست.",
        _feat_back_keyboard(pack_id),
    )
    return SETTINGS_FEATURED_PART_LINK


@owner_only
async def receive_featured_part_link(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """فاز ۲: لینک پارت — اعتبارسنجی و ثبت در پک."""
    cancel_state = await _handle_text_cancel(update, context)
    if cancel_state is not None:
        return cancel_state

    from .panel import (
        _clear_feat_pending,
        _feat_detail_keyboard,
        _feat_detail_text,
    )

    raw = (update.message.text or "").strip()
    prompt = (
        "🔗 لینک این پارت را بفرست (https://t.me/...).\n"
        "برای انصراف «لغو» را بفرست."
    )
    if not _FEAT_LINK_RE.match(raw):
        await _retry_input(
            update, context,
            "❌ این لینک معتبر نیست؛ لینک کامل پست/پیام کانال را بفرست "
            "(مثل https://t.me/ChannelName/123).",
            prompt,
        )
        return SETTINGS_FEATURED_PART_LINK

    url = raw
    if not url.lower().startswith(("http://", "https://")):
        url = "https://" + url

    pack_id = context.user_data.get("st_feat_pack")
    title = str(context.user_data.get("st_feat_part_title") or "").strip()
    if not pack_id or not title:
        await _edit_by_id(
            context,
            context.user_data.get("st_chat"),
            context.user_data.get("st_msg"),
            _feat_detail_text(int(pack_id)) if pack_id else "❌ پک پیدا نشد.",
            _feat_detail_keyboard(int(pack_id)) if pack_id else _feat_back_keyboard(0),
        )
        return SETTINGS_PANEL

    db.add_featured_part(int(pack_id), title, url)
    _clear_feat_pending(context)
    await _edit_by_id(
        context,
        context.user_data.get("st_chat"),
        context.user_data.get("st_msg"),
        "✅ پارت اضافه شد.\n\n" + _feat_detail_text(int(pack_id)),
        _feat_detail_keyboard(int(pack_id)),
    )
    return SETTINGS_PANEL
