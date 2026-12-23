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

from ..constants import YUNA_ADMIN_PANEL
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
from .yuna_panel import panel_link_url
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
    open_requests: int, open_tickets: int = 0
) -> InlineKeyboardMarkup:
    req_label = (
        f"📥 درخواست انیمه ⏳{open_requests}" if open_requests else "📥 درخواست انیمه"
    )
    sup_label = (
        f"🛟 پشتیبانی ⏳{open_tickets}" if open_tickets else "🛟 پشتیبانی"
    )
    # چیدمان هاب (درخواست مالک): ردیف اول کپی لینک پنل، ردیف دوم
    # پشتیبانی + درخواست انیمه (هر دو آبی)، آخر بازگشت به منوی اصلی.
    return InlineKeyboardMarkup(
        [
            [ib("📋 کپی لینک پنل", callback_data="yadmin:copy_link", style="primary")],
            [
                ib(sup_label, callback_data="yadmin:sups:open:0", style="primary"),
                ib(req_label, callback_data="yadmin:reqs:pending:0", style="primary"),
            ],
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
        context, chat_id, text, hub_keyboard(open_count, open_tickets), message_id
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
                f"💬 {html.escape(_short(row.get('text'), 90))}"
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


def _sup_detail_text(row: Dict[str, Any]) -> str:
    status = str(row.get("status") or "")
    lines = [
        f"🛟 <b>تیکت #{row.get('id')}</b>",
        "",
        f"👤 {html.escape(_requester_label(row))}",
        f"🕐 ثبت: {fmt_tehran(row.get('created_at'))}",
        f"وضعیت: {_SUP_LABELS.get(status, status)}",
        "",
        "💬 پیام کاربر:",
        html.escape(str(row.get("text") or "")),
    ]
    if row.get("reply_text"):
        lines.append("")
        lines.append(
            f"✍️ پاسخ {html.escape(str(row.get('replied_by_name') or 'تیم'))}:"
        )
        lines.append(html.escape(str(row.get("reply_text"))))
        lines.append(f"🕐 {fmt_tehran(row.get('replied_at'))}")
    return "\n".join(lines)


def _sup_detail_keyboard(row: Dict[str, Any]) -> InlineKeyboardMarkup:
    keyboard = []
    status = str(row.get("status") or "")
    if status == SUPPORT_OPEN:
        keyboard.append(
            [
                ib(
                    "✍️ پاسخ دادن",
                    callback_data=f"yadmin:sup_reply:{row.get('id')}",
                    style="primary",
                ),
                ib(
                    "❌ بستن تیکت",
                    callback_data=f"yadmin:sup_close:{row.get('id')}",
                    style="danger",
                ),
            ]
        )
    elif status == SUPPORT_ANSWERED:
        keyboard.append(
            [
                ib(
                    "❌ بستن تیکت",
                    callback_data=f"yadmin:sup_close:{row.get('id')}",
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
    await _render(
        context, chat_id, _sup_detail_text(row), _sup_detail_keyboard(row), message_id
    )


async def _notify_user_ticket(
    context: ContextTypes.DEFAULT_TYPE,
    row: Dict[str, Any],
    kind: str,
) -> None:
    """اطلاع تیکت به کاربر؛ فقط نام ادمین پاسخ‌دهنده روی جواب می‌آید.

    هیچ اطلاعات تماس/اکانتی نمایش داده نمی‌شود (تصمیم مالک).
    """
    if kind == SUPPORT_ANSWERED:
        admin_name = str(row.get("replied_by_name") or "").strip()
        head = pick_text("support_answered")
        text = f"{head}\n\n🎬 سؤال تو:\n{_short(row.get('text'), 300)}"
        if admin_name:
            text += f"\n\n🧑‍💼 پاسخ {admin_name}:\n{row.get('reply_text') or ''}"
        else:
            text += f"\n\n🧑‍💼 پاسخ تیم:\n{row.get('reply_text') or ''}"
    elif kind == SUPPORT_CLOSED:
        text = pick_text("support_closed")
    else:
        return
    try:
        await context.bot.send_message(row.get("user_id"), text)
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
            if row and str(row.get("status") or "") == SUPPORT_OPEN:
                admin = update.effective_user
                if db.answer_support_ticket(
                    ticket_id,
                    reply_text,
                    admin_id=admin.id if admin else sup_pending.get("admin_id"),
                    admin_name=_admin_display_name(admin),
                ):
                    answered_row = db.get_support_ticket(ticket_id) or row
                    await _notify_user_ticket(
                        context, answered_row, SUPPORT_ANSWERED
                    )
                    await _render_support_detail(
                        context,
                        sup_pending.get("chat_id"),
                        ticket_id,
                        sup_pending.get("message_id"),
                    )
            return True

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

    if data == "yadmin:copy_link":
        # لینک را در یک پیام جدا و فقط-کد می‌فرستیم تا با یک لمس کپی شود
        link_url = await panel_link_url(context)
        if link_url:
            try:
                await context.bot.send_message(
                    chat_id,
                    f"<code>{html.escape(link_url)}</code>",
                    parse_mode="HTML",
                )
            except TelegramError:
                logger.debug("ارسال لینک پنل برای کپی ممکن نشد", exc_info=True)
            await _answer(query, "🔗 لینک رو فرستادم؛ روش بزن تا کپی بشه")
        else:
            await _answer(query, "لینک ساخته نشد 🌿", alert=True)
        return YUNA_ADMIN_PANEL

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
        ticket_id = _id_from(data, "yadmin:sup_reply:")
        if ticket_id is None:
            await _answer(query)
            return YUNA_ADMIN_PANEL
        row = db.get_support_ticket(ticket_id)
        if not row or str(row.get("status") or "") != SUPPORT_OPEN:
            await _answer(query, "این تیکت قبلاً رسیدگی شده 🌿", alert=True)
            await _render_support_detail(context, chat_id, ticket_id, message_id)
            return YUNA_ADMIN_PANEL
        await _answer(query)
        try:
            context.user_data[ADMIN_SUP_PENDING_KEY] = {
                "ticket_id": ticket_id,
                "admin_id": query.from_user.id,
                "chat_id": chat_id,
                "message_id": message_id,
                "expires": time.time() + PENDING_TTL,
            }
        except (AttributeError, TypeError):
            pass
        text = (
            f"✍️ پاسخ تیکت #{ticket_id} "
            f"({html.escape(_requester_label(row))}):\n\n"
            f"💬 {html.escape(_short(row.get('text'), 300))}\n\n"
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

    await _answer(query, "گزینه نامعتبر است.")
    return YUNA_ADMIN_PANEL
