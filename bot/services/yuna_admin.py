"""فاز ب۳: بخش ادمینِ یونا — هاب «🌿 یونا» در منوی اصلی ادمین.

به‌جای «صفحه بعد» در منوی اصلی، یک دکمه‌ی 🌿 یونا هست و همه‌ی
بخش‌های مربوط به یونا اینجا جمع می‌شوند؛ چیزهایی که جای‌شان در
بخش موجودی است (مثل «متن‌های یونا» در تنظیمات مالک در ب۵) سر
جای خودشان می‌مانند.

فعلاً: پنل 📥 درخواست‌های انیمه (فهرست با فیلتر وضعیت، جزئیات،
انجام‌شدن با لینک اختیاری فصل یا لینک پست کانال، رد کردن،
اطلاع خودکار به کاربر). دکمه‌ی حذف درخواست عمداً وجود ندارد.
پشتیبانی (ب۴): فهرست تیکت‌ها با فیلتر وضعیت، پاسخ‌دادن با ثبت نام
ادمین پاسخ‌دهنده (روی پیام کاربر فقط نام ادمین می‌آید) و بستن تیکت.
"""

import html
import logging
import re
import time
from typing import Any, Dict, Optional, Tuple

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes, ConversationHandler

from ..constants import AIRING_DAYS, YUNA_ADMIN_PANEL
from ..database import db
from ..database.yuna import (
    REQUEST_DONE,
    REQUEST_PENDING,
    REQUEST_REJECTED,
    SUPPORT_ANSWERED,
    SUPPORT_CLOSED,
    SUPPORT_OPEN,
)
from ..decorators import admin_only
from ..keyboards import ib
from .yuna_panel import SEASON_TOKENS, _current_season, panel_link_url
from ..utils import (
    build_group_link,
    fmt_tehran,
    go_to_main_menu,
    register_panel_message,
    safe_edit_or_send,
    total_pages,
)
from ..yuna_texts import pick_text

logger = logging.getLogger(__name__)

ADMIN_PENDING_KEY = "yuna_admin_pending"
ADMIN_VIEW_KEY = "yuna_admin_req_view"
ADMIN_SUP_PENDING_KEY = "yuna_admin_sup_pending"
ADMIN_SUP_VIEW_KEY = "yuna_admin_sup_view"
# فاز ۲ اصلاحیه: پک‌های پست ویژه در همین هاب (به‌جای تنظیمات مالک)
ADMIN_FEAT_PENDING_KEY = "yuna_admin_feat_pending"
ADMIN_FEAT_VIEW_KEY = "yuna_admin_feat_view"
# فاز ۳ اصلاحیه: متن دستی روزهای پخش در همین هاب
ADMIN_SEASON_PENDING_KEY = "yuna_admin_season_pending"
ADMIN_CURSEASON_PENDING_KEY = "yuna_admin_curseason_pending"
FEAT_PAGE_SIZE = 10
FEAT_DEFAULT_CATEGORIES = ("معرفی انیمه", "آموزشی", "اطلاع‌رسانی", "سرگرمی")
_FEAT_LINK_RE = re.compile(r"^(https?://)?(t\.me|telegram\.me)/\S+$", re.IGNORECASE)
PAGE_SIZE = 5
PENDING_TTL = 300

_STATUS_LABELS = {
    REQUEST_PENDING: "⏳ در بررسی",
    REQUEST_DONE: "✅ آماده شد",
    REQUEST_REJECTED: "❌ این بار نشد",
}
_STATUS_ICONS = {
    REQUEST_PENDING: "⏳",
    REQUEST_DONE: "✅",
    REQUEST_REJECTED: "❌",
}
_SUP_LABELS = {
    SUPPORT_OPEN: "⏳ باز",
    SUPPORT_ANSWERED: "✅ پاسخ داده شد",
    SUPPORT_CLOSED: "🔒 بسته",
}
_SUP_ICONS = {
    SUPPORT_OPEN: "⏳",
    SUPPORT_ANSWERED: "✅",
    SUPPORT_CLOSED: "🔒",
}
_SUP_FILTERS = (
    ("open", "⏳ باز", SUPPORT_OPEN),
    ("answered", "✅ پاسخ‌داده", SUPPORT_ANSWERED),
    ("closed", "🔒 بسته", SUPPORT_CLOSED),
    ("all", "همه", None),
)
# (توکن کال‌بک، برچسب دکمه، وضعیت دیتابیس)
_FILTERS = (
    ("pending", "⏳ باز", REQUEST_PENDING),
    ("done", "✅ انجام‌شده", REQUEST_DONE),
    ("rejected", "❌ ردشده", REQUEST_REJECTED),
    ("all", "همه", None),
)


def _short(text: Any, limit: int = 28) -> str:
    value = str(text or "")
    return value[: limit - 1].rstrip() + "…" if len(value) > limit else value


def _requester_label(row: Dict[str, Any]) -> str:
    if row.get("username"):
        return f"@{row.get('username')}"
    return f"کاربر {row.get('user_id')}"


async def _answer(query, text: Optional[str] = None, alert: bool = False) -> None:
    try:
        await query.answer(text, show_alert=alert) if text else await query.answer()
    except TelegramError:
        logger.debug("پاسخ callback بخش ادمین یونا ممکن نشد", exc_info=True)


async def _render(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    text: str,
    markup: InlineKeyboardMarkup,
    message_id: Optional[int] = None,
) -> int:
    sent_id = await safe_edit_or_send(
        context, chat_id, text, markup, message_id, parse_mode="HTML"
    )
    register_panel_message(context, sent_id)
    return sent_id


def _view(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    try:
        view = context.user_data.get(ADMIN_VIEW_KEY)
    except (AttributeError, TypeError):
        view = None
    if not isinstance(view, dict) or view.get("filter") not in {
        token for token, _, _ in _FILTERS
    }:
        view = {"filter": "pending", "page": 0}
    return view


def _set_view(
    context: ContextTypes.DEFAULT_TYPE, filter_token: str, page: int
) -> None:
    try:
        context.user_data[ADMIN_VIEW_KEY] = {
            "filter": filter_token,
            "page": max(0, page),
        }
    except (AttributeError, TypeError):
        pass


def _admin_display_name(user) -> str:
    if user is None:
        return ""
    return getattr(user, "first_name", None) or getattr(user, "username", None) or str(
        getattr(user, "id", "")
    )


# ---------------------------------------------------------------------------
# هاب 🌿 یونا
# ---------------------------------------------------------------------------
def hub_keyboard(
    open_requests: int,
    open_tickets: int = 0,
    featured_count: int = 0,
    season_notes_count: int = 0,
    current_season_label: str = "",
) -> InlineKeyboardMarkup:
    req_label = (
        f"📥 درخواست انیمه ⏳{open_requests}" if open_requests else "📥 درخواست انیمه"
    )
    sup_label = (
        f"🛟 پشتیبانی ⏳{open_tickets}" if open_tickets else "🛟 پشتیبانی"
    )
    feat_label = (
        f"📨 پست‌های ویژه کانال 📚{featured_count}"
        if featured_count
        else "📨 پست‌های ویژه کانال"
    )
    season_label = (
        f"🗓 متن روزهای پخش فصل 📝{season_notes_count}"
        if season_notes_count
        else "🗓 متن روزهای پخش فصل"
    )
    curseason_label = (
        f"❄️ فصل جاری: {current_season_label}"
        if current_season_label
        else "❄️ فصل و سال جاری"
    )
    # چیدمان هاب (درخواست مالک): پشتیبانی + درخواست انیمه (هر دو آبی)،
    # بعد پست‌های ویژه (فاز ۲ اصلاحیه: انتقال از تنظیمات به همین هاب؛
    # دکمه «کپی لینک پنل» حذف شد چون لینک در متن بالای هاب هست)،
    # آخر بازگشت به منوی اصلی.
    return InlineKeyboardMarkup(
        [
            [
                ib(sup_label, callback_data="yadmin:sups:open:0", style="primary"),
                ib(req_label, callback_data="yadmin:reqs:pending:0", style="primary"),
            ],
            [ib(feat_label, callback_data="yadmin:feat", style="primary")],
            [ib(season_label, callback_data="yadmin:season_notes",
                style="primary")],
            [ib(curseason_label, callback_data="yadmin:curseason",
                style="primary")],
            [ib("🏠 بازگشت به منوی اصلی", callback_data="yadmin:back_main")],
        ]
    )


async def _render_hub(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    message_id: Optional[int] = None,
) -> None:
    open_count = db.count_anime_requests(REQUEST_PENDING)
    open_tickets = db.count_support_tickets(SUPPORT_OPEN)
    text = "🌿 <b>بخش یونا</b>\n\nگزینه‌ای را انتخاب کنید:"
    # لینک مستقیم پنل فقط در پنل ادمین است (برای کاربر عادی دکمه ندارد)؛
    # در بلوک کد می‌آید تا با یک لمس کپی شود.
    link_url = await panel_link_url(context)
    if link_url:
        text += (
            "\n\n🔗 لینک مستقیم پنل یونا (روش بزن تا کپی بشه):\n"
            f"<code>{html.escape(link_url)}</code>"
        )
    await _render(
        context,
        chat_id,
        text,
        hub_keyboard(
            open_count,
            open_tickets,
            db.count_featured_packs(active_only=True),
            db.count_season_day_notes(),
            _curseason_hub_label(),
        ),
        message_id,
    )


@admin_only
async def show_yuna_admin(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """ورودی دکمه‌ی 🌿 یونا در منوی اصلی ادمین."""
    message = update.effective_message
    if not message:
        return ConversationHandler.END
    chat_id = getattr(message, "chat_id", None)
    if chat_id is None and getattr(message, "chat", None) is not None:
        chat_id = message.chat.id
    if chat_id is None and update.effective_chat is not None:
        chat_id = update.effective_chat.id
    if chat_id is None:
        return ConversationHandler.END
    await _render_hub(context, chat_id)
    return YUNA_ADMIN_PANEL


# ---------------------------------------------------------------------------
# فهرست درخواست‌ها
# ---------------------------------------------------------------------------
def _list_keyboard(
    rows: list,
    filter_token: str,
    page: int,
    pages: int,
) -> InlineKeyboardMarkup:
    keyboard = []
    for row in rows:
        icon = _STATUS_ICONS.get(str(row.get("status") or ""), "•")
        label = f"{icon} #{row.get('id')} {_short(row.get('anime_name'))}"
        keyboard.append(
            [ib(label, callback_data=f"yadmin:req:{row.get('id')}", style="primary")]
        )
    # فیلتر وضعیت (دو ردیف دوتایی؛ فعال سبز)
    filter_buttons = [
        ib(
            label,
            callback_data=f"yadmin:reqs:{token}:0",
            style="success" if token == filter_token else "primary",
        )
        for token, label, _ in _FILTERS
    ]
    keyboard.append(filter_buttons[:2])
    keyboard.append(filter_buttons[2:])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib("⬅️ قبلی", callback_data=f"yadmin:reqs:{filter_token}:{page - 1}")
            )
        if page + 1 < pages:
            nav.append(
                ib("بعدی ➡️", callback_data=f"yadmin:reqs:{filter_token}:{page + 1}")
            )
        if nav:
            keyboard.append(nav)
    keyboard.append(
        [
            ib("🌿 بخش یونا", callback_data="yadmin:home"),
            ib("🏠 منوی اصلی", callback_data="yadmin:back_main"),
        ]
    )
    return InlineKeyboardMarkup(keyboard)


async def _render_requests(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    filter_token: str,
    page: int,
    message_id: Optional[int] = None,
) -> None:
    status = next(
        (db_status for token, _, db_status in _FILTERS if token == filter_token),
        REQUEST_PENDING,
    )
    if filter_token not in {token for token, _, _ in _FILTERS}:
        filter_token = "pending"
        status = REQUEST_PENDING

    total = db.count_anime_requests(status)
    pages = total_pages(total, PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    _set_view(context, filter_token, page)
    rows = db.list_anime_requests(status, PAGE_SIZE, page * PAGE_SIZE)

    open_count = db.count_anime_requests(REQUEST_PENDING)
    done_count = db.count_anime_requests(REQUEST_DONE)
    rejected_count = db.count_anime_requests(REQUEST_REJECTED)

    lines = [
        "📥 <b>درخواست‌های انیمه</b>",
        f"⏳ باز: {open_count} • ✅ انجام‌شده: {done_count} • ❌ ردشده: {rejected_count}",
        "",
    ]
    if rows:
        for row in rows:
            label = _STATUS_LABELS.get(
                str(row.get("status") or ""), str(row.get("status") or "")
            )
            lines.append(
                f"#{row.get('id')} 🎬 «{html.escape(str(row.get('anime_name') or ''))}»"
                f" — {label}"
            )
            lines.append(
                f"👤 {html.escape(_requester_label(row))}"
                f" • 🕐 {fmt_tehran(row.get('created_at'))}"
            )
    else:
        lines.append("درخواستی در این فیلتر نیست 🌿")
    if pages > 1:
        lines.append(f"\nصفحه {page + 1}/{pages}")

    await _render(
        context,
        chat_id,
        "\n".join(lines),
        _list_keyboard(rows, filter_token, page, pages),
        message_id,
    )


# ---------------------------------------------------------------------------
# جزئیات یک درخواست
# ---------------------------------------------------------------------------
def _detail_text(row: Dict[str, Any], warning: Optional[str] = None) -> str:
    status = str(row.get("status") or "")
    lines = [
        f"📥 <b>درخواست #{row.get('id')}</b>",
        "",
        f"🎬 «{html.escape(str(row.get('anime_name') or ''))}»",
    ]
    if row.get("note"):
        lines.append(f"📝 یادداشت: {html.escape(str(row.get('note')))}")
    lines.append(f"👤 درخواست‌کننده: {html.escape(_requester_label(row))}")
    lines.append(f"🕐 ثبت: {fmt_tehran(row.get('created_at'))}")
    lines.append(f"وضعیت: {_STATUS_LABELS.get(status, status)}")
    if row.get("share_code"):
        stored = str(row.get("share_code"))
        if stored.startswith("http"):
            lines.append(
                f"🔗 لینک پست کانال: <code>{html.escape(stored)}</code>"
            )
        else:
            lines.append(
                f"🔗 کد فصل آماده: <code>{html.escape(stored)}</code>"
            )
    if row.get("handled_by_name"):
        lines.append(
            f"🧑‍💼 رسیدگی: {html.escape(str(row.get('handled_by_name')))}"
            f" • 🕐 {fmt_tehran(row.get('handled_at'))}"
        )
    if warning:
        lines.append("")
        lines.append(warning)
    return "\n".join(lines)


def _detail_keyboard(row: Dict[str, Any]) -> InlineKeyboardMarkup:
    keyboard = []
    if str(row.get("status") or "") == REQUEST_PENDING:
        keyboard.append(
            [
                ib(
                    "✅ انجام شد",
                    callback_data=f"yadmin:req_done:{row.get('id')}",
                    style="success",
                ),
                ib(
                    "❌ رد کردن",
                    callback_data=f"yadmin:req_reject:{row.get('id')}",
                    style="danger",
                ),
            ]
        )
    # حذف درخواست عمداً دکمه ندارد (درخواست مالک): فقط انجام شد / رد کردن.
    keyboard.append(
        [
            ib("🔙 بازگشت به فهرست", callback_data="yadmin:reqs_back"),
            ib("🌿 بخش یونا", callback_data="yadmin:home"),
        ]
    )
    return InlineKeyboardMarkup(keyboard)


async def _render_detail(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    request_id: int,
    message_id: Optional[int] = None,
) -> None:
    row = db.get_anime_request(request_id)
    if not row:
        text = "این درخواست پیدا نشد 🌿"
        markup = InlineKeyboardMarkup(
            [
                [
                    ib("🔙 بازگشت به فهرست", callback_data="yadmin:reqs_back"),
                    ib("🌿 بخش یونا", callback_data="yadmin:home"),
                ]
            ]
        )
        await _render(context, chat_id, text, markup, message_id)
        return

    await _render(
        context, chat_id, _detail_text(row), _detail_keyboard(row), message_id
    )


async def _notify_user(
    context: ContextTypes.DEFAULT_TYPE,
    row: Dict[str, Any],
    share_code: Optional[str] = None,
) -> None:
    """اطلاع خودکار به کاربر؛ متن چرخان یونا (بدون context ادمین)."""
    status = str(row.get("status") or "")
    if status == REQUEST_DONE:
        category = "request_done"
    elif status == REQUEST_REJECTED:
        category = "request_rejected"
    else:
        return
    text = f"{pick_text(category)}\n\n🎬 «{row.get('anime_name') or ''}»"
    markup = None
    if status == REQUEST_DONE and share_code:
        # share_code یا کد فصل (s_...) است یا لینک کامل پست کانال؛
        # دکمه در هر دو حالت آبی است (درخواست مالک).
        try:
            if str(share_code).startswith("http"):
                url = str(share_code)
                label = "🎬 باز کردن پست"
            else:
                url = await build_group_link(context, share_code)
                label = "🎬 باز کردن فصل"
            markup = InlineKeyboardMarkup(
                [[InlineKeyboardButton(label, url=url, style="primary")]]
            )
        except Exception:  # noqa: BLE001 — لینک فقط مزیت اضافه است
            logger.debug("ساخت لینک فصل برای اطلاع کاربر ممکن نشد", exc_info=True)
            markup = None
    try:
        await context.bot.send_message(
            row.get("user_id"), text, reply_markup=markup
        )
    except TelegramError:
        logger.debug("اطلاع نتیجه درخواست به کاربر نرسید", exc_info=True)


# ---------------------------------------------------------------------------
# پشتیبانی 🛟 (فاز ب۴): فهرست، جزئیات، پاسخ‌دادن و بستن تیکت
# ---------------------------------------------------------------------------
def _sup_view(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    try:
        view = context.user_data.get(ADMIN_SUP_VIEW_KEY)
    except (AttributeError, TypeError):
        view = None
    if not isinstance(view, dict) or view.get("filter") not in {
        token for token, _, _ in _SUP_FILTERS
    }:
        view = {"filter": "open", "page": 0}
    return view


def _set_sup_view(
    context: ContextTypes.DEFAULT_TYPE, filter_token: str, page: int
) -> None:
    try:
        context.user_data[ADMIN_SUP_VIEW_KEY] = {
            "filter": filter_token,
            "page": max(0, page),
        }
    except (AttributeError, TypeError):
        pass


def _sup_list_keyboard(
    rows: list, filter_token: str, page: int, pages: int
) -> InlineKeyboardMarkup:
    keyboard = []
    for row in rows:
        icon = _SUP_ICONS.get(str(row.get("status") or ""), "•")
        label = f"{icon} #{row.get('id')} {_short(row.get('text'), 32)}"
        keyboard.append(
            [ib(label, callback_data=f"yadmin:sup:{row.get('id')}", style="primary")]
        )
    filter_buttons = [
        ib(
            label,
            callback_data=f"yadmin:sups:{token}:0",
            style="success" if token == filter_token else "primary",
        )
        for token, label, _ in _SUP_FILTERS
    ]
    keyboard.append(filter_buttons[:2])
    keyboard.append(filter_buttons[2:])
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib("⬅️ قبلی", callback_data=f"yadmin:sups:{filter_token}:{page - 1}")
            )
        if page + 1 < pages:
            nav.append(
                ib("بعدی ➡️", callback_data=f"yadmin:sups:{filter_token}:{page + 1}")
            )
        if nav:
            keyboard.append(nav)
    keyboard.append(
        [
            ib("🌿 بخش یونا", callback_data="yadmin:home"),
            ib("🏠 منوی اصلی", callback_data="yadmin:back_main"),
        ]
    )
    return InlineKeyboardMarkup(keyboard)


async def _render_support_list(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    filter_token: str,
    page: int,
    message_id: Optional[int] = None,
) -> None:
    if filter_token not in {token for token, _, _ in _SUP_FILTERS}:
        filter_token = "open"
    status = next(
        (s for token, _, s in _SUP_FILTERS if token == filter_token),
        SUPPORT_OPEN,
    )
    total = db.count_support_tickets(status)
    pages = total_pages(total, PAGE_SIZE)
    page = min(max(0, page), pages - 1)
    _set_sup_view(context, filter_token, page)
    rows = db.list_support_tickets(status, PAGE_SIZE, page * PAGE_SIZE)

    lines = [
        "🛟 <b>پشتیبانی — تیکت‌ها</b>",
        f"⏳ باز: {db.count_support_tickets(SUPPORT_OPEN)}"
        f" • ✅ پاسخ‌داده: {db.count_support_tickets(SUPPORT_ANSWERED)}"
        f" • 🔒 بسته: {db.count_support_tickets(SUPPORT_CLOSED)}",
        "",
    ]
    if rows:
        for row in rows:
            label = _SUP_LABELS.get(
                str(row.get("status") or ""), str(row.get("status") or "")
            )
            lines.append(
                f"#{row.get('id')} — {label}"
                f" • 👤 {html.escape(_requester_label(row))}"
                f" • 🕐 {fmt_tehran(row.get('created_at'))}"
            )
            lines.append(
                f"💬 {html.escape(_short(_sup_preview_text(row), 90))}"
            )
    else:
        lines.append("تیکتی در این فیلتر نیست 🌿")
    if pages > 1:
        lines.append(f"\nصفحه {page + 1}/{pages}")

    await _render(
        context,
        chat_id,
        "\n".join(lines),
        _sup_list_keyboard(rows, filter_token, page, pages),
        message_id,
    )


def _support_thread(messages: list) -> Tuple[list, Dict[Any, list], set]:
    """تفکیک نخ تیکت: (سؤال‌های کاربر، پاسخ‌ها به‌ازای هر سؤال، شناسه‌های بی‌پاسخ)."""
    user_messages = []
    replies: Dict[Any, list] = {}
    for message in messages or []:
        if message.get("sender_type") == "user":
            user_messages.append(message)
        elif message.get("sender_type") == "admin":
            replies.setdefault(message.get("reply_to_id"), []).append(message)
    pending_ids = {
        m.get("id") for m in user_messages if not replies.get(m.get("id"))
    }
    return user_messages, replies, pending_ids


def _sup_messages_for(row: Dict[str, Any]) -> list:
    try:
        return db.get_support_messages(row.get("id"))
    except Exception:  # noqa: BLE001 — جزئیات نباید به‌خاطر نخ بشکند
        logger.debug("خواندن نخ تیکت پشتیبانی ممکن نشد", exc_info=True)
        return []


def _sup_preview_text(row: Dict[str, Any]) -> str:
    """پیش‌نمایش تیکت در فهرست: سؤالِ بی‌پاسخِ تازه، وگرنه آخرین سؤال."""
    messages = _sup_messages_for(row)
    user_messages, _replies, pending_ids = _support_thread(messages)
    for message in user_messages:
        if message.get("id") in pending_ids:
            return str(message.get("text") or "")
    if user_messages:
        return str(user_messages[-1].get("text") or "")
    return str(row.get("text") or "")


def _sup_detail_text(
    row: Dict[str, Any], messages: Optional[list] = None
) -> str:
    status = str(row.get("status") or "")
    lines = [
        f"🛟 <b>تیکت #{row.get('id')}</b>",
        "",
        f"👤 {html.escape(_requester_label(row))}",
        f"🕐 ثبت: {fmt_tehran(row.get('created_at'))}",
        f"وضعیت: {_SUP_LABELS.get(status, status)}",
        "",
    ]
    if messages is None:
        messages = _sup_messages_for(row)
    user_messages, replies, pending_ids = _support_thread(messages)
    if user_messages:
        # نخ کامل گفتگو: سؤال‌های کاربر شماره‌دار و پاسخ هر سؤال زیرش؛
        # همین شماره در دکمه‌های «پاسخ به سؤال N» کیبورد جزئیات می‌آید.
        lines.append("💬 گفتگو:")
        for idx, message in enumerate(user_messages, 1):
            badge = (
                "⏳ بی‌پاسخ"
                if message.get("id") in pending_ids
                else "✅ پاسخ داده شد"
            )
            lines.append(
                f"{idx}) 👤 سؤال کاربر • {badge} • 🕐 {fmt_tehran(message.get('created_at'))}"
            )
            lines.append(html.escape(_short(message.get("text"), 400)))
            for reply in replies.get(message.get("id"), []):
                lines.append(
                    f"   ✍️ پاسخ {html.escape(str(reply.get('admin_name') or 'تیم'))} • 🕐 {fmt_tehran(reply.get('created_at'))}:"
                )
                lines.append(f"   {html.escape(_short(reply.get('text'), 400))}")
        known_ids = {m.get("id") for m in user_messages}
        for reply in replies.get(None, []):
            lines.append(
                f"✍️ پاسخ {html.escape(str(reply.get('admin_name') or 'تیم'))}:"
            )
            lines.append(html.escape(_short(reply.get("text"), 400)))
        for target_id, target_replies in replies.items():
            if target_id is None or target_id in known_ids:
                continue
            for reply in target_replies:
                lines.append(
                    f"✍️ پاسخ {html.escape(str(reply.get('admin_name') or 'تیم'))}:"
                )
                lines.append(html.escape(_short(reply.get("text"), 400)))
    else:
        # مسیر قدیمی (تیکتِ بدون نخ): همان نمایش تک‌سؤال/تک‌پاسخ قبلی.
        lines.append("💬 پیام کاربر:")
        lines.append(html.escape(str(row.get("text") or "")))
        if row.get("reply_text"):
            lines.append("")
            lines.append(
                f"✍️ پاسخ {html.escape(str(row.get('replied_by_name') or 'تیم'))}:"
            )
            lines.append(html.escape(str(row.get("reply_text"))))
            lines.append(f"🕐 {fmt_tehran(row.get('replied_at'))}")
    text = "\n".join(lines)
    if len(text) > 3900:
        # برش روی مرز خط تا HTML شکسته نشود (سقف پیام تلگرام ۴۰۹۶)
        kept: list = []
        total = 0
        for line in lines:
            if total + len(line) + 1 > 3900:
                kept.append("… (ادامه‌ی گفتگو در تیکت هست)")
                break
            kept.append(line)
            total += len(line) + 1
        text = "\n".join(kept)
    return text


def _sup_detail_keyboard(
    row: Dict[str, Any], messages: Optional[list] = None
) -> InlineKeyboardMarkup:
    keyboard = []
    status = str(row.get("status") or "")
    ticket_id = row.get("id")
    if status != SUPPORT_CLOSED:
        if messages is None:
            messages = _sup_messages_for(row)
        user_messages, _replies, pending_ids = _support_thread(messages)
        if user_messages:
            # برای هر سؤالِ بی‌پاسخ یک دکمه: ادمین انتخاب می‌کند جواب
            # کدام سؤال را بدهد (شماره‌ها با فهرست گفتگو یکی‌اند).
            for idx, message in enumerate(user_messages, 1):
                if message.get("id") in pending_ids:
                    keyboard.append(
                        [
                            ib(
                                f"✍️ پاسخ به سؤال {idx}: {_short(message.get('text'), 26)}",
                                callback_data=(
                                    f"yadmin:sup_reply:{ticket_id}:{message.get('id')}"
                                ),
                                style="primary",
                            )
                        ]
                    )
            if not pending_ids and status == SUPPORT_ANSWERED:
                # وضعیت «پاسخ‌داده»: ادمین می‌تواند دوباره پاسخ بدهد
                # (مثلاً توضیح تازه به آخرین سؤال).
                latest = user_messages[-1]
                keyboard.append(
                    [
                        ib(
                            f"✍️ پاسخ دوباره به سؤال {len(user_messages)}: {_short(latest.get('text'), 22)}",
                            callback_data=(
                                f"yadmin:sup_reply:{ticket_id}:{latest.get('id')}"
                            ),
                            style="primary",
                        )
                    ]
                )
        elif status == SUPPORT_OPEN:
            # تیکتِ قدیمیِ بدون نخ: دکمه‌ی پاسخ عمومی قبلی.
            keyboard.append(
                [
                    ib(
                        "✍️ پاسخ دادن",
                        callback_data=f"yadmin:sup_reply:{ticket_id}",
                        style="primary",
                    )
                ]
            )
        # بستن تیکت کار ادمین است و در هر وضعیتِ بسته‌نشده‌ای هست؛
        # بستن از «پاسخ‌داده» به کاربر اطلاع نمی‌دهد (بی‌صدا)، از «باز»
        # اطلاع «بسته شد» می‌رود.
        keyboard.append(
            [
                ib(
                    "❌ بستن تیکت",
                    callback_data=f"yadmin:sup_close:{ticket_id}",
                    style="danger",
                )
            ]
        )
    keyboard.append(
        [
            ib("🔙 فهرست تیکت‌ها", callback_data="yadmin:sups_back"),
            ib("🌿 بخش یونا", callback_data="yadmin:home"),
        ]
    )
    return InlineKeyboardMarkup(keyboard)


async def _render_support_detail(
    context: ContextTypes.DEFAULT_TYPE,
    chat_id: int,
    ticket_id: int,
    message_id: Optional[int] = None,
) -> None:
    row = db.get_support_ticket(ticket_id)
    if not row:
        text = "این تیکت پیدا نشد 🌿"
        markup = InlineKeyboardMarkup(
            [
                [
                    ib("🔙 فهرست تیکت‌ها", callback_data="yadmin:sups_back"),
                    ib("🌿 بخش یونا", callback_data="yadmin:home"),
                ]
            ]
        )
        await _render(context, chat_id, text, markup, message_id)
        return
    messages = _sup_messages_for(row)
    await _render(
        context,
        chat_id,
        _sup_detail_text(row, messages),
        _sup_detail_keyboard(row, messages),
        message_id,
    )


async def _notify_user_ticket(
    context: ContextTypes.DEFAULT_TYPE,
    row: Dict[str, Any],
    kind: str,
    question_text: Optional[str] = None,
    reply_text: Optional[str] = None,
) -> None:
    """اطلاع تیکت به کاربر؛ فقط نام ادمین پاسخ‌دهنده روی جواب می‌آید.

    هیچ اطلاعات تماس/اکانتی نمایش داده نمی‌شود (تصمیم مالک).

    اعلان پاسخ (اصلاحیه‌ی ب۴) زیرش دکمه‌ی آبی «💬 سؤال دیگه دارم»
    دارد: تیکت در وضعیت «پاسخ‌داده» باز می‌ماند و کاربر با این دکمه
    سؤال بعدی را در همان تیکت می‌پرسد؛ اگر سؤالی ندارد کاری نمی‌کند
    و بستن نهایی تیکت با ادمین است. question_text/reply_text پاسخِ
    همین نوبت‌اند (نه لزوماً اولین سؤال/پاسخ تیکت).
    """
    markup = None
    if kind == SUPPORT_ANSWERED:
        admin_name = str(row.get("replied_by_name") or "").strip()
        head = pick_text("support_answered")
        question = question_text if question_text is not None else row.get("text")
        answer = reply_text if reply_text is not None else row.get("reply_text")
        text = f"{head}\n\n🎬 سؤال تو:\n{_short(question, 300)}"
        if admin_name:
            text += f"\n\n🧑‍💼 پاسخ {admin_name}:\n{answer or ''}"
        else:
            text += f"\n\n🧑‍💼 پاسخ تیم:\n{answer or ''}"
        hint = pick_text("support_followup_hint")
        if hint:
            text += f"\n\n{hint}"
        markup = InlineKeyboardMarkup(
            [
                [
                    ib(
                        "💬 سؤال دیگه دارم",
                        callback_data=f"yuna:sup_ask:{row.get('id')}",
                        style="primary",
                    )
                ]
            ]
        )
    elif kind == SUPPORT_CLOSED:
        text = pick_text("support_closed")
    else:
        return
    try:
        await context.bot.send_message(
            row.get("user_id"), text, reply_markup=markup
        )
    except TelegramError:
        logger.debug("اطلاع تیکت پشتیبانی به کاربر نرسید", exc_info=True)


# لینک پست کانال عمومی: https://t.me/<username>/<message_id>
# (نسخه‌ی وب t.me/s/... هم پذیرفته و نرمال می‌شود؛ لینک خصوصی c/... رد است)
_POST_URL_RE = re.compile(
    r"https?://t\.me/(?:s/)?([A-Za-z][A-Za-z0-9_]{4,31})/(\d+)"
    r"(?:/\d+)?(?:[?#][^\s]*)?"
)
_POST_BARE_RE = re.compile(r"(?<![\w/])([A-Za-z][A-Za-z0-9_]{4,31})/(\d+)\b")


def _parse_done_link(text: str) -> Optional[Tuple[str, str]]:
    """استخراج لینکِ «انجام شد» از متن ادمین.

    خروجی ("post", url) برای لینک پست کانال — مثل
    https://t.me/POPAnimes/516 — یا ("group", code) برای لینک بات
    (?start=s_...) و کد خام فصل. None یعنی نامعتبر.
    """
    match = _POST_URL_RE.search(text or "")
    if match:
        return "post", f"https://t.me/{match.group(1)}/{match.group(2)}"
    match = re.search(r"[?&]start=([A-Za-z0-9_\-]+)", text or "")
    if match:
        return "group", match.group(1)
    tokens = (text or "").strip().split()
    if tokens and re.fullmatch(r"s_[A-Za-z0-9_\-]+", tokens[-1]):
        return "group", tokens[-1]
    match = _POST_BARE_RE.search(text or "")
    if match:
        return "post", f"https://t.me/{match.group(1)}/{match.group(2)}"
    return None


async def handle_admin_pending_text(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    """گیرنده‌ی متنِ لینکِ درخواست (پرامپت «انجام شد» ادمین).

    True یعنی متن مصرف شد؛ False یعنی پرامپت معلق نبود/منقضی شده است.
    """
    # پرامپت پاسخ تیکت پشتیبانی (فاز ب۴) اول بررسی می‌شود
    try:
        sup_pending = context.user_data.get(ADMIN_SUP_PENDING_KEY)
    except (AttributeError, TypeError):
        sup_pending = None
    if isinstance(sup_pending, dict):
        if float(sup_pending.get("expires") or 0) < time.time():
            context.user_data.pop(ADMIN_SUP_PENDING_KEY, None)
        else:
            message = update.effective_message
            if not message or not (message.text or ""):
                return True
            reply_text = message.text.strip()
            if not reply_text:
                await message.reply_text(
                    "پاسخ خالیه ✍️ یه چیزی بنویس یا انصراف رو بزن."
                )
                return True
            context.user_data.pop(ADMIN_SUP_PENDING_KEY, None)
            ticket_id = int(sup_pending.get("ticket_id") or 0)
            row = db.get_support_ticket(ticket_id)
            if row and str(row.get("status") or "") != SUPPORT_CLOSED:
                # سؤال هدف: همان که ادمین از لیست انتخاب کرده؛ اگر
                # پرامپت قدیمی بی‌هدف است، آخرین سؤالِ بی‌پاسخ (وگرنه
                # آخرین سؤال برای پاسخِ دوباره در وضعیت پاسخ‌داده).
                messages = db.get_support_messages(ticket_id)
                user_messages, _replies, pending_ids = (
                    _support_thread(messages)
                )
                target = None
                # توجه: message_id در pending، شناسه‌ی پیام پنل است؛
                # شناسه‌ی سؤال در کلید جداگانه‌ی question_id نگه داشته می‌شود.
                wanted = sup_pending.get("question_id")
                if wanted:
                    for message in user_messages:
                        if int(message.get("id") or 0) == int(wanted):
                            target = message
                            break
                if target is None and user_messages:
                    pending_msgs = [
                        m
                        for m in user_messages
                        if m.get("id") in pending_ids
                    ]
                    target = pending_msgs[-1] if pending_msgs else user_messages[-1]
                admin = update.effective_user
                answered_ok = False
                question_text = None
                if target is not None:
                    question_text = str(target.get("text") or "")
                    answered_ok = db.answer_support_question(
                        ticket_id,
                        int(target.get("id") or 0),
                        reply_text,
                        admin_id=admin.id if admin else sup_pending.get("admin_id"),
                        admin_name=_admin_display_name(admin),
                    )
                else:
                    # تیکتِ قدیمیِ بدون نخ: رابط سازگار سؤال را می‌سازد.
                    answered_ok = db.answer_support_ticket(
                        ticket_id,
                        reply_text,
                        admin_id=admin.id if admin else sup_pending.get("admin_id"),
                        admin_name=_admin_display_name(admin),
                    )
                if answered_ok:
                    answered_row = db.get_support_ticket(ticket_id) or row
                    await _notify_user_ticket(
                        context,
                        answered_row,
                        SUPPORT_ANSWERED,
                        question_text=question_text,
                        reply_text=reply_text,
                    )
                    await _render_support_detail(
                        context,
                        sup_pending.get("chat_id"),
                        ticket_id,
                        sup_pending.get("panel_message_id")
                        or sup_pending.get("message_id"),
                    )
            return True

    # پرامپت سال جاری (فاز ۳ اصلاحیه) قبل از بقیه
    try:
        curseason_pending = context.user_data.get(ADMIN_CURSEASON_PENDING_KEY)
    except (AttributeError, TypeError):
        curseason_pending = None
    if isinstance(curseason_pending, dict):
        if float(curseason_pending.get("expires") or 0) < time.time():
            context.user_data.pop(ADMIN_CURSEASON_PENDING_KEY, None)
        else:
            return await _handle_curseason_pending_text(
                update, context, curseason_pending
            )

    # پرامپت متن دستی روز پخش (فاز ۳ اصلاحیه) قبل از بقیه
    try:
        season_pending = context.user_data.get(ADMIN_SEASON_PENDING_KEY)
    except (AttributeError, TypeError):
        season_pending = None
    if isinstance(season_pending, dict):
        if float(season_pending.get("expires") or 0) < time.time():
            context.user_data.pop(ADMIN_SEASON_PENDING_KEY, None)
        else:
            return await _handle_season_pending_text(
                update, context, season_pending
            )

    # پرامپت پک پست ویژه (فاز ۲ اصلاحیه) قبل از پرامپت لینک درخواست
    try:
        feat_pending = context.user_data.get(ADMIN_FEAT_PENDING_KEY)
    except (AttributeError, TypeError):
        feat_pending = None
    if isinstance(feat_pending, dict):
        if float(feat_pending.get("expires") or 0) < time.time():
            context.user_data.pop(ADMIN_FEAT_PENDING_KEY, None)
        else:
            return await _handle_feat_pending_text(
                update, context, feat_pending
            )

    try:
        pending = context.user_data.get(ADMIN_PENDING_KEY)
    except (AttributeError, TypeError):
        return False
    if not isinstance(pending, dict):
        return False
    if float(pending.get("expires") or 0) < time.time():
        context.user_data.pop(ADMIN_PENDING_KEY, None)
        return False

    message = update.effective_message
    if not message or not (message.text or ""):
        return True

    parsed = _parse_done_link(message.text)
    share_code: Optional[str] = None
    if parsed:
        kind, value = parsed
        if kind == "post":
            share_code = value
        else:
            link = db.get_group_link(value)
            if link and link.get("status") in (None, "active"):
                share_code = value
    if not share_code:
        await message.reply_text(
            "این لینک معتبر نبود 🎬\n"
            "لینک پست کانال (مثل https://t.me/POPAnimes/516) "
            "یا لینک/کد فصل (s_...) را بفرست، "
            "یا دکمه‌ی «بدون لینک ثبت کن» را بزن."
        )
        return True

    context.user_data.pop(ADMIN_PENDING_KEY, None)
    request_id = int(pending.get("req_id") or 0)
    row = db.get_anime_request(request_id)
    if not row or str(row.get("status") or "") != REQUEST_PENDING:
        return True
    admin = update.effective_user
    if db.set_anime_request_status(
        request_id,
        REQUEST_DONE,
        handled_by=admin.id if admin else pending.get("admin_id"),
        handled_by_name=_admin_display_name(admin),
        share_code=share_code,
    ):
        done_row = db.get_anime_request(request_id) or row
        await _notify_user(context, done_row, share_code=share_code)
        await _render_detail(
            context,
            pending.get("chat_id"),
            request_id,
            pending.get("message_id"),
        )
    return True


# ---------------------------------------------------------------------------
# پک‌های پست ویژه کانال (فاز ۲ اصلاحیه: در هاب یونا + ویرایش هر پارت +
# شیوه انتخاب پک برای پیشنهاد گاه‌به‌گاه)
# ---------------------------------------------------------------------------
FEAT_MODES = (
    ("random", "🎲 تصادفی از همهٔ پک‌های فعال"),
    ("selected", "⭐ فقط پک‌های منتخب"),
    ("pinned", "📌 یک پک مشخص"),
)


def _feat_mode_label(mode: str) -> str:
    for token, label in FEAT_MODES:
        if token == mode:
            return label
    return FEAT_MODES[0][1]


def _feat_view(context) -> Dict[str, Any]:
    try:
        view = context.user_data.get(ADMIN_FEAT_VIEW_KEY)
    except (AttributeError, TypeError):
        view = None
    if not isinstance(view, dict):
        view = {}
    return view


def _feat_page(context) -> int:
    try:
        return max(0, int(_feat_view(context).get("page") or 0))
    except (TypeError, ValueError):
        return 0


def _set_feat_page(context, page: int) -> None:
    try:
        view = dict(_feat_view(context))
        view["page"] = max(0, int(page))
        context.user_data[ADMIN_FEAT_VIEW_KEY] = view
    except (AttributeError, TypeError):
        pass


def _feat_pin_page(context) -> int:
    try:
        return max(0, int(_feat_view(context).get("pin_page") or 0))
    except (TypeError, ValueError):
        return 0


def _set_feat_pin_page(context, page: int) -> None:
    try:
        view = dict(_feat_view(context))
        view["pin_page"] = max(0, int(page))
        context.user_data[ADMIN_FEAT_VIEW_KEY] = view
    except (AttributeError, TypeError):
        pass


def _feat_escape(text: Any) -> str:
    return html.escape(str(text or ""))


def _feat_clamp_page(page: int) -> int:
    pages = max(1, -(-db.count_featured_packs() // FEAT_PAGE_SIZE))
    return min(max(0, page), pages - 1)


def _feat_list_text(page: int) -> str:
    page = _feat_clamp_page(page)
    total_pages = max(1, -(-db.count_featured_packs() // FEAT_PAGE_SIZE))
    packs = db.list_featured_packs(page)
    settings = db.featured_pick_settings()
    lines = [
        "📨 <b>پست‌های ویژهٔ کانال</b>",
        "این پک‌ها گاهی در پیام گاه‌به‌گاهِ یونا به کاربرها پیشنهاد می‌شوند.",
        f"🎲 شیوهٔ انتخاب: {html.escape(_feat_mode_label(settings['mode']))}",
        f"📊 درصد ارسال پیشنهاد ویژه: {db.featured_suggestion_percent()}٪",
    ]
    if settings["mode"] == "pinned" and settings["pinned_id"]:
        pinned = db.get_featured_pack(int(settings["pinned_id"]))
        if pinned:
            lines.append(
                f"📌 پک مشخص: {_feat_escape(pinned.get('title'))}"
            )
    lines += [
        f"📄 صفحه {page + 1} از {total_pages}",
        "",
    ]
    if not packs:
        lines.append("هنوز پکی ثبت نشده است.")
    for offset, pack in enumerate(packs):
        idx = page * FEAT_PAGE_SIZE + offset + 1
        icon = "🟢" if pack["status"] == "active" else "🔴"
        star = " ⭐" if int(pack.get("is_selected") or 0) else ""
        lines.append(
            f"{idx}. {icon}{star} {_feat_escape(pack['title'])}"
            f" — 🏷 {_feat_escape(pack.get('category') or '—')}"
            f" — 📚 {pack['parts_count']} پارت"
            f" — 💬 {int(pack.get('messages_count') or 0)}"
            f" — 🎨 {int(pack.get('stickers_count') or 0)} استیکر"
        )
    return "\n".join(lines)


def _feat_list_keyboard(page: int) -> InlineKeyboardMarkup:
    page = _feat_clamp_page(page)
    total_pages = max(1, -(-db.count_featured_packs() // FEAT_PAGE_SIZE))
    rows = []
    for pack in db.list_featured_packs(page):
        icon = "🟢" if pack["status"] == "active" else "🔴"
        star = "⭐ " if int(pack.get("is_selected") or 0) else ""
        rows.append(
            [
                ib(
                    f"{icon} {star}{_short(pack['title'], 30)}"
                    f" ({pack['parts_count']} پارت)",
                    callback_data=f"yadmin:feat_view:{pack['id']}",
                    style="primary",
                )
            ]
        )
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib("⬅️ قبلی", callback_data=f"yadmin:feat_page:{page - 1}")
            )
        nav.append(
            ib(f"📄 {page + 1}/{total_pages}",
               callback_data=f"yadmin:feat_page:{page}")
        )
        if page < total_pages - 1:
            nav.append(
                ib("بعدی ➡️", callback_data=f"yadmin:feat_page:{page + 1}")
            )
        rows.append(nav)
    rows.append(
        [
            ib("➕ پک تازه", callback_data="yadmin:feat_new", style="success"),
            ib("🎲 شیوهٔ انتخاب پک", callback_data="yadmin:feat_mode",
               style="primary"),
        ]
    )
    rows.append(
        [
            ib(
                f"📊 درصد پیشنهاد: {db.featured_suggestion_percent()}٪",
                callback_data="yadmin:feat_pct",
                style="primary",
            )
        ]
    )
    rows.append([ib("🔙 بازگشت به بخش یونا", callback_data="yadmin:home")])
    return InlineKeyboardMarkup(rows)


def _feat_detail_text(pack: Dict[str, Any]) -> str:
    parts = db.get_featured_parts(int(pack["id"]))
    status_text = "فعال ✅" if pack["status"] == "active" else "غیرفعال 🔴"
    star_text = "بله ⭐" if int(pack.get("is_selected") or 0) else "نه"
    settings = db.featured_pick_settings()
    lines = [
        "📨 <b>جزئیات پک پست ویژه</b>",
        "",
        f"📛 اسم گروهی: {_feat_escape(pack['title'])}",
        f"🏷 دسته: {_feat_escape(pack.get('category') or '—')}",
        f"📊 وضعیت: {status_text}",
        f"⭐ منتخب: {star_text}",
        f"📚 تعداد پارت: {len(parts)}",
    ]
    _extras = db.featured_pack_extras(int(pack["id"]))
    lines.append(
        f"💬 پیام پیشنهاد اختصاصی این پک: {_extras['messages']} تا"
        + (
            " (تصادفی یکی فرستاده می‌شود)"
            if _extras["messages"]
            else " (هنوز اختصاصی ندارد؛ متن عمومی یونا می‌رود)"
        )
    )
    lines.append(
        f"🏷 استیکر این پک: {_extras['stickers']} استیکر"
        f" در {_extras['categories']} دسته"
    )
    if (
        settings["mode"] == "pinned"
        and int(settings["pinned_id"] or 0) == int(pack["id"])
    ):
        lines.append("📌 این پک، پکِ مشخصِ پیشنهادهاست")
    lines += ["", "پارت‌ها (برای ویرایش/حذف روی هر پارت بزن):"]
    if not parts:
        lines.append("هنوز پارتی ندارد — با «افزودن پارت» شروع کن.")
    for part in parts:
        lines.append(
            f"{part['part_order']}. {_feat_escape(part['title'])}"
        )
        lines.append(f"   <code>{_feat_escape(part['url'])}</code>")
    return "\n".join(lines)


def _feat_detail_keyboard(
    pack: Dict[str, Any], parts: list
) -> InlineKeyboardMarkup:
    pack_id = int(pack["id"])
    active = pack["status"] == "active"
    selected = int(pack.get("is_selected") or 0) > 0
    rows = []
    for part in parts:
        rows.append(
            [
                ib(
                    f"✏️ پارت {part['part_order']}: {_short(part['title'], 26)}",
                    callback_data=f"yadmin:feat_part:{part['id']}",
                    style="primary",
                )
            ]
        )
    rows.append(
        [
            ib(
                "🚫 غیرفعال کن" if active else "✅ فعال کن",
                callback_data=f"yadmin:feat_toggle:{pack_id}",
                style="danger" if active else "success",
            ),
            ib(
                "⭐ منتخب کن" if not selected else "⭐ منتخب است ✅",
                callback_data=f"yadmin:feat_sel:{pack_id}",
                style="success" if selected else "primary",
            ),
        ]
    )
    rows.append(
        [
            ib("✏️ تغییر اسم گروهی",
               callback_data=f"yadmin:feat_rename:{pack_id}",
               style="primary"),
            ib("🏷 تغییر دسته",
               callback_data=f"yadmin:feat_cat:{pack_id}",
               style="primary"),
        ]
    )
    _extras = db.featured_pack_extras(pack_id)
    rows.append(
        [
            ib(f"🏷️ استیکرهای پک ({_extras['stickers']})",
               callback_data=f"yadmin:feat_stickers:{pack_id}",
               style="primary"),
            ib(f"💬 پیام‌های پیشنهاد ({_extras['messages']})",
               callback_data=f"yadmin:feat_msgs:{pack_id}",
               style="primary"),
        ]
    )
    rows.append(
        [
            ib("➕ افزودن پارت",
               callback_data=f"yadmin:feat_addpart:{pack_id}",
               style="success"),
            ib("🗑️ حذف پک",
               callback_data=f"yadmin:feat_del:{pack_id}",
               style="danger"),
        ]
    )
    rows.append([ib("🔙 بازگشت به فهرست", callback_data="yadmin:feat")])
    return InlineKeyboardMarkup(rows)


def _feat_part_text(pack: Dict[str, Any], part: Dict[str, Any]) -> str:
    total = len(db.get_featured_parts(int(pack["id"])))
    return "\n".join(
        [
            "📄 <b>ویرایش پارت</b>",
            "",
            f"📨 پک: {_feat_escape(pack['title'])}",
            f"🔢 پارت {part['part_order']} از {total}",
            f"📛 اسم پارت: {_feat_escape(part['title'])}",
            f"🔗 لینک: <code>{_feat_escape(part['url'])}</code>",
        ]
    )


def _feat_part_keyboard(
    pack_id: int, part_id: int
) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                ib("✏️ تغییر اسم پارت",
                   callback_data=f"yadmin:feat_part_title:{part_id}",
                   style="primary"),
                ib("🔗 تغییر لینک پارت",
                   callback_data=f"yadmin:feat_part_link:{part_id}",
                   style="primary"),
            ],
            [
                ib("🗑️ حذف این پارت",
                   callback_data=f"yadmin:feat_part_del:{part_id}",
                   style="danger")
            ],
            [
                ib("🔙 بازگشت به پک",
                   callback_data=f"yadmin:feat_view:{pack_id}")
            ],
        ]
    )


def _feat_cat_keyboard(back_callback: str) -> InlineKeyboardMarkup:
    rows = [
        [
            ib(cat, callback_data=f"yadmin:feat_catset:{cat}",
               style="primary")
        ]
        for cat in FEAT_DEFAULT_CATEGORIES
    ]
    rows.append(
        [ib("✏️ دستهٔ تازه", callback_data="yadmin:feat_catcustom",
            style="success")]
    )
    rows.append([ib("🔙 بازگشت", callback_data=back_callback)])
    return InlineKeyboardMarkup(rows)


def _feat_mode_text() -> str:
    settings = db.featured_pick_settings()
    lines = [
        "🎲 <b>شیوهٔ انتخاب پک برای پیشنهاد</b>",
        "",
        "وقتی پیام گاه‌به‌گاه یونا قرار است پست ویژه‌ای پیشنهاد بدهد، کدام پک برود؟",
        "",
        f"فعلی: {_feat_escape(_feat_mode_label(settings['mode']))}",
    ]
    if settings["mode"] == "pinned" and settings["pinned_id"]:
        pinned = db.get_featured_pack(int(settings["pinned_id"]))
        if pinned:
            lines.append(
                f"📌 پک مشخص: {_feat_escape(pinned.get('title'))}"
            )
        else:
            lines.append("📌 هنوز پکی مشخص نشده است.")
    lines += [
        "",
        "«فقط منتخب‌ها» یعنی فقط پک‌هایی که در جزئیاتشان ⭐ منتخب شده‌اند.",
        "در همهٔ حالت‌ها پکِ دیده‌شده برای همان کاربر دوباره نمی‌رود.",
    ]
    return "\n".join(lines)


def _feat_mode_keyboard() -> InlineKeyboardMarkup:
    settings = db.featured_pick_settings()
    mode = settings["mode"]
    rows = []
    for token, label in FEAT_MODES:
        mark = " ✅" if token == mode else ""
        rows.append(
            [
                ib(
                    f"{label}{mark}",
                    callback_data=f"yadmin:feat_modeset:{token}",
                    style="success" if token == mode else "primary",
                )
            ]
        )
    rows.append([ib("🔙 بازگشت به فهرست پک‌ها", callback_data="yadmin:feat")])
    return InlineKeyboardMarkup(rows)


def _feat_pinpick_text(page: int) -> str:
    pages = max(1, -(-db.count_featured_packs() // FEAT_PAGE_SIZE))
    return "\n".join(
        [
            "📌 <b>پک مشخص را انتخاب کن</b>",
            "",
            "از این به بعد در پیام‌های گاه‌به‌گاه فقط همین پک پیشنهاد می‌شود "
            "(به کاربری که قبلاً دیده‌اش نمی‌رود).",
            f"📄 صفحه {min(max(0, page), pages - 1) + 1} از {pages}",
        ]
    )


def _feat_pinpick_keyboard(page: int) -> InlineKeyboardMarkup:
    pages = max(1, -(-db.count_featured_packs() // FEAT_PAGE_SIZE))
    page = min(max(0, page), pages - 1)
    settings = db.featured_pick_settings()
    pinned_id = int(settings["pinned_id"] or 0)
    rows = []
    for pack in db.list_featured_packs(page):
        icon = "🟢" if pack["status"] == "active" else "🔴"
        mark = " 📌" if int(pack["id"]) == pinned_id else ""
        rows.append(
            [
                ib(
                    f"{icon} {_short(pack['title'], 32)}{mark}",
                    callback_data=f"yadmin:feat_pinset:{pack['id']}",
                    style="primary",
                )
            ]
        )
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(
                ib("⬅️ قبلی", callback_data=f"yadmin:feat_pinpage:{page - 1}")
            )
        nav.append(
            ib(f"📄 {page + 1}/{pages}",
               callback_data=f"yadmin:feat_pinpage:{page}")
        )
        if page < pages - 1:
            nav.append(
                ib("بعدی ➡️", callback_data=f"yadmin:feat_pinpage:{page + 1}")
            )
        rows.append(nav)
    rows.append(
        [ib("🔙 بازگشت به شیوهٔ انتخاب", callback_data="yadmin:feat_mode")]
    )
    return InlineKeyboardMarkup(rows)


def _feat_prompt_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[ib("❌ انصراف", callback_data="yadmin:feat_cancel", style="danger")]]
    )


async def _render_feat_list(context, chat_id, page, message_id=None) -> None:
    page = _feat_clamp_page(page)
    _set_feat_page(context, page)
    await _render(
        context, chat_id,
        _feat_list_text(page), _feat_list_keyboard(page), message_id,
    )


async def _render_feat_detail(context, chat_id, pack_id, message_id=None) -> None:
    pack = db.get_featured_pack(int(pack_id))
    if not pack:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return
    parts = db.get_featured_parts(int(pack_id))
    await _render(
        context, chat_id,
        _feat_detail_text(pack), _feat_detail_keyboard(pack, parts), message_id,
    )


async def _render_feat_part(context, chat_id, part_id, message_id=None) -> None:
    part = db.get_featured_part(int(part_id))
    if not part:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return
    pack = db.get_featured_pack(int(part["pack_id"])) or {}
    await _render(
        context, chat_id,
        _feat_part_text(pack, part),
        _feat_part_keyboard(int(part["pack_id"]), int(part_id)),
        message_id,
    )


async def _render_feat_mode(context, chat_id, message_id=None) -> None:
    await _render(
        context, chat_id, _feat_mode_text(), _feat_mode_keyboard(), message_id
    )


async def _render_feat_pinpick(context, chat_id, page, message_id=None) -> None:
    _set_feat_pin_page(context, page)
    await _render(
        context, chat_id,
        _feat_pinpick_text(page), _feat_pinpick_keyboard(page), message_id,
    )


# ---------------------------------------------------------------------------
# ۲.۰.۱: درصد ارسال پیشنهاد + استیکرها و پیام‌های اختصاصی هر پک
# ---------------------------------------------------------------------------
def _feat_pct_text() -> str:
    percent = db.featured_suggestion_percent()
    return "\n".join(
        [
            "📊 <b>درصد ارسال پیشنهاد پست ویژه</b>",
            "",
            "از هر پیام گاه‌به‌گاهِ یونا، با این درصد «پیشنهاد پست ویژه» "
            "فرستاده می‌شود و بقیه متن‌های چرخان‌اند "
            "(فقط وقتی پک فعالِ ندیده‌شده برای کاربر باشد).",
            "",
            f"فعلی: {percent}٪",
        ]
    )


def _feat_pct_keyboard() -> InlineKeyboardMarkup:
    current = db.featured_suggestion_percent()
    rows = []
    presets = [0, 10, 25, 50, 75, 100]
    for i in range(0, len(presets), 3):
        row = []
        for value in presets[i:i + 3]:
            mark = " ✅" if value == current else ""
            row.append(
                ib(
                    f"{value}٪{mark}",
                    callback_data=f"yadmin:feat_pctset:{value}",
                    style="success" if value == current else "primary",
                )
            )
        rows.append(row)
    rows.append([ib("🔙 بازگشت به فهرست پک‌ها", callback_data="yadmin:feat")])
    return InlineKeyboardMarkup(rows)


def _feat_stickers_text(pack: Dict[str, Any], categories: list) -> str:
    lines = [
        "🏷️ <b>استیکرهای این پک</b>",
        "",
        f"📨 {_feat_escape(pack.get('title') or 'پک')}",
        "",
        "وقتی یونا این پک را پیشنهاد می‌دهد، یکی از استیکرهای این "
        "دسته‌ها (تصادفی) قبل از پیام پیشنهاد فرستاده می‌شود. "
        "برای دیدن/افزودن/حذف استیکرهای هر دسته روش بزن:",
    ]
    if not categories:
        lines.append("")
        lines.append("هنوز دستهٔ استیکری ثبت نشده است.")
    for idx, cat in enumerate(categories, start=1):
        lines.append(
            f"{idx}. {_feat_escape(cat['name'])}"
            f" — {int(cat.get('stickers_count') or 0)} استیکر"
        )
    return "\n".join(lines)


def _feat_stickers_keyboard(
    pack_id: int, categories: list
) -> InlineKeyboardMarkup:
    rows = []
    for cat in categories:
        rows.append(
            [
                ib(
                    f"🏷 {_short(cat['name'], 24)}"
                    f" ({int(cat.get('stickers_count') or 0)} استیکر)",
                    callback_data=f"yadmin:feat_stcat:{cat['id']}",
                    style="primary",
                )
            ]
        )
    rows.append(
        [
            ib(
                "➕ دستهٔ تازه",
                callback_data=f"yadmin:feat_stcat_new:{pack_id}",
                style="success",
            )
        ]
    )
    rows.append(
        [ib("🔙 بازگشت به پک", callback_data=f"yadmin:feat_view:{pack_id}")]
    )
    return InlineKeyboardMarkup(rows)


def _feat_stcat_text(
    pack: Dict[str, Any], category: Dict[str, Any], stickers: list
) -> str:
    lines = [
        "🏷️ <b>دستهٔ استیکر پک</b>",
        "",
        f"📨 {_feat_escape(pack.get('title') or 'پک')}",
        f"🏷 دسته: {_feat_escape(category.get('name') or '—')}",
        f"🎨 تعداد استیکر: {len(stickers)}",
        "",
    ]
    if not stickers:
        lines.append("هنوز استیکری ندارد — با «افزودن استیکر» شروع کن.")
    else:
        lines.append("برای حذف هر استیکر روی دکمه‌اش بزن:")
        for idx, st in enumerate(stickers, start=1):
            lines.append(
                f"{idx}. <code>{_feat_escape(st['file_id'][:24])}</code>"
            )
    return "\n".join(lines)


def _feat_stcat_keyboard(
    pack_id: int, category_id: int, stickers: list
) -> InlineKeyboardMarkup:
    rows = []
    for idx, st in enumerate(stickers, start=1):
        rows.append(
            [
                ib(
                    f"🗑️ حذف استیکر {idx}",
                    callback_data=f"yadmin:feat_stdel:{st['id']}",
                    style="danger",
                )
            ]
        )
    rows.append(
        [
            ib(
                "➕ افزودن استیکر",
                callback_data=f"yadmin:feat_stadd:{category_id}",
                style="success",
            ),
            ib(
                "🗑️ حذف دسته",
                callback_data=f"yadmin:feat_stcat_del:{category_id}",
                style="danger",
            ),
        ]
    )
    rows.append(
        [
            ib(
                "🔙 بازگشت به استیکرها",
                callback_data=f"yadmin:feat_stickers:{pack_id}",
            )
        ]
    )
    return InlineKeyboardMarkup(rows)


def _feat_msgs_text(pack: Dict[str, Any], messages: list) -> str:
    lines = [
        "💬 <b>پیام‌های پیشنهاد این پک</b>",
        "",
        f"📨 {_feat_escape(pack.get('title') or 'پک')}",
        "",
        "وقتی یونا این پک را پیشنهاد می‌دهد، یکی از این پیام‌ها (تصادفی) "
        "بالای پیشنهاد می‌رود. اگر هیچ پیامی نباشد، متن‌های عمومیِ "
        "«پیشنهاد پست ویژه» یونا استفاده می‌شود.",
    ]
    if not messages:
        lines.append("")
        lines.append("هنوز پیام اختصاصی ندارد.")
    for idx, msg in enumerate(messages, start=1):
        lines.append("")
        lines.append(f"{idx}. {_feat_escape(msg['text'])}")
    return "\n".join(lines)


def _feat_msgs_keyboard(
    pack_id: int, messages: list
) -> InlineKeyboardMarkup:
    rows = []
    for idx, msg in enumerate(messages, start=1):
        rows.append(
            [
                ib(
                    f"🗑️ حذف پیام {idx}: {_short(msg['text'], 24)}",
                    callback_data=f"yadmin:feat_msgdel:{msg['id']}",
                    style="danger",
                )
            ]
        )
    rows.append(
        [
            ib(
                "➕ پیام تازه",
                callback_data=f"yadmin:feat_msg_new:{pack_id}",
                style="success",
            )
        ]
    )
    rows.append(
        [ib("🔙 بازگشت به پک", callback_data=f"yadmin:feat_view:{pack_id}")]
    )
    return InlineKeyboardMarkup(rows)


async def _render_feat_pct(context, chat_id, message_id=None) -> None:
    await _render(
        context, chat_id, _feat_pct_text(), _feat_pct_keyboard(), message_id
    )


async def _render_feat_stickers(
    context, chat_id, pack_id, message_id=None
) -> None:
    pack = db.get_featured_pack(int(pack_id))
    if not pack:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return
    categories = db.list_featured_sticker_categories(int(pack_id))
    await _render(
        context, chat_id,
        _feat_stickers_text(pack, categories),
        _feat_stickers_keyboard(int(pack_id), categories),
        message_id,
    )


async def _render_feat_stcat(
    context, chat_id, category_id, message_id=None
) -> None:
    category = db.get_featured_sticker_category(int(category_id))
    if not category:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return
    pack = db.get_featured_pack(int(category["pack_id"])) or {}
    stickers = db.get_featured_stickers(int(category_id))
    await _render(
        context, chat_id,
        _feat_stcat_text(pack, category, stickers),
        _feat_stcat_keyboard(
            int(category["pack_id"]), int(category_id), stickers
        ),
        message_id,
    )


async def _render_feat_msgs(
    context, chat_id, pack_id, message_id=None
) -> None:
    pack = db.get_featured_pack(int(pack_id))
    if not pack:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return
    messages = db.get_featured_messages(int(pack_id))
    await _render(
        context, chat_id,
        _feat_msgs_text(pack, messages),
        _feat_msgs_keyboard(int(pack_id), messages),
        message_id,
    )


async def _start_feat_pending(
    context, chat_id, message_id, pending: Dict[str, Any], prompt_text: str
) -> None:
    pending = dict(pending)
    pending.update(
        {
            "chat_id": chat_id,
            "message_id": message_id,
            "expires": time.time() + PENDING_TTL,
        }
    )
    try:
        context.user_data[ADMIN_FEAT_PENDING_KEY] = pending
    except (AttributeError, TypeError):
        pass
    await _render(context, chat_id, prompt_text, _feat_prompt_keyboard(), message_id)


def _clear_feat_pending(context) -> None:
    try:
        context.user_data.pop(ADMIN_FEAT_PENDING_KEY, None)
    except (AttributeError, TypeError):
        pass


async def _render_feat_back(context, chat_id, message_id, pending) -> None:
    """بازگشت از پرامپت لغوشده: پارت ← پک ← فهرست."""
    pending = pending or {}
    if pending.get("back") == "stickers" and pending.get("pack_id"):
        await _render_feat_stickers(context, chat_id, pending["pack_id"], message_id)
    elif pending.get("back") == "stcat" and pending.get("cat_id"):
        await _render_feat_stcat(context, chat_id, pending["cat_id"], message_id)
    elif pending.get("back") == "msgs" and pending.get("pack_id"):
        await _render_feat_msgs(context, chat_id, pending["pack_id"], message_id)
    elif pending.get("part_id"):
        await _render_feat_part(context, chat_id, pending["part_id"], message_id)
    elif pending.get("pack_id"):
        await _render_feat_detail(context, chat_id, pending["pack_id"], message_id)
    else:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)


async def _feat_finish_category(
    context, chat_id, message_id, pending, category: str, admin_id
) -> None:
    """ثبت دسته؛ در حالت ساخت، پک ساخته و پرامپت پارت اول شروع می‌شود."""
    if pending.get("mode") == "create":
        title = str(pending.get("title") or "").strip()
        if not title:
            _clear_feat_pending(context)
            await _render_feat_list(context, chat_id, 0, message_id)
            return
        pack_id = db.create_featured_pack(title, category, admin_id)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "part_title_new",
                "mode": "create",
                "pack_id": pack_id,
            },
            "📨 اسم پارت اول را بفرست:\n\n"
            "مثلاً «پارت ۱: معرفی» یا «قسمت اول».\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return
    pack_id = pending.get("pack_id")
    if pack_id:
        db.update_featured_pack(int(pack_id), category=category)
    _clear_feat_pending(context)
    if pack_id:
        await _render_feat_detail(context, chat_id, int(pack_id), message_id)
    else:
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)


_FEAT_CANCEL_WORDS = ("لغو", "انصراف", "بیخیال")


async def _handle_feat_pending_text(update, context, pending) -> bool:
    """گام‌های متنی ساخت/ویرایش پک ویژه در هاب یونا. True یعنی مصرف شد."""
    message = update.effective_message
    chat_id = pending.get("chat_id")
    message_id = pending.get("message_id")
    step = str(pending.get("step") or "")

    # ۲.۰.۱: افزودن استیکر به دستهٔ پک — پیامِ خودِ استیکر (فوروارد) متن ندارد
    if step == "feat_sticker_add" and message is not None:
        sticker = getattr(message, "sticker", None)
        file_id = str(getattr(sticker, "file_id", "") or "").strip()
        if not file_id and (message.text or ""):
            _t = message.text.strip()
            if (
                _t not in _FEAT_CANCEL_WORDS
                and len(_t) <= 300
                and not any(ch.isspace() for ch in _t)
            ):
                file_id = _t
        if file_id:
            pack_id = pending.get("pack_id")
            cat_id = pending.get("cat_id")
            ok = bool(
                pack_id
                and cat_id
                and db.add_featured_sticker(
                    int(pack_id), int(cat_id), file_id
                )
            )
            _clear_feat_pending(context)
            if cat_id:
                await _render_feat_stcat(
                    context, chat_id, int(cat_id), message_id
                )
            elif pack_id:
                await _render_feat_stickers(
                    context, chat_id, int(pack_id), message_id
                )
            else:
                await _render_feat_list(
                    context, chat_id, _feat_page(context), message_id
                )
            return True
        # استیکر/آیدی معتبر نیست: اگر متن لغو بود مسیر متن پایین لغوش می‌کند،
        # وگرنه همین‌جا راهنمایی می‌شود (پرامپت دست‌نخورده می‌ماند).

    if not message or not (message.text or ""):
        return True
    text = message.text.strip()

    if text in _FEAT_CANCEL_WORDS:
        _clear_feat_pending(context)
        await _render_feat_back(context, chat_id, message_id, pending)
        return True

    def _refresh() -> Dict[str, Any]:
        fresh = dict(pending)
        fresh["expires"] = time.time() + PENDING_TTL
        try:
            context.user_data[ADMIN_FEAT_PENDING_KEY] = fresh
        except (AttributeError, TypeError):
            pass
        return fresh

    if step == "feat_sticker_add":
        await message.reply_text(
            "❌ یک استیکر را فوروارد کن یا file_id آن را بنویس."
        )
        return True

    if step == "name":
        if not text or len(text) > 80:
            await message.reply_text(
                "❌ اسم باید بین ۱ تا ۸۰ نویسه باشد — دوباره بفرست."
            )
            return True
        fresh = _refresh()
        fresh["title"] = text
        fresh["mode"] = "create"
        fresh["step"] = "cat"
        try:
            context.user_data[ADMIN_FEAT_PENDING_KEY] = fresh
        except (AttributeError, TypeError):
            pass
        await _render(
            context, chat_id,
            "🏷 دستهٔ پک را انتخاب کن:\n\n"
            "یکی از دسته‌های آماده را بزن یا دستهٔ تازه بساز.",
            _feat_cat_keyboard("yadmin:feat"), message_id,
        )
        return True

    if step == "cat_custom":
        if not text or len(text) > 40:
            await message.reply_text(
                "❌ اسم دسته باید بین ۱ تا ۴۰ نویسه باشد — دوباره بفرست."
            )
            return True
        admin = update.effective_user
        await _feat_finish_category(
            context, chat_id, message_id, pending, text,
            admin.id if admin else 0,
        )
        return True

    if step == "rename":
        if not text or len(text) > 80:
            await message.reply_text(
                "❌ اسم باید بین ۱ تا ۸۰ نویسه باشد — دوباره بفرست."
            )
            return True
        pack_id = pending.get("pack_id")
        if pack_id:
            db.update_featured_pack(int(pack_id), title=text)
        _clear_feat_pending(context)
        if pack_id:
            await _render_feat_detail(context, chat_id, int(pack_id), message_id)
        else:
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return True

    if step == "part_title_new":
        if not text or len(text) > 100:
            await message.reply_text(
                "❌ اسم پارت باید بین ۱ تا ۱۰۰ نویسه باشد — دوباره بفرست."
            )
            return True
        fresh = _refresh()
        fresh["part_title"] = text
        fresh["step"] = "part_link_new"
        try:
            context.user_data[ADMIN_FEAT_PENDING_KEY] = fresh
        except (AttributeError, TypeError):
            pass
        await _render(
            context, chat_id,
            "🔗 حالا لینک این پارت را بفرست:\n"
            "لینک پست کانال (https://t.me/...) یا لینک پیام کانال.\n\n"
            "برای انصراف «لغو» را بفرست.",
            _feat_prompt_keyboard(), message_id,
        )
        return True

    if step == "part_link_new":
        if not _FEAT_LINK_RE.match(text):
            await message.reply_text(
                "❌ این لینک معتبر نیست؛ لینک کامل پست/پیام کانال را بفرست "
                "(مثل https://t.me/ChannelName/123)."
            )
            return True
        url = text if text.lower().startswith(("http://", "https://")) else "https://" + text
        pack_id = pending.get("pack_id")
        title = str(pending.get("part_title") or "").strip()
        if pack_id and title:
            db.add_featured_part(int(pack_id), title, url)
        _clear_feat_pending(context)
        if pack_id:
            await _render_feat_detail(context, chat_id, int(pack_id), message_id)
        else:
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return True

    if step == "part_title_edit":
        if not text or len(text) > 100:
            await message.reply_text(
                "❌ اسم پارت باید بین ۱ تا ۱۰۰ نویسه باشد — دوباره بفرست."
            )
            return True
        part_id = pending.get("part_id")
        if part_id:
            db.update_featured_part(int(part_id), title=text)
        _clear_feat_pending(context)
        if part_id:
            await _render_feat_part(context, chat_id, int(part_id), message_id)
        else:
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return True

    if step == "part_link_edit":
        if not _FEAT_LINK_RE.match(text):
            await message.reply_text(
                "❌ این لینک معتبر نیست؛ لینک کامل پست/پیام کانال را بفرست "
                "(مثل https://t.me/ChannelName/123)."
            )
            return True
        url = text if text.lower().startswith(("http://", "https://")) else "https://" + text
        part_id = pending.get("part_id")
        if part_id:
            db.update_featured_part(int(part_id), url=url)
        _clear_feat_pending(context)
        if part_id:
            await _render_feat_part(context, chat_id, int(part_id), message_id)
        else:
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return True

    if step == "feat_stcat_name":
        if not text or len(text) > 40:
            await message.reply_text(
                "❌ اسم دسته باید بین ۱ تا ۴۰ نویسه باشد — دوباره بفرست."
            )
            return True
        pack_id = pending.get("pack_id")
        if pack_id:
            db.add_featured_sticker_category(int(pack_id), text)
        _clear_feat_pending(context)
        if pack_id:
            await _render_feat_stickers(
                context, chat_id, int(pack_id), message_id
            )
        else:
            await _render_feat_list(
                context, chat_id, _feat_page(context), message_id
            )
        return True

    if step == "feat_msg_text":
        if not text or len(text) > 600:
            await message.reply_text(
                "❌ متن پیام باید بین ۱ تا ۶۰۰ نویسه باشد — دوباره بفرست."
            )
            return True
        pack_id = pending.get("pack_id")
        if pack_id:
            db.add_featured_message(int(pack_id), text)
        _clear_feat_pending(context)
        if pack_id:
            await _render_feat_msgs(context, chat_id, int(pack_id), message_id)
        else:
            await _render_feat_list(
                context, chat_id, _feat_page(context), message_id
            )
        return True

    # گام ناشناخته (مثلاً «cat» که منتظر دکمه است): بی‌اثر بمان و رد کن
    return True


# ---------------------------------------------------------------------------
# متن دستی روزهای پخش فصل (فاز ۳ اصلاحیه)
# ---------------------------------------------------------------------------
def _season_day_value(idx: int) -> str:
    idx = min(max(0, int(idx)), 7)
    return AIRING_DAYS[idx] if idx < 7 else ""


def _season_day_label(idx: int) -> str:
    idx = min(max(0, int(idx)), 7)
    return AIRING_DAYS[idx] if idx < 7 else "🕐 انیمه‌های با زمان پخش نامشخص"


async def _render_season_notes(context, chat_id, message_id=None) -> None:
    text = (
        "🗓 <b>متن روزهای پخش فصل</b>\n\n"
        "برای هر روز یک متن آزاد بنویس؛ کاربر در بخش «📺 انیمه‌های این فصل» "
        "همان متن را می‌بیند (برای انیمه‌هایی که پوشش نمی‌دهیم).\n"
        "روزهایی که 📝 دارند متن ثبت‌شده دارند."
    )
    rows = []
    labels = list(AIRING_DAYS) + ["🕐 انیمه‌های با زمان پخش نامشخص"]
    # ۲.۰.۳: دقیقاً مثل انتخاب‌گر روز پنل کاربر (season_days_keyboard) —
    # ردیف۱ آبی، ردیف۲ سبز، ردیف۳ آبی، جمعهٔ تکی سبز، نامشخص آبی.
    # (اولین دکمه در تلگرام سمت چپ است؛ جفت‌ها برعکس‌اند تا شنبه راست بیاید.)
    # جمعه (idx=6) قبلاً جا افتاده بود و رندر نمی‌شد.
    day_rows = [
        [(1, "primary"), (0, "primary")],    # شنبه راست، یکشنبه چپ
        [(3, "success"), (2, "success")],    # دوشنبه راست، سه‌شنبه چپ
        [(5, "primary"), (4, "primary")],    # چهارشنبه راست، پنجشنبه چپ
        [(6, "success")],                     # جمعه (تکی)
        [(7, "primary")],                     # نامشخص
    ]
    for pairs in day_rows:
        row = []
        for idx, style in pairs:
            has = bool(db.get_season_day_note(_season_day_value(idx)))
            row.append(
                ib(
                    f"{labels[idx]}{' 📝' if has else ''}",
                    callback_data=f"yadmin:season_note:{idx}",
                    style=style,
                )
            )
        rows.append(row)
    rows.append([ib("🔙 بازگشت به بخش یونا", callback_data="yadmin:home")])
    await _render(context, chat_id, text, InlineKeyboardMarkup(rows), message_id)


async def _render_season_note_day(context, chat_id, idx, message_id=None) -> None:
    idx = min(max(0, int(idx)), 7)
    note = db.get_season_day_note(_season_day_value(idx))
    lines = [f"🗓 <b>{_feat_escape(_season_day_label(idx))}</b>", ""]
    if note:
        lines.append(_feat_escape(note))
    else:
        lines.append("هنوز متنی ثبت نشده است.")
    rows = [
        [
            ib(
                "✏️ ویرایش متن" if note else "✏️ افزودن متن",
                callback_data=f"yadmin:season_edit:{idx}",
                style="success",
            )
        ]
    ]
    if note:
        rows.append(
            [
                ib(
                    "🗑️ حذف متن",
                    callback_data=f"yadmin:season_del:{idx}",
                    style="danger",
                )
            ]
        )
    rows.append([ib("🔙 بازگشت به روزها", callback_data="yadmin:season_notes")])
    await _render(
        context, chat_id, "\n".join(lines), InlineKeyboardMarkup(rows), message_id
    )


async def _handle_season_pending_text(update, context, pending) -> bool:
    """گیرندهٔ متن دستی روز پخش (پرامپت ویرایش متن روز در هاب)."""
    message = update.effective_message
    if not message or not (message.text or ""):
        return True
    text = message.text.strip()
    chat_id = pending.get("chat_id")
    message_id = pending.get("message_id")
    idx = pending.get("day_idx", 7)
    if text in _FEAT_CANCEL_WORDS:
        _clear_season_pending(context)
        await _render_season_note_day(context, chat_id, idx, message_id)
        return True
    if not text or len(text) > 900:
        await message.reply_text(
            "❌ متن باید بین ۱ تا ۹۰۰ نویسه باشد — دوباره بفرست یا «لغو» را بزن."
        )
        return True
    db.set_season_day_note(_season_day_value(idx), text)
    _clear_season_pending(context)
    await _render_season_note_day(context, chat_id, idx, message_id)
    return True


def _clear_season_pending(context) -> None:
    try:
        context.user_data.pop(ADMIN_SEASON_PENDING_KEY, None)
    except (AttributeError, TypeError):
        pass


# ---------------------------------------------------------------------------
# فصل و سال جاری (فاز ۳ اصلاحیه): سربرگ/پانویس بخش «انیمه‌های این فصل»
# ---------------------------------------------------------------------------
def _curseason_hub_label() -> str:
    cs = _current_season()
    if not cs:
        return ""
    return f"{cs['fa']} {cs['year']}".strip()


async def _render_curseason(context, chat_id, message_id=None) -> None:
    cs = _current_season()
    if cs:
        current_text = f"{cs['fa']} {cs['year']}".strip()
    else:
        current_text = "تنظیم نشده"
    text = (
        "❄️ <b>فصل و سال جاری</b>\n\n"
        f"فعلی: {_feat_escape(current_text)}\n\n"
        "این فصل در سربرگ «📺 انیمه‌های این فصل» پنل کاربر و پانویس "
        "متن روزهای پخش نشان داده می‌شود (مثل «زمستان ۲۰۲۷» / "
        "«☃️ Winter 2027»).\n"
        "اول فصل را انتخاب کن، بعد سال را بنویس."
    )
    rows = []
    for token, (fa, _en, emoji, _hdr) in SEASON_TOKENS.items():
        mark = " ✅" if cs and cs["token"] == token else ""
        rows.append(
            [
                ib(
                    f"{emoji} {fa}{mark}",
                    callback_data=f"yadmin:curseason_set:{token}",
                    style="success" if mark else "primary",
                )
            ]
        )
    rows.append(
        [
            ib("✏️ تغییر سال",
               callback_data="yadmin:curseason_year",
               style="primary")
        ]
    )
    if cs:
        rows.append(
            [
                ib("🗑️ پاک‌کردن تنظیم فصل و سال",
                   callback_data="yadmin:curseason_clear",
                   style="danger")
            ]
        )
    rows.append([ib("🔙 بازگشت به بخش یونا", callback_data="yadmin:home")])
    await _render(context, chat_id, text, InlineKeyboardMarkup(rows), message_id)


def _clear_curseason_pending(context) -> None:
    try:
        context.user_data.pop(ADMIN_CURSEASON_PENDING_KEY, None)
    except (AttributeError, TypeError):
        pass


async def _handle_curseason_pending_text(update, context, pending) -> bool:
    """گیرندهٔ متن سال جاری (پرامپت «تغییر سال» در هاب)."""
    message = update.effective_message
    if not message or not (message.text or ""):
        return True
    text = message.text.strip()
    chat_id = pending.get("chat_id")
    message_id = pending.get("message_id")
    if text in _FEAT_CANCEL_WORDS:
        _clear_curseason_pending(context)
        await _render_curseason(context, chat_id, message_id)
        return True
    from ..utils import normalize_digits

    digits = normalize_digits(text).strip()
    if not digits.isdigit() or not (3 <= len(digits) <= 5):
        await message.reply_text(
            "❌ سال باید عدد باشد (مثل ۲۰۲۷ یا 1405) — دوباره بفرست یا «لغو» را بزن."
        )
        return True
    db.set_setting("current_season_year", digits)
    _clear_curseason_pending(context)
    await _render_curseason(context, chat_id, message_id)
    return True


def _prompt_keyboard(request_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                ib(
                    "✅ بدون لینک ثبت کن",
                    callback_data=f"yadmin:req_done_nolink:{request_id}",
                    style="success",
                ),
                ib(
                    "❌ انصراف",
                    callback_data=f"yadmin:req_done_cancel:{request_id}",
                    style="danger",
                ),
            ]
        ]
    )


def _id_from(data: str, prefix: str) -> Optional[int]:
    try:
        return int(data[len(prefix):])
    except (TypeError, ValueError):
        return None


@admin_only
async def handle_yuna_admin_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> int:
    """همه‌ی کال‌بک‌های yadmin: (داخل مکالمه و بیرون آن از اعلان‌ها)."""
    query = update.callback_query
    if not query or not query.data or not query.from_user:
        return ConversationHandler.END
    data = query.data
    qmessage = query.message
    chat_id = getattr(qmessage, "chat_id", None)
    if chat_id is None and qmessage is not None and getattr(qmessage, "chat", None):
        chat_id = qmessage.chat.id
    if chat_id is None:
        chat_id = query.from_user.id
    message_id = getattr(qmessage, "message_id", None) if qmessage else None

    # هر کال‌بکِ خارج از پرامپت خودش، پرامپت معلق ادمین را لغو می‌کند
    try:
        if not data.startswith("yadmin:req_done:"):
            context.user_data.pop(ADMIN_PENDING_KEY, None)
        if not data.startswith("yadmin:sup_reply:"):
            context.user_data.pop(ADMIN_SUP_PENDING_KEY, None)
        if not data.startswith("yadmin:feat"):
            context.user_data.pop(ADMIN_FEAT_PENDING_KEY, None)
        if not data.startswith("yadmin:season"):
            context.user_data.pop(ADMIN_SEASON_PENDING_KEY, None)
        if not data.startswith("yadmin:curseason"):
            context.user_data.pop(ADMIN_CURSEASON_PENDING_KEY, None)
    except (AttributeError, TypeError):
        pass

    if data == "yadmin:home":
        await _answer(query)
        await _render_hub(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data == "yadmin:back_main":
        await _answer(query)
        try:
            context.user_data.pop(ADMIN_PENDING_KEY, None)
        except (AttributeError, TypeError):
            pass
        if query.message:
            try:
                await query.edit_message_text("✅ به منوی اصلی بازگشتید.")
            except TelegramError:
                pass
        await go_to_main_menu(context, chat_id)
        return ConversationHandler.END

    # دکمهٔ «📋 کپی لینک پنل» حذف شد (لینک در متن بالای هاب هست — درخواست مالک)

    # --- پشتیبانی (فاز ب۴) ---
    if data.startswith("yadmin:sups:"):
        await _answer(query)
        parts = data.split(":")
        filter_token = parts[2] if len(parts) > 2 else "open"
        try:
            page = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            page = 0
        await _render_support_list(
            context, chat_id, filter_token, page, message_id
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:sups_back":
        await _answer(query)
        view = _sup_view(context)
        await _render_support_list(
            context, chat_id, view.get("filter", "open"),
            int(view.get("page") or 0), message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:sup_reply:"):
        # قالب تازه: yadmin:sup_reply:{ticket}:{question_id}
        # قالب قدیمی: yadmin:sup_reply:{ticket} (بدون سؤال مشخص)
        parts = data.split(":")
        try:
            ticket_id = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            ticket_id = 0
        try:
            question_id = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            question_id = 0
        if not ticket_id:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        row = db.get_support_ticket(ticket_id)
        messages = _sup_messages_for(row) if row else []
        user_messages, _replies, _pending = _support_thread(messages)
        target = None
        if question_id:
            for message in user_messages:
                if int(message.get("id") or 0) == question_id:
                    target = message
                    break
        if (
            not row
            or str(row.get("status") or "") == SUPPORT_CLOSED
            or (question_id and target is None)
        ):
            await _answer(
                query,
                "این تیکت بسته شده یا سؤال انتخابی پیدا نشد 🌿",
                alert=True,
            )
            await _render_support_detail(context, chat_id, ticket_id, message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        try:
            context.user_data[ADMIN_SUP_PENDING_KEY] = {
                "ticket_id": ticket_id,
                "question_id": target.get("id") if target else None,
                "admin_id": query.from_user.id,
                "chat_id": chat_id,
                "message_id": message_id,
                "panel_message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        shown_question = (
            str(target.get("text") or "") if target else str(row.get("text") or "")
        )
        text = (
            f"✍️ پاسخ تیکت #{ticket_id} "
            f"({html.escape(_requester_label(row))}):\n\n"
            f"💬 {html.escape(_short(shown_question, 300))}\n\n"
            "متن پاسخ را بفرست:"
        )
        markup = InlineKeyboardMarkup(
            [
                [
                    ib(
                        "❌ انصراف",
                        callback_data=f"yadmin:sup:{ticket_id}",
                        style="danger",
                    )
                ]
            ]
        )
        await _render(context, chat_id, text, markup, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:sup_close:"):
        ticket_id = _id_from(data, "yadmin:sup_close:")
        if ticket_id is None:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        row = db.get_support_ticket(ticket_id)
        prev_status = str(row.get("status") or "") if row else ""
        if row and db.close_support_ticket(ticket_id):
            if prev_status == SUPPORT_OPEN:
                await _notify_user_ticket(context, row, SUPPORT_CLOSED)
            await _answer(query, "🔒 تیکت بسته شد")
        else:
            await _answer(query, "این تیکت قبلاً بسته شده 🌿")
        await _render_support_detail(context, chat_id, ticket_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:sup:"):
        ticket_id = _id_from(data, "yadmin:sup:")
        await _answer(query)
        if ticket_id is not None:
            await _render_support_detail(context, chat_id, ticket_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:reqs:"):
        await _answer(query)
        parts = data.split(":")
        filter_token = parts[2] if len(parts) > 2 else "pending"
        try:
            page = int(parts[3]) if len(parts) > 3 else 0
        except ValueError:
            page = 0
        await _render_requests(context, chat_id, filter_token, page, message_id)
        return YUNA_ADMIN_PANEL

    if data == "yadmin:reqs_back":
        await _answer(query)
        view = _view(context)
        await _render_requests(
            context, chat_id, view.get("filter", "pending"),
            int(view.get("page") or 0), message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:req_done_nolink:"):
        request_id = _id_from(data, "yadmin:req_done_nolink:")
        if request_id is None:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        try:
            context.user_data.pop(ADMIN_PENDING_KEY, None)
        except (AttributeError, TypeError):
            pass
        row = db.get_anime_request(request_id)
        if row and str(row.get("status") or "") == REQUEST_PENDING:
            if db.set_anime_request_status(
                request_id,
                REQUEST_DONE,
                handled_by=query.from_user.id,
                handled_by_name=_admin_display_name(query.from_user),
            ):
                done_row = db.get_anime_request(request_id) or row
                await _notify_user(context, done_row)
                await _answer(query, "✅ انجام شد و کاربر خبردار شد")
            else:
                await _answer(query)
        else:
            await _answer(query, "این درخواست قبلاً رسیدگی شده 🌿")
        await _render_detail(context, chat_id, request_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:req_done_cancel:"):
        request_id = _id_from(data, "yadmin:req_done_cancel:")
        try:
            context.user_data.pop(ADMIN_PENDING_KEY, None)
        except (AttributeError, TypeError):
            pass
        await _answer(query)
        if request_id is not None:
            await _render_detail(context, chat_id, request_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:req_done:"):
        request_id = _id_from(data, "yadmin:req_done:")
        if request_id is None:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        row = db.get_anime_request(request_id)
        if not row or str(row.get("status") or "") != REQUEST_PENDING:
            await _answer(query, "این درخواست قبلاً رسیدگی شده 🌿", alert=True)
            await _render_detail(context, chat_id, request_id, message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        try:
            context.user_data[ADMIN_PENDING_KEY] = {
                "req_id": request_id,
                "admin_id": query.from_user.id,
                "chat_id": chat_id,
                "message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        text = (
            f"📤 «{html.escape(str(row.get('anime_name') or ''))}» آماده شد؟\n\n"
            "لینک پست کانال (مثل https://t.me/POPAnimes/516) یا "
            "لینک/کد فصل را بفرست تا برای کاربر بفرستم — "
            "یا بدون لینک ثبت کن:"
        )
        await _render(context, chat_id, text, _prompt_keyboard(request_id), message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:req_reject:"):
        request_id = _id_from(data, "yadmin:req_reject:")
        if request_id is None:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        row = db.get_anime_request(request_id)
        if row and str(row.get("status") or "") == REQUEST_PENDING:
            if db.set_anime_request_status(
                request_id,
                REQUEST_REJECTED,
                handled_by=query.from_user.id,
                handled_by_name=_admin_display_name(query.from_user),
            ):
                rejected_row = db.get_anime_request(request_id) or row
                await _notify_user(context, rejected_row)
                await _answer(query, "❌ رد شد و کاربر خبردار شد")
            else:
                await _answer(query)
        else:
            await _answer(query, "این درخواست قبلاً رسیدگی شده 🌿")
        await _render_detail(context, chat_id, request_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:req:"):
        request_id = _id_from(data, "yadmin:req:")
        await _answer(query)
        if request_id is not None:
            await _render_detail(context, chat_id, request_id, message_id)
        return YUNA_ADMIN_PANEL

    # --- فصل و سال جاری (فاز ۳ اصلاحیه) ---
    if data == "yadmin:curseason":
        await _answer(query)
        await _render_curseason(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:curseason_set:"):
        token = data.split(":", 2)[2] if data.count(":") >= 2 else ""
        if token not in SEASON_TOKENS:
            await _answer(query, "گزینه نامعتبر است.", alert=True)
            return YUNA_ADMIN_PANEL
        db.set_setting("current_season", token)
        await _answer(query, f"❄️ فصل شد: {SEASON_TOKENS[token][0]}")
        await _render_curseason(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data == "yadmin:curseason_year":
        await _answer(query)
        try:
            context.user_data[ADMIN_CURSEASON_PENDING_KEY] = {
                "step": "curseason_year",
                "chat_id": chat_id,
                "message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        cs = _current_season()
        current_year = cs["year"] if cs and cs["year"] else "تنظیم نشده"
        await _render(
            context,
            chat_id,
            "✏️ سال جاری را بفرست (مثل ۲۰۲۷ یا 1405):\n\n"
            f"فعلی: {_feat_escape(current_year)}\n"
            "برای انصراف «لغو» را بفرست.",
            InlineKeyboardMarkup(
                [[ib("❌ انصراف", callback_data="yadmin:curseason_cancel",
                     style="danger")]]
            ),
            message_id,
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:curseason_cancel":
        _clear_curseason_pending(context)
        await _answer(query, "❌ لغو شد.")
        await _render_curseason(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data == "yadmin:curseason_clear":
        db.set_setting("current_season", "")
        db.set_setting("current_season_year", "")
        await _answer(query, "🗑️ تنظیم فصل و سال پاک شد.")
        await _render_curseason(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    # --- متن دستی روزهای پخش فصل (فاز ۳ اصلاحیه) ---
    if data == "yadmin:season_notes":
        await _answer(query)
        await _render_season_notes(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:season_note:"):
        idx = _id_from(data, "yadmin:season_note:")
        await _answer(query)
        await _render_season_note_day(
            context, chat_id, 7 if idx is None else idx, message_id
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:season_edit:"):
        idx = _id_from(data, "yadmin:season_edit:")
        idx = 7 if idx is None else min(max(0, idx), 7)
        await _answer(query)
        try:
            context.user_data[ADMIN_SEASON_PENDING_KEY] = {
                "step": "season_note",
                "day_idx": idx,
                "day": _season_day_value(idx),
                "chat_id": chat_id,
                "message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        await _render(
            context,
            chat_id,
            f"✏️ متن روز «{_feat_escape(_season_day_label(idx))}» را بفرست:\n\n"
            "همین متن در بخش «📺 انیمه‌های این فصل» به کاربر نشان داده می‌شود.\n"
            "حداکثر ۹۰۰ نویسه؛ برای انصراف «لغو» را بفرست.",
            InlineKeyboardMarkup(
                [[ib("❌ انصراف", callback_data="yadmin:season_cancel",
                     style="danger")]]
            ),
            message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:season_del:"):
        idx = _id_from(data, "yadmin:season_del:")
        idx = 7 if idx is None else min(max(0, idx), 7)
        db.set_season_day_note(_season_day_value(idx), "")
        await _answer(query, "🗑️ متن روز حذف شد.")
        await _render_season_note_day(context, chat_id, idx, message_id)
        return YUNA_ADMIN_PANEL

    if data == "yadmin:season_cancel":
        try:
            pending = context.user_data.get(ADMIN_SEASON_PENDING_KEY)
        except (AttributeError, TypeError):
            pending = None
        _clear_season_pending(context)
        await _answer(query, "❌ لغو شد.")
        if isinstance(pending, dict) and pending.get("day_idx") is not None:
            await _render_season_note_day(
                context, chat_id, pending["day_idx"], message_id
            )
        else:
            await _render_season_notes(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    # --- پک‌های پست ویژه کانال (فاز ۲ اصلاحیه: در هاب یونا) ---
    if data == "yadmin:feat":
        await _answer(query)
        await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_page:"):
        await _answer(query)
        await _render_feat_list(
            context, chat_id, _id_from(data, "yadmin:feat_page:") or 0, message_id
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:feat_new":
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {"step": "name", "mode": "create"},
            "📨 اسم نمایشی پک تازه را بفرست:\n\n"
            "همین اسم بالای پک به کاربر نشان داده می‌شود "
            "(مثلاً «معرفی کامل Frieren»).\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_view:"):
        pack_id = _id_from(data, "yadmin:feat_view:")
        await _answer(query)
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _render_feat_detail(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_toggle:"):
        pack_id = _id_from(data, "yadmin:feat_toggle:")
        pack = db.get_featured_pack(pack_id) if pack_id else None
        if not pack or not db.toggle_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        fresh = db.get_featured_pack(pack_id)
        await _answer(
            query,
            "✅ پک فعال شد."
            if fresh and fresh["status"] == "active"
            else "🔕 پک غیرفعال شد.",
        )
        await _render_feat_detail(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_sel:"):
        pack_id = _id_from(data, "yadmin:feat_sel:")
        pack = db.get_featured_pack(pack_id) if pack_id else None
        if not pack or not db.toggle_featured_selected(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        fresh = db.get_featured_pack(pack_id)
        await _answer(
            query,
            "⭐ منتخب شد."
            if fresh and int(fresh.get("is_selected") or 0)
            else "☆ از منتخب‌ها برداشته شد.",
        )
        await _render_feat_detail(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_rename:"):
        pack_id = _id_from(data, "yadmin:feat_rename:")
        pack = db.get_featured_pack(pack_id) if pack_id else None
        if not pack:
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {"step": "rename", "mode": "edit", "pack_id": pack_id},
            f"✏️ اسم گروهی فعلی: {_feat_escape(pack['title'])}\n\n"
            "اسم تازه را بفرست. برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_catset:"):
        category = data[len("yadmin:feat_catset:"):].strip()
        try:
            pending = context.user_data.get(ADMIN_FEAT_PENDING_KEY)
        except (AttributeError, TypeError):
            pending = None
        if not isinstance(pending, dict) or not category:
            await _answer(query, "❌ این انتخاب منقضی شده است.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _feat_finish_category(
            context, chat_id, message_id, pending, category,
            query.from_user.id,
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:feat_catcustom":
        try:
            pending = context.user_data.get(ADMIN_FEAT_PENDING_KEY)
        except (AttributeError, TypeError):
            pending = None
        if not isinstance(pending, dict):
            await _answer(query, "❌ این انتخاب منقضی شده است.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "cat_custom",
                "mode": pending.get("mode") or "edit",
                "pack_id": pending.get("pack_id") or 0,
                "title": pending.get("title") or "",
            },
            "🏷 اسم دستهٔ تازه را بفرست:\n\n"
            "مثلاً «معرفی انیمه» یا «آموزشی».\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_cat:"):
        pack_id = _id_from(data, "yadmin:feat_cat:")
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        try:
            context.user_data[ADMIN_FEAT_PENDING_KEY] = {
                "step": "cat",
                "mode": "edit",
                "pack_id": pack_id,
                "chat_id": chat_id,
                "message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        await _render(
            context, chat_id,
            "🏷 دستهٔ پک را انتخاب کن:\n\n"
            "یکی از دسته‌های آماده را بزن یا دستهٔ تازه بساز.",
            _feat_cat_keyboard(f"yadmin:feat_view:{pack_id}"), message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_addpart:"):
        pack_id = _id_from(data, "yadmin:feat_addpart:")
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {"step": "part_title_new", "mode": "edit", "pack_id": pack_id},
            "📨 اسم این پارت را بفرست:\n\nبرای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_part_delyes:"):
        part_id = _id_from(data, "yadmin:feat_part_delyes:")
        part = db.get_featured_part(part_id) if part_id else None
        if not part:
            await _answer(query, "❌ پارت پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        pack_id = int(part["pack_id"])
        db.delete_featured_part(part_id)
        await _answer(query, "🗑️ پارت حذف شد.")
        await _render_feat_detail(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_part_del:"):
        part_id = _id_from(data, "yadmin:feat_part_del:")
        part = db.get_featured_part(part_id) if part_id else None
        if not part:
            await _answer(query, "❌ پارت پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _render(
            context, chat_id,
            "🗑️ این پارت حذف شود؟\n\n"
            f"پارت {part['part_order']}: {_feat_escape(part['title'])}\n"
            "بقیهٔ پارت‌های پک دوباره شماره‌گذاری می‌شوند.",
            InlineKeyboardMarkup(
                [
                    [
                        ib("✅ بله، حذف کن",
                           callback_data=f"yadmin:feat_part_delyes:{part_id}",
                           style="danger"),
                        ib("◀️ بازگشت",
                           callback_data=f"yadmin:feat_part:{part_id}"),
                    ]
                ]
            ),
            message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_part_title:"):
        part_id = _id_from(data, "yadmin:feat_part_title:")
        part = db.get_featured_part(part_id) if part_id else None
        if not part:
            await _answer(query, "❌ پارت پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "part_title_edit",
                "mode": "edit",
                "pack_id": int(part["pack_id"]),
                "part_id": part_id,
            },
            f"✏️ اسم فعلی پارت: {_feat_escape(part['title'])}\n\n"
            "اسم تازه را بفرست. برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_part_link:"):
        part_id = _id_from(data, "yadmin:feat_part_link:")
        part = db.get_featured_part(part_id) if part_id else None
        if not part:
            await _answer(query, "❌ پارت پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "part_link_edit",
                "mode": "edit",
                "pack_id": int(part["pack_id"]),
                "part_id": part_id,
            },
            "🔗 لینک تازهٔ این پارت را بفرست:\n"
            "لینک کامل پست/پیام کانال (مثل https://t.me/ChannelName/123).\n\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_part:"):
        part_id = _id_from(data, "yadmin:feat_part:")
        await _answer(query)
        if part_id is None or not db.get_featured_part(part_id):
            await _answer(query, "❌ پارت پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _render_feat_part(context, chat_id, part_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_delyes:"):
        pack_id = _id_from(data, "yadmin:feat_delyes:")
        if pack_id and db.delete_featured_pack(pack_id):
            await _answer(query, "🗑️ پک حذف شد.")
        _clear_feat_pending(context)
        await _render_feat_list(context, chat_id, 0, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_del:"):
        pack_id = _id_from(data, "yadmin:feat_del:")
        pack = db.get_featured_pack(pack_id) if pack_id else None
        if not pack:
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _render(
            context, chat_id,
            "🗑️ حذف پک پست ویژه؟\n\n"
            f"📛 {_feat_escape(pack['title'])}"
            f" ({len(db.get_featured_parts(pack_id))} پارت)\n"
            "همهٔ پارت‌هایش هم حذف می‌شوند و دیگر پیشنهاد نخواهد شد.",
            InlineKeyboardMarkup(
                [
                    [
                        ib("✅ بله، حذف کن",
                           callback_data=f"yadmin:feat_delyes:{pack_id}",
                           style="danger"),
                        ib("◀️ بازگشت",
                           callback_data=f"yadmin:feat_view:{pack_id}"),
                    ]
                ]
            ),
            message_id,
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:feat_mode":
        await _answer(query)
        await _render_feat_mode(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_modeset:"):
        mode = data[len("yadmin:feat_modeset:"):]
        if mode == "pinned":
            await _answer(query)
            await _render_feat_pinpick(
                context, chat_id, _feat_pin_page(context), message_id
            )
            return YUNA_ADMIN_PANEL
        if mode in ("random", "selected"):
            db.set_featured_pick_settings(mode)
            await _answer(query, f"🎲 شیوه انتخاب: {_feat_mode_label(mode)}")
        else:
            await _answer(query, "گزینه نامعتبر است.")
        await _render_feat_mode(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_pinpage:"):
        await _answer(query)
        await _render_feat_pinpick(
            context, chat_id,
            _id_from(data, "yadmin:feat_pinpage:") or 0, message_id,
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:feat_pinpick":
        await _answer(query)
        await _render_feat_pinpick(
            context, chat_id, _feat_pin_page(context), message_id
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_pinset:"):
        pack_id = _id_from(data, "yadmin:feat_pinset:")
        pack = db.get_featured_pack(pack_id) if pack_id else None
        if not pack:
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            await _render_feat_pinpick(
                context, chat_id, _feat_pin_page(context), message_id
            )
            return YUNA_ADMIN_PANEL
        db.set_featured_pick_settings("pinned", pinned_id=pack_id)
        await _answer(query, f"📌 پک مشخص شد: {_short(pack['title'], 30)}")
        await _render_feat_mode(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    # --- ۲.۰.۱: درصد ارسال، استیکرها و پیام‌های پیشنهاد هر پک ---
    if data == "yadmin:feat_pct":
        await _answer(query)
        await _render_feat_pct(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_pctset:"):
        try:
            value = int(data.rsplit(":", 1)[1])
        except (ValueError, IndexError):
            await _answer(query, "گزینه نامعتبر است.")
            return YUNA_ADMIN_PANEL
        applied = db.set_featured_suggestion_percent(value)
        await _answer(query, f"📊 درصد ارسال پیشنهاد ویژه: {applied}٪")
        await _render_feat_pct(context, chat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stickers:"):
        pack_id = _id_from(data, "yadmin:feat_stickers:")
        await _answer(query)
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _render_feat_stickers(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stcat_new:"):
        pack_id = _id_from(data, "yadmin:feat_stcat_new:")
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "feat_stcat_name",
                "mode": "edit",
                "pack_id": pack_id,
                "back": "stickers",
            },
            "🏷️ اسم دستهٔ تازهٔ استیکر را بفرست:\\n\\n"
            "مثلاً «😴 خواب‌آلود» یا «🎉 خوشحالی».\\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stcat_delyes:"):
        cat_id = _id_from(data, "yadmin:feat_stcat_delyes:")
        pack_id = (
            db.delete_featured_sticker_category(cat_id) if cat_id else 0
        )
        await _answer(query, "🗑️ دسته و استیکرهایش حذف شد.")
        if pack_id:
            await _render_feat_stickers(context, chat_id, pack_id, message_id)
        else:
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stcat_del:"):
        cat_id = _id_from(data, "yadmin:feat_stcat_del:")
        category = db.get_featured_sticker_category(cat_id) if cat_id else None
        if not category:
            await _answer(query, "❌ دسته پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _render(
            context, chat_id,
            "🗑️ این دستهٔ استیکر حذف شود؟\\n\\n"
            f"🏷 {_feat_escape(category['name'])}"
            f" ({int(category.get('stickers_count') or 0)} استیکر)\\n"
            "همهٔ استیکرهایش هم حذف می‌شوند.",
            InlineKeyboardMarkup(
                [
                    [
                        ib("✅ بله، حذف کن",
                           callback_data=f"yadmin:feat_stcat_delyes:{cat_id}",
                           style="danger"),
                        ib("◀️ بازگشت",
                           callback_data=f"yadmin:feat_stcat:{cat_id}"),
                    ]
                ]
            ),
            message_id,
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stcat:"):
        cat_id = _id_from(data, "yadmin:feat_stcat:")
        await _answer(query)
        if cat_id is None or not db.get_featured_sticker_category(cat_id):
            await _answer(query, "❌ دسته پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _render_feat_stcat(context, chat_id, cat_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stadd:"):
        cat_id = _id_from(data, "yadmin:feat_stadd:")
        category = db.get_featured_sticker_category(cat_id) if cat_id else None
        if not category:
            await _answer(query, "❌ دسته پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "feat_sticker_add",
                "mode": "edit",
                "pack_id": int(category["pack_id"]),
                "cat_id": cat_id,
                "back": "stcat",
            },
            f"🎨 یک استیکر برای دستهٔ «{_feat_escape(category['name'])}» "
            "را فوروارد کن یا file_id آن را بنویس.\\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_stdel:"):
        sticker_id = _id_from(data, "yadmin:feat_stdel:")
        sticker = db.get_featured_sticker(sticker_id) if sticker_id else None
        if not sticker or not db.delete_featured_sticker(sticker_id):
            await _answer(query, "❌ استیکر پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query, "🗑️ استیکر حذف شد.")
        await _render_feat_stcat(
            context, chat_id, int(sticker["category_id"]), message_id
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_msgs:"):
        pack_id = _id_from(data, "yadmin:feat_msgs:")
        await _answer(query)
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            await _render_feat_list(context, chat_id, _feat_page(context), message_id)
            return YUNA_ADMIN_PANEL
        await _render_feat_msgs(context, chat_id, pack_id, message_id)
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_msg_new:"):
        pack_id = _id_from(data, "yadmin:feat_msg_new:")
        if pack_id is None or not db.get_featured_pack(pack_id):
            await _answer(query, "❌ پک پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        await _start_feat_pending(
            context, chat_id, message_id,
            {
                "step": "feat_msg_text",
                "mode": "edit",
                "pack_id": pack_id,
                "back": "msgs",
            },
            "💬 متن پیام پیشنهاد تازه را بفرست:\\n\\n"
            "این متن بالای پیشنهاد همین پک به کاربر می‌رود؛ "
            "اگر چند پیام باشد تصادفی یکی انتخاب می‌شود.\\n"
            "برای انصراف «لغو» را بفرست.",
        )
        return YUNA_ADMIN_PANEL

    if data.startswith("yadmin:feat_msgdel:"):
        msg_id = _id_from(data, "yadmin:feat_msgdel:")
        msg = db.get_featured_message(msg_id) if msg_id else None
        if not msg or not db.delete_featured_message(msg_id):
            await _answer(query, "❌ پیام پیدا نشد.", alert=True)
            return YUNA_ADMIN_PANEL
        await _answer(query, "🗑️ پیام حذف شد.")
        await _render_feat_msgs(
            context, chat_id, int(msg["pack_id"]), message_id
        )
        return YUNA_ADMIN_PANEL

    if data == "yadmin:feat_cancel":
        try:
            pending = context.user_data.get(ADMIN_FEAT_PENDING_KEY)
        except (AttributeError, TypeError):
            pending = None
        _clear_feat_pending(context)
        await _answer(query, "❌ لغو شد.")
        await _render_feat_back(context, chat_id, message_id, pending)
        return YUNA_ADMIN_PANEL

    await _answer(query, "گزینه نامعتبر است.")
    return YUNA_ADMIN_PANEL
