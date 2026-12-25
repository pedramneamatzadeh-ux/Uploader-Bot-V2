"""تنظیمات بیشترِ گروه — خانوادگی، بلوری، بازه‌ای‌کردن قسمت‌های تکی.

ورودی از صفحهٔ قسمت‌ها (سطح ۳) و در سینمایی از صفحهٔ کیفیت‌ها (سطح ۴)
است؛ هر دو سطحِ «گروه» هستند. قبلاً دکمه‌های خانوادگی (در جزئیات لینک)
و بلوری (زیر خلاصه داستان) روی همان صفحات بودند و شلوغ شده بودند؛
حالا هر سه تنظیم گروهی این‌جا جمع شده‌اند و جای توسعهٔ بعدی هم هست.
"""

import logging

from telegram import InlineKeyboardMarkup
from telegram.ext import ContextTypes

from ...constants import MANAGE_EPISODES, MANAGE_QUALITIES
from ...database import db
from ...keyboards import ib
from ...utils import safe_edit_or_send

from .common import _group_label, _manage

logger = logging.getLogger(__name__)


def _more_host(manage: dict) -> str:
    """صفحهٔ میزبان تنظیمات بیشتر: «episodes» یا «qualities» (سینمایی)."""
    host = manage.get("more_host")
    if host not in ("episodes", "qualities"):
        host = "qualities" if manage.get("level") == 4 else "episodes"
    return host


def more_state(manage: dict) -> int:
    """state گفتگو متناظر با صفحهٔ میزبان تنظیمات بیشتر."""
    return (
        MANAGE_QUALITIES
        if _more_host(manage) == "qualities"
        else MANAGE_EPISODES
    )


def more_group(manage: dict):
    """(name, season, part, group_type, is_cinema) گروه فعلی مدیریت."""
    host = _more_host(manage)
    is_cinema = bool(manage.get("is_cinema")) and host == "qualities"
    # هم‌خانواده با _share_link_rows: نوع پیش‌فرض سریالی برای صفحهٔ قسمت‌ها
    group_type = manage.get("group_type") or (
        "سینمایی" if is_cinema else "سریالی"
    )
    return (
        manage.get("name") or "",
        manage.get("season") or "",
        manage.get("part") or "",
        group_type,
        is_cinema,
    )


async def show_more_settings(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    manage = _manage(context)
    host = _more_host(manage)
    manage["more_host"] = host
    manage["in_more"] = True

    name, season, part, group_type, is_cinema = more_group(manage)
    display = manage.get("display_name") or name
    label = _group_label(season, part, is_cinema)

    try:
        family_on = db.group_is_family_for(name, season, part, group_type)
    except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
        family_on = False
    try:
        bluray_on = db.get_group_bluray(name, season, part)
    except Exception:  # noqa: BLE001
        bluray_on = 0

    lines = [
        "⚙️ تنظیمات بیشتر:",
        "",
        f"🎬 {display} | {label}",
        "",
        f"👨‍👩‍👧 خانوادگی: {'بله ✅' if family_on else 'خیر ❌'}",
        f"🖨 بلوری: {'بله ✅' if bluray_on else 'خیر ❌'}",
    ]
    if not is_cinema:
        lines += [
            "",
            "🔗 با «بازه‌ای کردن قسمت‌های تکی» می‌توانی قسمت‌های تکیِ "
            "یک محدوده (مثل 1-12) را در هر کیفیت به یک لینک بازه‌ای "
            "تبدیل کنی.",
        ]

    keyboard = [
        [
            ib(
                "👨‍👩‍👧 خانوادگی است ✅ — بردار"
                if family_on
                else "👨‍👩‍👧 خانوادگی نیست — علامت بزن",
                callback_data="mg_more_family",
                style="primary",
            )
        ],
        [
            ib(
                "🖨 بلوری است ✅ — بردار"
                if bluray_on
                else "🖨 بلوری نیست — علامت بزن",
                callback_data="mg_more_bluray",
                style="primary",
            )
        ],
    ]
    if not is_cinema:
        keyboard.append(
            [
                ib(
                    "🔗 بازه‌ای کردن قسمت‌های تکی",
                    callback_data="mg_more_merge",
                    style="primary",
                )
            ]
        )
    keyboard.append([ib("◀️ بازگشت", callback_data="mg_more_back")])

    text = "\n".join(lines)
    msg_id = manage.get("list_message_id")
    new_id = await safe_edit_or_send(
        context, chat_id, text, InlineKeyboardMarkup(keyboard), msg_id
    )
    manage["list_message_id"] = new_id
    context.user_data["manage"] = manage
