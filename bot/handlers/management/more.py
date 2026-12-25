"""تنظیمات بیشتر — تنظیمات گروهیِ فصل و تنظیمات بازهٔ انتخاب‌شده.

سه میزبان دارد (مالک، ۱.۲۵):
- «episodes»: صفحهٔ قسمت‌های یک فصل — خانوادگی، بلوری گروهی،
  بازه‌ای‌کردن قسمت‌های تکی، تغییر فصل، تغییر پارت، غیرفعال‌کردن فصل
- «episode»: صفحهٔ کیفیت‌های یک بازهٔ قسمتِ انتخاب‌شده — بلوریِ همان
  قسمت، تکی‌کردن بازهٔ همهٔ کیفیت‌ها، پنل فصل (فقط نمایش تکی)،
  ویرایش قسمت‌ها و ویرایش محدوده
- «qualities»: سینمایی (صفحهٔ کیفیت‌ها میزبان گروه است) — خانوادگی،
  بلوری، تغییر شمارهٔ سینمایی، غیرفعال‌کردن، تکی‌کردن/پنل فصل
"""

import logging

from telegram import InlineKeyboardMarkup
from telegram.ext import ContextTypes

from ...constants import MANAGE_EPISODES, MANAGE_QUALITIES
from ...database import db
from ...keyboards import ib
from ...utils import parse_id_list, safe_edit_or_send

from .common import _group_label, _manage

logger = logging.getLogger(__name__)


def _more_host(manage: dict) -> str:
    """صفحهٔ میزبان تنظیمات بیشتر: episodes | episode | qualities."""
    host = manage.get("more_host")
    if host not in ("episodes", "episode", "qualities"):
        if manage.get("level") == 4:
            host = "qualities" if manage.get("is_cinema") else "episode"
        else:
            host = "episodes"
    return host


def more_state(manage: dict) -> int:
    """state گفتگو متناظر با صفحهٔ میزبان تنظیمات بیشتر."""
    return (
        MANAGE_EPISODES
        if _more_host(manage) == "episodes"
        else MANAGE_QUALITIES
    )


def more_group(manage: dict):
    """(name, season, part, group_type, is_cinema) گروه فعلی مدیریت."""
    host = _more_host(manage)
    is_cinema = bool(manage.get("is_cinema")) and host == "qualities"
    # هم‌خانواده با _share_link_rows: نوع پیش‌فرض سریالی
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


def _rows_any_split(rows) -> bool:
    """آیا در ردیف‌های فعلی بازهٔ چندقسمتی هست؟ (مثل صفحهٔ کیفیت‌ها)"""
    return any(
        len(parse_id_list(r.get("episode_range") or "", allow_zero=True) or [])
        > 1
        and len(parse_id_list(r.get("channel_msg_range") or "") or []) > 1
        for r in (rows or [])
    )


def _panel_split_on(name, season, part, group_type) -> bool:
    try:
        return bool(db.group_panel_split_for(name, season, part, group_type))
    except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
        return False


async def show_more_settings(chat_id: int, context: ContextTypes.DEFAULT_TYPE) -> None:
    manage = _manage(context)
    host = _more_host(manage)
    manage["more_host"] = host
    manage["in_more"] = True

    name, season, part, group_type, is_cinema = more_group(manage)
    display = manage.get("display_name") or name
    label = _group_label(season, part, is_cinema)

    lines = [
        "⚙️ تنظیمات بیشتر:",
        "",
        f"🎬 {display} | {label}",
    ]
    keyboard = []

    if host in ("episodes", "qualities"):
        # ----- تنظیمات گروه (فصل/سینمایی) -----
        try:
            family_on = db.group_is_family_for(name, season, part, group_type)
        except Exception:  # noqa: BLE001 — پرچم نباید صفحه را بشکند
            family_on = False
        try:
            bluray_on = db.get_group_bluray(name, season, part)
        except Exception:  # noqa: BLE001
            bluray_on = 0
        try:
            any_active = db.group_any_active(name, season, part)
        except Exception:  # noqa: BLE001
            any_active = True

        lines += [
            "",
            f"👨‍👩‍👧 خانوادگی: {'بله ✅' if family_on else 'خیر ❌'}",
            f"🖨 بلوری: {'بله ✅' if bluray_on else 'خیر ❌'}",
            f"🔗 وضعیت: {'فعال ✅' if any_active else 'غیرفعال ❌'}",
        ]
        if host == "episodes":
            lines += [
                "",
                "🔗 با «بازه‌ای کردن قسمت‌های تکی» می‌توانی قسمت‌های تکیِ "
                "یک محدوده (مثل 1-12) را در هر کیفیت به یک لینک بازه‌ای "
                "تبدیل کنی.",
            ]

        keyboard.append(
            [
                ib(
                    "👨‍👩‍👧 خانوادگی است ✅ — بردار"
                    if family_on
                    else "👨‍👩‍👧 خانوادگی نیست — علامت بزن",
                    callback_data="mg_more_family",
                    style="primary",
                )
            ]
        )
        keyboard.append(
            [
                ib(
                    "🖨 بلوری است ✅ — بردار"
                    if bluray_on
                    else "🖨 بلوری نیست — علامت بزن",
                    callback_data="mg_more_bluray",
                    style="primary",
                )
            ]
        )
        if host == "episodes":
            keyboard.append(
                [
                    ib(
                        "🔗 بازه‌ای کردن قسمت‌های تکی",
                        callback_data="mg_more_merge",
                        style="primary",
                    )
                ]
            )
        keyboard.append(
            [
                ib(
                    "🎬 تغییر شماره سینمایی" if is_cinema else "🔢 تغییر فصل",
                    callback_data="mg_more_season",
                    style="primary",
                )
            ]
        )
        if host == "episodes":
            keyboard.append(
                [
                    ib(
                        "📦 تغییر پارت",
                        callback_data="mg_more_part",
                        style="primary",
                    )
                ]
            )
        keyboard.append(
            [
                ib(
                    (
                        "✅ فعال کردن سینمایی" if is_cinema else "✅ فعال کردن فصل"
                    )
                    if not any_active
                    else (
                        "❌ غیرفعال کردن سینمایی"
                        if is_cinema
                        else "❌ غیرفعال کردن فصل"
                    ),
                    callback_data="mg_more_group_toggle",
                    style="success" if not any_active else "danger",
                )
            ]
        )

        if host == "qualities":
            # سینمایی: تکی‌کردن بازه و پنل فصل هم تنظیمِ گروه است
            rows = list(manage.get("l4") or [])
            any_split = _rows_any_split(rows)
            ps_on = _panel_split_on(name, season, part, group_type)
            if any_split:
                keyboard.append(
                    [
                        ib(
                            "✂️ تکی‌کردن بازهٔ همهٔ کیفیت‌ها",
                            callback_data="mg_split_group",
                            style="primary",
                        )
                    ]
                )
            if ps_on:
                keyboard.append(
                    [
                        ib(
                            "🗂️ پنل فصل تکی است ✅ — خاموش کن",
                            callback_data="mg_more_psplit_toggle",
                            style="primary",
                        )
                    ]
                )
            elif any_split:
                keyboard.append(
                    [
                        ib(
                            "🗂️ پنل فصل: فقط نمایش تکی",
                            callback_data="mg_more_psplit_toggle",
                            style="success",
                        )
                    ]
                )
    else:
        # ----- تنظیمات بازهٔ قسمتِ انتخاب‌شده (صفحهٔ کیفیت‌ها) -----
        episode = manage.get("episode") or ""
        try:
            bluray_on = db.get_group_bluray(
                name, season, part, episode_range=episode
            )
        except Exception:  # noqa: BLE001
            bluray_on = 0
        lines += [
            f"📺 قسمت: {episode or 'نامشخص'}",
            "",
            f"🖨 بلوری: {'بله ✅' if bluray_on else 'خیر ❌'}",
        ]

        keyboard.append(
            [
                ib(
                    "🖨 بلوری است ✅ — بردار"
                    if bluray_on
                    else "🖨 بلوری نیست — علامت بزن",
                    callback_data="mg_more_ep_bluray",
                    style="primary",
                )
            ]
        )

        rows = list(manage.get("l4") or [])
        any_split = _rows_any_split(rows)
        ps_on = _panel_split_on(name, season, part, group_type)
        if any_split:
            keyboard.append(
                [
                    ib(
                        "✂️ تکی‌کردن بازهٔ همهٔ کیفیت‌ها",
                        callback_data="mg_split_group",
                        style="primary",
                    )
                ]
            )
        if ps_on:
            keyboard.append(
                [
                    ib(
                        "🗂️ پنل فصل تکی است ✅ — خاموش کن",
                        callback_data="mg_more_psplit_toggle",
                        style="primary",
                    )
                ]
            )
        elif any_split:
            keyboard.append(
                [
                    ib(
                        "🗂️ پنل فصل: فقط نمایش تکی",
                        callback_data="mg_more_psplit_toggle",
                        style="success",
                    )
                ]
            )

        keyboard.append(
            [
                ib(
                    "📺 ویرایش قسمت‌ها",
                    callback_data="mg_more_ep_edit_episodes",
                    style="primary",
                )
            ]
        )
        keyboard.append(
            [
                ib(
                    "🔢 ویرایش محدوده",
                    callback_data="mg_more_ep_edit_range",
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
