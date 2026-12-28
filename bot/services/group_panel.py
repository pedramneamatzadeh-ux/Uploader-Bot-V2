"""R26: پنل کاربر برای لینک فصل/پارت/سینمایی/OVA.

مسیر: لینک `?start=s_<code>` → کیفیت‌ها → قسمت‌های همان کیفیت → ارسال
فایل‌ها (با حذف خودکار بعد از مدت تعیین‌شده). این پنل فقط‌خواندنی است و
هیچ دکمهٔ مدیریتی ندارد.
"""

import asyncio
import hashlib
import logging
import os
from typing import Any, Dict, List, Optional

from telegram import InlineKeyboardMarkup, Update
from telegram.error import RetryAfter, TelegramError
from telegram.ext import ContextTypes

from ..config import config
from ..constants import Msg
from ..database import db
from ..keyboards import ib
from ..yuna_texts import pick_text
from ..utils import (
    format_quality,  # R52
    is_other_season_name,  # R53
    display_other_season,  # R55: «اسپین آف» قدیمی ⇒ «Spin-off»
    season_part_text,  # R53
    deletion_notice_text,
    format_anime_title,
    parse_id_list,
    schedule_delete,
    track_user,
)
from .delivery import (
    build_final_text,
    copy_upload_message,
    keep_report_button,
    report_keyboard,
)
from .membership import get_not_joined_channels, send_join_prompt

logger = logging.getLogger(__name__)

EPISODES_PER_PAGE = 20  # R51: بیست بازهٔ قسمت در هر صفحه

PANEL_KEY = "group_panel"   # وضعیت پنل در user_data

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
# عکس افقی جداگانهٔ پنل لینک فصل (درخواست مالک) — فقط همین پنل.
SEASON_PANEL_PHOTO_PATH = os.path.join(
    _PROJECT_ROOT,
    "assets",
    "images",
    "yuna",
    "yuna_shiro_season_panel_banner.jpg",
)


def _fit_caption(text: str, limit: int = 1000) -> str:
    """برش امن برای سقف کپشن عکس تلگرام (۱۰۲۴ کاراکتر)."""
    text = text or ""
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


# ---------------------------------------------------------------------------
# کمکی‌ها
# ---------------------------------------------------------------------------
def _episode_sort_key(episode: str) -> tuple:
    """جدیدترین اول: مرجع = بزرگ‌ترین آیدی؛ غیرعددی بعد از عددی‌ها."""
    ids = parse_id_list(episode or "", allow_zero=True)
    if not ids:
        return (1, 0, 0, episode or "")
    return (0, -max(ids), -min(ids), "")


def _group_title(group: Dict[str, Any]) -> str:
    """عنوان پنل کاربر: فقط اسم نمایشی (««X»»).

    اصلاحیهٔ مالک (فاز ۴): فصل/پارت دیگر جلوی اسم نمی‌آید؛ خطِ جدا‌ی
    «🏵 فصل: ...» بالای آمار کیفیت می‌نشیند (نگاه کنید به _season_line).
    """
    anime_name = group.get("anime_name") or ""
    season = group.get("season_num") or ""
    part = group.get("part_num") or ""
    display = db.get_display_for(anime_name, season, part) or anime_name
    return f"«{display}»"


def _season_line(group: Dict[str, Any]) -> str:
    """متن بعد از «🏵 فصل: » — درخواست مالک:

    سینمایی: «- سینمایی» / «- سینمایی 1» — سریالی: «1» / «4 - پارت 1» —
    فرعی: «Special» / «Special 2» (شماره به‌جای پارت).
    """
    season = str(group.get("season_num") or "").strip()
    part = str(group.get("part_num") or "").strip()
    if part == "ندارد":
        part = ""
    if (group.get("anime_type") or "") == "سینمایی":
        return f"- سینمایی {season}" if season else "- سینمایی"
    if is_other_season_name(season):
        shown = display_other_season(season)
        return f"{shown} {part}" if part else shown
    text = season or "-"
    if part:
        text = f"{text} - پارت {part}" if season else f"- پارت {part}"
    return text


def _bluray_line(group: Dict[str, Any]) -> Optional[str]:
    """خط «🖨 بلوری: دارد ✅» اگر این فصل/پارت بلوری باشد (درخواست مالک)."""
    try:
        on = db.get_group_bluray(
            group.get("anime_name") or "",
            group.get("season_num") or "",
            group.get("part_num") or "",
        )
    except Exception:  # noqa: BLE001 — پنل نباید به‌خاطر بلوری بشکند
        return None
    return "🖨 بلوری: دارد ✅" if on else None


def _episode_label(episode: str) -> str:
    # R51: «قسمت» → «Episode» (درخواست کاربر)
    return f"Episode {episode}" if episode else "Episode نامشخص"


def _code_part(text: str) -> str:
    """R38/R39: کد کوتاهِ کیفیت/قسمت برای callback_data.

    کیفیت/قسمت در `user_data` نگه داشته می‌شود (نه در دکمه) تا
    callback_data از سقف ۶۴ بایت رد نشود؛ این هش فقط برای تطبیق دکمه
    با فهرست فعلیِ کیفیت‌ها/قسمت‌هاست.
    """
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]


def _panel_state(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    """R38: وضعیت پنل کاربر — بی‌صاحب (فقط بر اساس شناسهٔ کاربر)."""
    try:
        state = context.user_data.get(PANEL_KEY)
    except (AttributeError, TypeError):
        return {}
    return state if isinstance(state, dict) else {}


def _is_recommended(quality: str) -> bool:
    """R50: کیفیت‌های AV1/x265 «پیشنهادی» برچسب می‌خورند."""
    q = (quality or "").lower()
    return "av1" in q or "x265" in q


def qualities_keyboard(
    group: Dict[str, Any],
    qualities: List[Dict[str, Any]],
):
    rows = []
    for item in qualities:
        quality = item.get("quality") or "نامشخص"
        # R35: تعداد **فایل/قسمتِ** هر کیفیت (مجموع بازه‌های پیام‌ها)،
        # نه تعداد لینک — درخواست کاربر
        # R51: شمارشِ قسمت از دکمه برداشته شد (ترکیب عدد/فارسی/انگلیسی
        # در دکمه bidi را به‌هم می‌زد) — تعداد هر کیفیت در متن پیام است.
        # R52: نمایش بریس + برچسب دقیق «720p [x265] پیشنهادی ⭐️» (درخواست کاربر).
        label = format_quality(quality)
        if _is_recommended(quality):
            label += " پیشنهادی ⭐️"
        rows.append(
            [
                ib(
                    label,
                    callback_data=f"gp_q:{_code_part(quality)}",
                    style="primary",
                )
            ]
        )

    if not rows:
        return None

    return InlineKeyboardMarkup(rows)


def episodes_keyboard(
    group: Dict[str, Any],
    quality: str,
    episodes: List[Dict[str, Any]],
    page: int,
):
    # R51: صفحه‌بندی واقعی — فقط بازه‌های **همین صفحه** دکمه می‌شوند
    # (قبلاً همهٔ بازه‌ها روی هر صفحه تکرار می‌شدند و «صفحه بعد»
    # بی‌معنی بود — همهٔ صفحه‌ها یک چیز بودند).
    chunk = episodes[
        page * EPISODES_PER_PAGE:(page + 1) * EPISODES_PER_PAGE
    ]

    # R50: پنج بازه یا بیشتر ⇒ هر ردیف دو دکمه.
    # R52: با انگلیسی‌شدن برچسب‌ها («Episode»)، ترتیب از **چپ** —
    # اولین بازه سمت چپ (چپ: Episode 1-10، راست: Episode 11-20) — درخواست کاربر.
    two_per_row = len(episodes) >= 5
    buttons = []
    for item in chunk:
        episode = item.get("episode_range") or ""
        label = _episode_label(episode)
        if (item.get("links") or 0) > 1:
            label += f" ({item['links']} فایل)"
        buttons.append(
            ib(
                label,
                callback_data=f"gp_e:{_code_part(episode)}",
                style="primary",
            )
        )

    rows = []
    if two_per_row:
        for i in range(0, len(buttons), 2):
            pair = buttons[i:i + 2]
            rows.append(list(pair))  # R52: بدون معکوس — اولین بازه سمت چپ
    else:
        rows = [[btn] for btn in buttons]

    nav = []
    if page > 0:
        nav.append(ib("⬅️ صفحه قبل", callback_data=f"gp_p:{page - 1}"))
    if (page + 1) * EPISODES_PER_PAGE < len(episodes):
        nav.append(ib("صفحه بعد ➡️", callback_data=f"gp_p:{page + 1}"))
    if nav:
        rows.append(nav)

    # R27: دکمهٔ «بروزرسانی» حذف شد (درخواست کاربر)
    rows.append([ib("◀️ بازگشت به کیفیت‌ها", callback_data="gp_back")])
    return InlineKeyboardMarkup(rows)


# ---------------------------------------------------------------------------
# رندر پنل
# ---------------------------------------------------------------------------
def render_qualities(
    group: Dict[str, Any],
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
) -> Optional[tuple]:
    """(متن، کیبورد) صفحهٔ کیفیت‌ها — None اگر چیزی نباشد."""
    qualities = db.get_group_qualities(group)
    if not qualities:
        return None

    title = _group_title(group)
    # R35: «تعداد قسمت» = تعداد فایل‌های هر کیفیت (نه تعداد لینک)؛
    # اگر بین کیفیت‌ها فرق داشت، تفکیک هر کیفیت هم نوشته می‌شود.
    counts = {
        (item.get("quality") or "نامشخص"): (
            item.get("files") or item.get("episodes") or 0
        )
        for item in qualities
    }
    max_count = max(counts.values()) if counts else 0

    lines = [
        f"🎬 {title}",
        "",
        f"🏵 فصل: {_season_line(group)}",
        f"📊 {len(qualities)} کیفیت",
    ]
    if len(set(counts.values())) <= 1:
        # R52: تعداد همهٔ کیفیت‌ها برابر است ⇒ فقط جمع کل (بدون تفکیک)
        lines.append(f"📺 {max_count} قسمت")
    else:
        # R52: تعداد‌ها متفاوت‌اند ⇒ تفکیک کنار هر کیفیت (نمایش بریس)
        for quality, count in counts.items():
            lines.append(f"  • {format_quality(quality)}: {count} قسمت")
    _bluray = _bluray_line(group)
    if _bluray:
        lines.append(_bluray)
    lines += [
        "",
        pick_text("group_qualities_hint", context)
        or "برای دریافت فایل‌ها یک کیفیت را انتخاب کن:",
    ]

    keyboard = qualities_keyboard(group, qualities)

    # هوشمند: گروه تک‌قسمتی و تک‌کیفیتی ⇒ مستقیم قسمت (بدون کلیک اضافه)
    return "\n".join(lines), keyboard


def _expanded_episodes(
    group: Dict[str, Any], quality: str
) -> List[Dict[str, Any]]:
    """فاز ۱ اصلاحیه: اگر پنل این فصل «فقط نمایشی تکی» باشد (panel_split)،
    هر بازهٔ چندقسمتی به دکمه‌های تک‌قسمتی بسط داده می‌شود؛ رکوردهای
    مدیریت فایل دست‌نخورده می‌مانند. هر آیتم بسط‌یافته `_from_range`
    (بازهٔ مبدأ در uploads) را حمل می‌کند تا تحویل، پیام درست را بردارد."""
    episodes = db.get_group_episodes(group, quality) or []
    if not group.get("panel_split"):
        return episodes
    out: List[Dict[str, Any]] = []
    for item in episodes:
        ep_ids = (
            parse_id_list(item.get("episode_range") or "", allow_zero=True)
            or []
        )
        if len(ep_ids) > 1:
            for ep in ep_ids:
                out.append(
                    {
                        **item,
                        "episode_range": str(ep),
                        "_from_range": item.get("episode_range") or "",
                    }
                )
        else:
            out.append(item)
    return out


def render_episodes(
    group: Dict[str, Any],
    quality: str,
    page: int = 0,
    context: Optional[ContextTypes.DEFAULT_TYPE] = None,
) -> Optional[tuple]:
    episodes = _expanded_episodes(group, quality)
    if not episodes:
        return None

    # R29: در پنل کاربر قسمت‌ها **کوچک به بزرگ** (صعودی) — درخواست کاربر
    episodes.sort(key=lambda item: _episode_sort_key(item.get("episode_range") or ""))
    episodes.reverse()

    pages = max(1, (len(episodes) + EPISODES_PER_PAGE - 1) // EPISODES_PER_PAGE)
    page = min(max(0, page), pages - 1)
    chunk = episodes[page * EPISODES_PER_PAGE:(page + 1) * EPISODES_PER_PAGE]
    if not chunk:
        return None

    title = _group_title(group)
    lines = [
        f"🎬 {title}",
        "",
        f"🏵 فصل: {_season_line(group)}",
        f"📹 کیفیت: {format_quality(quality)}",  # R52
        f"📺 {len(episodes)} {'قسمت' if group.get('panel_split') else 'بازه قسمت'}"
        + (f" · صفحه {page + 1}/{pages}" if pages > 1 else ""),
        "",
        pick_text("group_episodes_hint", context)
        or "برای دریافت فایل‌ها یک قسمت را انتخاب کن:",
    ]
    _bluray = _bluray_line(group)
    if _bluray:
        lines.insert(5, _bluray)

    return "\n".join(lines), episodes_keyboard(group, quality, episodes, page)


# ---------------------------------------------------------------------------
# نمایش پنل
# ---------------------------------------------------------------------------
def _group_panel_photo_row(anime_name: Optional[str]) -> Optional[Dict[str, Any]]:
    """ردیف عکس سفارشی پنل فصل انیمه (۲.۰.۵) یا None."""
    if not anime_name:
        return None
    try:
        return db.get_group_panel_photo(anime_name)
    except Exception:  # noqa: BLE001 — عکس نباید پنل را بشکند
        return None


async def _send_panel_photo(bot, message, text, markup, anime_name):
    """۲.۰.۵: ارسال اولیهٔ پیام پنل با عکس سفارشی انیمه ← بنر یونا.

    خروجی پیام ارسال‌شده یا None (فراخواننده فالبک متن می‌زند)."""
    caption = _fit_caption(text)
    row = _group_panel_photo_row(anime_name)
    if row:
        if row.get("photo_chat_id") not in (None, "") and row.get("photo_msg_id"):
            try:
                return await bot.copy_message(
                    chat_id=message.chat_id,
                    from_chat_id=int(row["photo_chat_id"]),
                    message_id=int(row["photo_msg_id"]),
                    caption=caption,
                    reply_markup=markup,
                )
            except (TelegramError, TypeError, ValueError) as err:
                logger.info("کپی عکس سفارشی پنل لینک فصل ناموفق بود: %s", err)
        if row.get("photo_file_id"):
            try:
                return await message.reply_photo(
                    photo=row["photo_file_id"],
                    caption=caption,
                    reply_markup=markup,
                )
            except TelegramError as err:
                logger.info("ارسال عکس سفارشی پنل لینک فصل ناموفق بود: %s", err)
    if os.path.isfile(SEASON_PANEL_PHOTO_PATH):
        try:
            with open(SEASON_PANEL_PHOTO_PATH, "rb") as photo_file:
                return await message.reply_photo(
                    photo=photo_file,
                    caption=caption,
                    reply_markup=markup,
                )
        except TelegramError as err:
            logger.info("ارسال عکس پنل لینک فصل ناموفق بود: %s", err)
    return None


def _panel_state_anime_name(context) -> Optional[str]:
    """نام انیمهٔ پنل جاری از روی کد اشتراک در state (برای عکس سفارشی)."""
    try:
        state = _panel_state(context)
        code = state.get("code") or ""
        group = db.get_group_link(code) if code else None
        return group.get("anime_name") if group else None
    except Exception:  # noqa: BLE001
        return None


async def _show(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    markup,
    edit: bool = False,
) -> None:
    # پنل لینک فصل پیامِ عکس‌دارِ افقی است: ویرایش صفحه‌ها کپشن همان
    # عکس عوض می‌شود؛ اگر عکس نبود (فالبک قدیمی) ویرایش متن می‌ماند.
    # روی ۲.۰.۸ (بدون تغییر نسخه، گزارش مالک): نوع پیام از خودِ پیامِ
    # کلیک‌شده خوانده می‌شود (نه فقط از state که ممکن است ناهماهنگ شده
    # باشد) و اگر روش اصلی خطا داد، روش مخالف هم امتحان می‌شود تا کلیک
    # کیفیت/قسمت/بازگشت همیشه همان پیام را درجا ویرایش کند، نه اینکه
    # یک پنل تازه بفرستد. پیام تازه فقط وقتی می‌رود که هر دو ویرایش
    # ناموفق باشند — و آن‌وقت هم پنل قبلی اول پاک می‌شود تا دو پنل نماند.
    query = update.callback_query
    if edit and query:
        state = _panel_state(context)
        msg_obj = getattr(query, "message", None)
        if msg_obj is not None and hasattr(msg_obj, "photo"):
            is_photo = bool(getattr(msg_obj, "photo", None))
        else:
            is_photo = bool(state.get("is_photo"))
        msg_ref = state.get("msg")
        errors = []
        for try_photo in (is_photo, not is_photo):
            try:
                if msg_obj is not None:
                    if try_photo:
                        await query.edit_message_caption(
                            caption=_fit_caption(text), reply_markup=markup
                        )
                    else:
                        await query.edit_message_text(text, reply_markup=markup)
                elif msg_ref:
                    cid, mid = msg_ref
                    if try_photo:
                        await context.bot.edit_message_caption(
                            chat_id=cid,
                            message_id=mid,
                            caption=_fit_caption(text),
                            reply_markup=markup,
                        )
                    else:
                        await context.bot.edit_message_text(
                            chat_id=cid,
                            message_id=mid,
                            text=text,
                            reply_markup=markup,
                        )
                else:
                    break
            except (TelegramError, AttributeError, TypeError, ValueError) as err:
                errors.append(err)
                continue
            # ویرایش موفق: state با نوع واقعی پیام هماهنگ می‌شود
            if msg_obj is not None:
                state["msg"] = (msg_obj.chat_id, msg_obj.message_id)
            state["is_photo"] = try_photo
            try:
                context.user_data[PANEL_KEY] = state
            except (AttributeError, TypeError):
                pass
            # R42: صفحهٔ پنل هم تایمر حذف دارد (زمان پنل)
            try:
                _schedule_panel_delete(update, context)
            except Exception:  # noqa: BLE001 — تایمر نباید ویرایش موفق را خراب کند
                pass
            return
        if errors:
            logger.warning("ویرایش پنل گروه ممکن نشد (هر دو روش): %s", errors)
        # فالبک: پنل قبلی پاک شود تا پیام تازه duplicate نسازد
        old_ref = msg_ref
        if old_ref is None and msg_obj is not None:
            old_ref = (msg_obj.chat_id, msg_obj.message_id)
        if old_ref:
            try:
                await context.bot.delete_message(
                    chat_id=old_ref[0], message_id=old_ref[1]
                )
            except (TelegramError, AttributeError, TypeError, ValueError) as err:
                logger.info("حذف پنل قبلی گروه ممکن نشد: %s", err)

    message = update.effective_message
    if message:
        # ۲.۰.۵: عکس سفارشی همین انیمه (اگر ثبت شده) به‌جای بنر یونا
        sent = await _send_panel_photo(
            context.bot, message, text, markup, _panel_state_anime_name(context)
        )
        if sent is None:
            sent = await message.reply_text(text, reply_markup=markup)
        if sent is not None:
            state = _panel_state(context)
            state["msg"] = (message.chat_id, sent.message_id)
            state["is_photo"] = bool(getattr(sent, "photo", None))
            try:
                context.user_data[PANEL_KEY] = state
            except (AttributeError, TypeError):
                pass
            # R42: پیام تازهٔ پنل هم با تایمر «panel» حذف می‌شود
            _schedule_panel_delete(update, context, sent.message_id)

def _schedule_panel_delete(update, context, message_id=None, chat_id=None):
    """R29: زمان‌بندی حذف پیام پنل (صفحهٔ کیفیت/قسمت) با تایمر «panel»."""
    query = update.callback_query if update is not None else None
    message = update.effective_message if update is not None else None
    if query is not None and query.message is not None:
        chat_id = chat_id or query.message.chat_id
        message_id = message_id or query.message.message_id
    elif message is not None:
        chat_id = chat_id or message.chat_id
    if not chat_id or not message_id:
        return
    schedule_delete(context, chat_id, [message_id], kind="panel")


async def deliver_group_panel(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    share_code: str,
) -> bool:
    """ورودی لینک فصل. True = رسیدگی شد (حتی اگر خطا داده شد)."""
    user = update.effective_user
    message = update.effective_message

    if not user or not message:
        return False

    track_user(update)

    group = db.get_group_link(share_code)
    if not group:
        return False

    if (group.get("status") or "active") != "active":
        await message.reply_text(Msg.GROUP_LINK_INACTIVE)
        return True

    missing = await get_not_joined_channels(user.id, context)
    if missing:
        await send_join_prompt(update, context, share_code, missing)
        return True

    payload = render_qualities(group, context)
    if not payload:
        # R26-fix: پیام شفاف + لاگ تشخیصی (قبلاً فقط «فایلی موجود نیست»
        # بود و علت معلوم نمی‌شد).
        all_links = db.get_group_links(
            group.get("anime_name") or "",
            group.get("season_num") or "",
            group.get("part_num") or "",
        )
        same_name = db.get_upload_groups(group.get("anime_name") or "")
        logger.warning(
            "پنل فصل خالی است: code=%s name=%r season=%r part=%r type=%r | "
            "لینک‌های همین کلید=%s (فعال=%s) | گروه‌های همین نام در "
            "uploads=%s",
            group.get("share_code"),
            group.get("anime_name"),
            group.get("season_num"),
            group.get("part_num"),
            group.get("anime_type"),
            len(all_links),
            sum(
                1 for row in all_links
                if (row.get("status") or "active") == "active"
            ),
            [
                (g.get("season_num"), g.get("part_num"), g.get("links"))
                for g in same_name
            ],
        )
        other_groups = db.get_upload_groups(
            group.get("anime_name") or ""
        )
        if not all_links:
            text = Msg.GROUP_LINK_EMPTY
            if len(other_groups) > 1:
                text += "\n" + Msg.GROUP_LINK_OTHER_SEASONS
        else:
            text = Msg.GROUP_LINK_ALL_INACTIVE
        await message.reply_text(text)
        return True

    text, markup = payload
    # R42: خودِ پیام پنل (کیفیت‌ها/قسمت‌ها) با تایمر «پنل» حذف می‌شود
    # (زمان پنل؛ اگر تنظیم نشده باشد از زمان فایل‌ها ارث می‌برد).
    # R43: هیچ خط اطلاع‌رسانی زیر متن پنل نمی‌آید (درخواست کاربر).
    context.user_data[PANEL_KEY] = {
        "code": share_code,
        "quality": None,
        "page": 0,
        "msg": None,
        "is_photo": False,
    }
    # عکس افقی اختصاصی پنل لینک فصل روی همین پیام است (کپشن = متن پنل)؛
    # ۲.۰.۵: عکس سفارشی این انیمه (اگر مالک ثبت کرده) به‌جای بنر یونا؛
    # نبود فایل/خطای ارسال ⇒ فالبک متن مثل قبل.
    panel_msg = await _send_panel_photo(
        context.bot, message, text, markup, group.get("anime_name")
    )
    if panel_msg is None:
        panel_msg = await message.reply_text(text, reply_markup=markup)
    if panel_msg is not None:
        state = context.user_data.get(PANEL_KEY) or {}
        state["msg"] = (message.chat_id, panel_msg.message_id)
        state["is_photo"] = bool(getattr(panel_msg, "photo", None))
        context.user_data[PANEL_KEY] = state
        # R42: تایمر «panel» برای همین پیام — دقیقاً مثل قبل (R29)
        _schedule_panel_delete(
            None, context, panel_msg.message_id, chat_id=message.chat_id
        )
    return True


# ---------------------------------------------------------------------------
# هندلر callback پنل
# ---------------------------------------------------------------------------
def _quality_rows(group: Dict[str, Any]) -> List[Dict[str, Any]]:
    """R38: کیفیت‌های همین گروه (برای تطبیق کد دکمه با فهرست فعلی)."""
    try:
        rows = db.get_group_qualities(group)
    except Exception:          # noqa: BLE001 — پنل نباید به‌خاطر خطای DB بشکند
        logger.exception("خواندن کیفیت‌های پنل ناموفق بود")
        return []
    return rows or []


def _match_quality(group: Dict[str, Any], code: str) -> Optional[str]:
    """R38: کد دکمه ⇒ نام کیفیت (اگر دیگر وجود نداشته باشد None)."""
    for item in _quality_rows(group):
        quality = item.get("quality") or "نامشخص"
        if _code_part(quality) == code:
            return item.get("quality") or "نامشخص"
    return None


def _match_episode_item(
    group: Dict[str, Any], quality: str, code: str
) -> Optional[Dict[str, Any]]:
    """R38: کد دکمه ⇒ آیتم قسمتِ بسط‌یافته (اگر دیگر وجود نداشته باشد None).

    در حالت panel_split هر قسمتِ تک، کد خودش را دارد؛ چند بازهٔ مبدأ که
    قسمت مشترکی داشته باشند اولین تطابق برگردانده می‌شود."""
    for item in _expanded_episodes(group, quality):
        episode = item.get("episode_range") or ""
        if _code_part(episode) == code:
            return item
    return None


async def _send_matched_episode(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    group: Dict[str, Any],
    quality: str,
    item: Dict[str, Any],
) -> None:
    """ارسال آیتم انتخاب‌شده؛ در حالت panel_split فقط پیامِ همان قسمت
    از بازهٔ مبدأ برداشته می‌شود (نگاشت قسمت i ← پیام i)."""
    source = item.get("_from_range") or ""
    episode = item.get("episode_range") or ""
    if source:
        try:
            panel_episode: Optional[int] = int(episode)
        except (TypeError, ValueError):
            panel_episode = None
        await send_episode_files(
            update, context, group, quality, source,
            panel_episode=panel_episode,
        )
    else:
        await send_episode_files(update, context, group, quality, episode)


async def handle_group_panel_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> Optional[int]:
    """R39: دکمه‌های پنل کاربر (کیفیت‌ها ⇄ قسمت‌ها).

    کیفیت/قسمت در state همین پنل نگه داشته می‌شود. پیام پنل با تایمر
    «پنل» حذف می‌شود (R42) و بقیهٔ پنل‌های ربات مثل قبل با باز شدن پنل
    بعدی بسته می‌شوند (این پنل در `register_panels` نیست).
    """
    query = update.callback_query
    if not query or not query.data:
        return None

    data = query.data
    state = _panel_state(context)
    share_code = state.get("code")
    group = db.get_group_link(share_code) if share_code else None

    # --- دکمه‌های پنلِ منقضی/بسته‌شده ---
    if data.startswith(("gp_cancel", "gp_close")):
        await query.answer(Msg.GROUP_PANEL_CLOSED, show_alert=True)
        return None

    if not group:
        await query.answer(Msg.PANEL_CLOSED, show_alert=True)
        return None

    if (group.get("status") or "active") != "active":
        await query.answer(Msg.GROUP_LINK_INACTIVE, show_alert=True)
        return None

    parts = data.split(":")

    # --- انتخاب کیفیت ⇒ صفحهٔ قسمت‌ها ---
    if data.startswith("gp_q:"):
        code = parts[1] if len(parts) > 1 else ""
        quality = _match_quality(group, code)
        if not quality:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return None
        state["quality"] = quality
        state["page"] = 0
        context.user_data[PANEL_KEY] = state

        # هوشمند (سینمایی/OVA تک‌قسمتی): لیست یک‌قسمتی نشان داده نمی‌شود
        episodes = _expanded_episodes(group, quality)
        if len(episodes) == 1:
            await query.answer()
            await _send_matched_episode(
                update, context, group, quality, episodes[0]
            )
            return None

        payload = render_episodes(group, quality, 0, context)
        if not payload:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return None
        await query.answer()
        await _show(update, context, payload[0], payload[1], edit=True)
        return None

    # --- صفحه‌بندی قسمت‌ها ---
    if data.startswith("gp_p:"):
        page = 0
        if len(parts) > 1:
            try:
                page = int(parts[1])
            except ValueError:
                page = 0
        quality = state.get("quality")
        if not quality:
            await query.answer(Msg.GROUP_PANEL_CLOSED, show_alert=True)
            return None
        payload = render_episodes(group, quality, page, context)
        if not payload:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return None
        state["page"] = page
        context.user_data[PANEL_KEY] = state
        await query.answer()
        await _show(update, context, payload[0], payload[1], edit=True)
        return None

    # --- بازگشت به کیفیت‌ها ---
    if data.startswith("gp_back"):
        payload = render_qualities(group, context)
        if not payload:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return None
        state.pop("quality", None)
        context.user_data[PANEL_KEY] = state
        await query.answer()
        await _show(update, context, payload[0], payload[1], edit=True)
        return None

    # --- ارسال فایل‌های یک قسمت ---
    if data.startswith("gp_e:"):
        code = parts[1] if len(parts) > 1 else ""
        quality = state.get("quality")
        if not quality:
            await query.answer(Msg.GROUP_PANEL_CLOSED, show_alert=True)
            return None
        item = _match_episode_item(group, quality, code)
        if item is None:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return None
        await query.answer()
        await _send_matched_episode(update, context, group, quality, item)
        return None

    await query.answer(Msg.INVALID_COMMAND)
    return None


# ---------------------------------------------------------------------------
# ارسال فایل‌ها
# ---------------------------------------------------------------------------
async def send_episode_files(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    group: Dict[str, Any],
    quality: str,
    episode: str,
    panel_episode: Optional[int] = None,
) -> None:
    # panel_episode (فاز ۱ اصلاحیه): فقط پیامِ همین قسمتِ تک از بازهٔ
    # مبدأ ارسال شود (نگاشت قسمت i ← پیام i با شرط برابری طول دو فهرست).
    """همهٔ فایل‌های یک قسمت در یک کیفیت را ارسال می‌کند (+ حذف خودکار)."""
    user = update.effective_user
    chat = update.effective_chat
    query = update.callback_query
    message = update.effective_message

    if not user or not chat or (not message and not query):
        return

    rows = [
        row for row in db.get_group_links(
            group.get("anime_name", ""),
            group.get("season_num") or "",
            group.get("part_num") or "",
            episode_range=episode,
            anime_type=group.get("anime_type") or None,
        )
        if (row.get("quality") or "") == quality
    ]

    if not rows:
        if query:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
        return

    missing = await get_not_joined_channels(user.id, context)
    if missing:
        await send_join_prompt(update, context, group.get("share_code"), missing)
        return

    chat_id = chat.id
    panel_ids: List[int] = []          # تایمر «panel»
    file_ids: List[int] = []           # تایمر «files» (مثل لینک عادی)
    failed_ids: List[int] = []
    final_msg_ids: List[int] = []      # پیام‌های پایانیِ هر آپلود (دکمهٔ گزارش)

    loop = asyncio.get_running_loop()
    prep = await message.reply_text(pick_text("preparing_files", context) or Msg.PREPARING) if message else None
    if prep:
        panel_ids.append(prep.message_id)

    sent_count = 0
    delivered: List[Dict[str, Any]] = []   # (upload_data، تعداد ارسال‌شده)
    delivered_sessions: List[str] = []

    # ۲.۰.۳: کپشن رندوم برای کل این ارسال یک‌بار انتخاب می‌شود
    from .captions import pick_caption_for_batch

    batch_caption = pick_caption_for_batch()

    for row in rows:
        if (row.get("status") or "active") != "active":
            continue

        session_id = row.get("session_id")
        upload_data = db.get_upload(session_id) if session_id else None
        if not upload_data:
            continue

        msg_ids = parse_id_list(upload_data.get("channel_msg_range"))
        if not msg_ids:
            continue

        if panel_episode is not None:
            eps = (
                parse_id_list(
                    upload_data.get("episode_range") or "", allow_zero=True
                )
                or []
            )
            if panel_episode not in eps or len(eps) != len(msg_ids):
                continue
            msg_ids = [msg_ids[eps.index(panel_episode)]]

        raw_from = upload_data.get("channel_chat_id")
        try:
            from_chat_id = int(raw_from) if raw_from not in (None, "") else None
        except (TypeError, ValueError):
            from_chat_id = None
        if from_chat_id is None:
            from_chat_id = (
                int(config.DATABASES[0]["chat_id"]) if config.DATABASES else None
            )
        if from_chat_id is None:
            continue

        before = sent_count
        for msg_id in msg_ids:
            for attempt in (1, 2):
                try:
                    copied = await copy_upload_message(
                        context.bot, chat_id, from_chat_id, msg_id,
                        upload_data=upload_data,  # R55: متغیرهای کپشن
                        caption_pick=batch_caption,  # ۲.۰.۳: یک کپشن برای کل بچ
                    )
                    file_ids.append(copied.message_id)
                    sent_count += 1
                    break
                except RetryAfter as error:
                    if attempt == 2:
                        failed_ids.append(msg_id)
                        break
                    await asyncio.sleep(error.retry_after + 1)
                except TelegramError as err:
                    logger.warning("ارسال فایل %s ناموفق بود: %s", msg_id, err)
                    failed_ids.append(msg_id)
                    break

        if sent_count > before:
            # ۲.۰.۵: در حالت تکی (panel_episode) فوتر تحویل باید همان
            # قسمتِ ارسالی را نشان دهد، نه کل بازهٔ لینک (مثلاً 1-6).
            display_upload = upload_data
            if panel_episode is not None:
                display_upload = {
                    **upload_data,
                    "episode_range": str(panel_episode),
                }
            delivered.append(
                {
                    "upload": display_upload,
                    "count": sent_count - before,
                    "session_id": session_id,
                }
            )
            if session_id and session_id not in delivered_sessions:
                delivered_sessions.append(session_id)

    # آمار: برای هر لینکِ واقعاً ارسال‌شده یک رکورد دانلود ثبت می‌شود
    # (کلید خارجی downloads.session_id به uploads وصل است، نه به کد فصل).
    for session_id in delivered_sessions:
        try:
            db.record_download(session_id, user.id)
        except Exception as err:      # noqa: BLE001 — آمار نباید تحویل را بشکند
            logger.warning("ثبت دانلود ناموفق بود: %s", err)

    # فاز ب۵: معرفی یک‌باره‌ی پنل یونا بعد از اولین دانلود (تصمیم مالک)
    if delivered_sessions:
        try:
            from .yuna_panel import maybe_send_yuna_intro

            await maybe_send_yuna_intro(context, user.id)
        except Exception:  # noqa: BLE001 — معرفی نباید تحویل را بشکند
            logger.warning("معرفی پنل یونا ناموفق بود", exc_info=True)

    # R28: پیام پایانی + دکمهٔ گزارش، **دقیقاً** مثل لینک‌های عادی
    for item in delivered:
        upload_data = item["upload"]
        final_text = build_final_text(upload_data, item["count"], context=context)
        try:
            final_msg = await (message or query.message).reply_text(
                final_text,
                reply_markup=report_keyboard(str(item.get("session_id") or "")),
            )
        except TelegramError as err:
            logger.warning("ارسال پیام پایانی ناموفق بود: %s", err)
            continue
        final_msg_ids.append(final_msg.message_id)

    notice_id = None
    if delivered:
        # R31: پیام «🗑️ … ثانیه» جزو **فایل‌ها** است و باید دقیقاً با
        # همان‌ها (و با همان زمان) پاک شود — قبلاً اشتباهاً در سبد تایمر
        # «پنل» می‌رفت و زودتر پاک می‌شد (باگ گزارش‌شده).
        notice = await (message or query.message).reply_text(
            deletion_notice_text("files")
        )
        notice_id = notice.message_id

    finished_at = loop.time()

    # R30: پیام موقت «⏳ در حال آماده‌سازی…» بلافاصله بعد از پایان ارسال
    # پاک می‌شود (قبلاً تا ۳۰ ثانیه می‌ماند و با حذف فایل‌ها قاطی می‌شد).
    if prep is not None:
        try:
            await context.bot.delete_message(
                chat_id=chat_id, message_id=prep.message_id
            )
        except TelegramError as err:
            logger.info("حذف پیام آماده‌سازی ممکن نشد: %s", err)
        panel_ids = [mid for mid in panel_ids if mid != prep.message_id]

    # R28/R30: فایل‌ها و پیام‌های پایانی با تایمر «فایل‌های آپلود» پاک
    # می‌شوند — شمارش از **پایان ارسال** (یک زمان مشترک، بدون تکرار).
    if file_ids or notice_id:
        schedule_delete(
            context,
            chat_id,
            file_ids + ([notice_id] if notice_id else []),
            kind="files",
            start_at=finished_at,
        )
    for final_id in final_msg_ids:
        keep_report_button(
            context, chat_id, final_id, kind="files", start_at=finished_at
        )

    # R28: خودِ پنل (پیام‌های توضیحی) تایمر مستقل دارد
    if panel_ids:
        schedule_delete(context, chat_id, panel_ids, kind="panel")

    if failed_ids:
        # R22: با فهرست‌های بلند، پیام از سقف تلگرام رد نشود
        shown = failed_ids[:50]
        rest = len(failed_ids) - len(shown)
        header = "⚠️ بعضی پیام‌ها ارسال نشدند. لطفاً آیدی‌های زیر را بررسی کن:\n"
        if rest > 0:
            header = f"⚠️ {len(failed_ids)} پیام ارسال نشد. ۵۰ آیدی اول:\n"
        try:
            await (message or query.message).reply_text(
                header + ", ".join(str(mid) for mid in shown)
            )
        except TelegramError as err:
            logger.warning("ارسال فهرست خطا ناموفق بود: %s", err)
