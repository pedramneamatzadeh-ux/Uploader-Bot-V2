"""فاز ب: پنل کاربر یونا.

ورود: کاربر در چت خصوصی دقیقاً «یونا» می‌نویسد (تصمیم مالک).
پنل روی یک پیام عکس (آواتار) زندگی می‌کند و زیرصفحه‌ها با ویرایش
کپشن همان پیام جابه‌جا می‌شوند — همان الگوی پنل فصل، با این تفاوت
که پنل یونا تایمر حذف خودکار ندارد و دکمه‌ی بستن دارد.

این هندلر باید در application.py «بعد از» مکالمه‌ها ثبت شود تا
کلمه‌ی یونا وسط یک فلو (مثلاً متن گزارش) پنل را باز نکند.
"""

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

from telegram import InlineKeyboardMarkup, Update
from telegram.error import TelegramError
from telegram.ext import ContextTypes

from ..constants import Msg, format_quality  # R52: نمایش بریسی کیفیت
from ..database import db
from ..keyboards import ib
from ..utils import fmt_tehran, format_anime_title, track_user
from ..yuna_texts import pick_text
from .group_panel import deliver_group_panel

logger = logging.getLogger(__name__)

PANEL_KEY = "yuna_panel"
HISTORY_PAGE_SIZE = 4
FAVORITES_PAGE_SIZE = 4

_PROJECT_ROOT = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)
_AVATAR_PATH = os.path.join(
    _PROJECT_ROOT, "assets", "images", "yuna", "yuna_shiro_avatar_pop_anime.jpg"
)

_TRIGGER_WORDS = {"یونا", "yuna"}
_TRIGGER_STRIP_CHARS = " .!؟?،؛:\"'«»()[]{}"


def _is_yuna_trigger(text: Optional[str]) -> bool:
    """فقط خودِ کلمه‌ی یونا (با اختلاف‌های جزئی) تریگر است."""
    if not text:
        return False
    cleaned = text.strip().strip(_TRIGGER_STRIP_CHARS).strip().lower()
    return cleaned in _TRIGGER_WORDS


def _fit(text: str, limit: int = 1000) -> str:
    """برش امن برای سقف کپشن عکس تلگرام (۱۰۲۴)."""
    text = text or ""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip() + "…"


def _state(context: ContextTypes.DEFAULT_TYPE) -> Dict[str, Any]:
    try:
        state = context.user_data.get(PANEL_KEY)
    except (AttributeError, TypeError):
        return {}
    return state if isinstance(state, dict) else {}


def _set_state(context: ContextTypes.DEFAULT_TYPE, state: Dict[str, Any]) -> None:
    try:
        context.user_data[PANEL_KEY] = state
    except (AttributeError, TypeError):
        pass


def _title(row: Dict[str, Any]) -> str:
    """عنوان یکدست فصل (همان قواعد پنل فصل)."""
    anime_name = row.get("anime_name") or ""
    anime_type = row.get("anime_type") or ""
    display = db.get_display_for(
        anime_name,
        row.get("season_num") or "",
        row.get("part_num") or "",
    ) or anime_name
    # برخلاف پنل فصل، در پنل یونا شماره‌ی سینمایی هم می‌آید («سینمایی شماره ۱»)
    # تا چند فیلمِ یک انیمه در لیست آثار دیگر با هم اشتباه نشوند.
    return format_anime_title(
        display,
        row.get("season_num") or "",
        row.get("part_num") or "",
        anime_type,
        None,
    )


def _short_title(row: Dict[str, Any], limit: int = 32) -> str:
    title = _title(row)
    if len(title) > limit:
        title = title[: limit - 1].rstrip() + "…"
    return title


# ---------------------------------------------------------------------------
# کیبوردها (سازنده‌های خالص — بدون تماس با تلگرام)
# ---------------------------------------------------------------------------
def home_keyboard(proactive_enabled: bool) -> InlineKeyboardMarkup:
    """چیدمان دوتایی: دکمه‌های مرتبط کنار هم.

    ردیف‌ها: کتابخانه‌ی من (تاریخچه+علاقه‌مندی‌ها)، گرفتن انیمه
    (درخواست+غافلگیری)، و ارتباط با یونا/تیم (پشتیبانی سبز کنار
    کلید پیام گاه‌به‌گاه یونا — درخواست مالک).
    """
    pro_label = (
        "🔔 پیام یونا: روشن" if proactive_enabled else "🔕 پیام یونا: خاموش"
    )
    return InlineKeyboardMarkup(
        [
            [
                ib("🕘 تاریخچه من", callback_data="yuna:hist:0", style="primary"),
                ib("⭐ علاقه‌مندی‌ها", callback_data="yuna:favs:0", style="primary"),
            ],
            [
                ib("📥 درخواست انیمه", callback_data="yuna:req", style="primary"),
                ib("🎲 یه انیمه انتخاب کن", callback_data="yuna:surprise", style="primary"),
            ],
            [
                ib("🛟 پشتیبانی", callback_data="yuna:sup", style="success"),  # سبز
                ib(pro_label, callback_data="yuna:pro"),
            ],
            [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
        ]
    )


def _back_rows() -> List[List[Any]]:
    return [
        [
            ib("🌿 پنل یونا", callback_data="yuna:home"),
            ib("❌ بستن پنل", callback_data="yuna:close", style="danger"),
        ]
    ]


def back_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(_back_rows())


def _nav_rows(page: int, total_pages: int, prefix: str) -> List[List[Any]]:
    if total_pages <= 1:
        return []
    nav = []
    if page > 0:
        nav.append(ib("⬅️ صفحه قبل", callback_data=f"{prefix}:{page - 1}"))
    if page + 1 < total_pages:
        nav.append(ib("صفحه بعد ➡️", callback_data=f"{prefix}:{page + 1}"))
    return [nav] if nav else []


def history_keyboard(
    items: List[Tuple[Dict[str, Any], bool]],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    rows = []
    for idx, (row, is_fav) in enumerate(items):
        rows.append(
            [
                ib(
                    f"🎬 {_short_title(row)}",
                    callback_data=f"yuna:hist_open:{idx}",
                    style="primary",
                ),
                ib(
                    "⭐" if is_fav else "☆",
                    callback_data=f"yuna:hist_fav:{idx}",
                    style="primary",  # آبی (درخواست مالک) — نه سبز پیش‌فرض
                ),
            ]
        )
    rows += _nav_rows(page, total_pages, "yuna:hist")
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def favorites_keyboard(
    items: List[Dict[str, Any]],
    page: int,
    total_pages: int,
) -> InlineKeyboardMarkup:
    rows = []
    for idx, row in enumerate(items):
        rows.append(
            [
                ib(
                    f"🎬 {_short_title(row)}",
                    callback_data=f"yuna:fav_open:{idx}",
                    style="primary",
                ),
                ib("🗑️", callback_data=f"yuna:fav_del:{idx}", style="danger"),
            ]
        )
    rows += _nav_rows(page, total_pages, "yuna:favs")
    rows += _back_rows()
    return InlineKeyboardMarkup(rows)


def surprise_keyboard(sent: bool = False) -> InlineKeyboardMarkup:
    """کیبورد غافلگیری در دو حالت.

    قبل از ارسال (sent=False): «بفرستش» هست و انیمه فقط پیشنهاد شده —
    ارسال واقعی فقط وقتی است که کاربر همین دکمه را بزند (درخواست مالک).
    بعد از ارسال: دکمه‌ی ارسال حذف می‌شود تا دوباره فرستاده نشود.
    """
    if sent:
        return InlineKeyboardMarkup(
            [
                [
                    ib("🎲 یکی دیگه", callback_data="yuna:surprise", style="primary"),
                    ib("🌿 پنل یونا", callback_data="yuna:home"),
                ],
                [ib("❌ بستن پنل", callback_data="yuna:close", style="danger")],
            ]
        )
    return InlineKeyboardMarkup(
        [
            [
                ib("📤 بفرستش", callback_data="yuna:surprise_send", style="success"),
                ib("🎲 یکی دیگه", callback_data="yuna:surprise", style="primary"),
            ],
            [
                ib("🌿 پنل یونا", callback_data="yuna:home"),
                ib("❌ بستن پنل", callback_data="yuna:close", style="danger"),
            ],
        ]
    )


# ---------------------------------------------------------------------------
# متن صفحات (سازنده‌های خالص)
# ---------------------------------------------------------------------------
def home_text(user_id: int, context: ContextTypes.DEFAULT_TYPE) -> str:
    line = pick_text("panel_welcome", context) or "🌿 سلام!"
    text = f"{line}\n\nیه گزینه انتخاب کن:"
    try:
        totals = db.get_user_download_totals(user_id)
    except Exception:  # noqa: BLE001 — آمار نباید خانه‌ی پنل را بشکند
        logger.warning("آمار شخص در پنل یونا خوانده نشد", exc_info=True)
        totals = {}
    last = (totals or {}).get("last")
    if last:
        quality = last.get("quality") or ""
        suffix = f" • {format_quality(quality)}" if quality else ""
        text += f"\n\n📺 آخرین بار: {_title(last)}{suffix}"
    return _fit(text)


def history_text(
    rows: List[Dict[str, Any]],
    page: int,
    total_pages: int,
    totals: Dict[str, Any],
) -> str:
    lines = [
        "🕘 تاریخچه دانلود تو",
        f"📥 {totals.get('total', 0)} فایل • 🎬 {totals.get('groups', 0)} فصل",
        "",
    ]
    for row in rows:
        quality = format_quality(row.get("last_quality") or "—")
        lines.append(f"🎬 {_title(row)} • {quality}")
        lines.append(f"🕐 {fmt_tehran(row.get('last_at'))}")
    if total_pages > 1:
        lines.append(f"\nصفحه {page + 1}/{total_pages}")
    lines.append("\n⭐ = افزودن به علاقه‌مندی‌ها")
    return _fit("\n".join(lines))


def favorites_text(
    rows: List[Dict[str, Any]],
    page: int,
    total_pages: int,
) -> str:
    lines = ["⭐ انیمه‌های موردعلاقه‌ات", ""]
    for row in rows:
        lines.append(f"🎬 {_title(row)}")
        if row.get("created_at"):
            lines.append(f"⭐ از {fmt_tehran(row.get('created_at'))}")
    if total_pages > 1:
        lines.append(f"\nصفحه {page + 1}/{total_pages}")
    return _fit("\n".join(lines))


def surprise_text(
    group: Dict[str, Any],
    others: List[Dict[str, Any]],
    context: ContextTypes.DEFAULT_TYPE,
) -> str:
    """متن غافلگیری: پیشنهاد فصل اول + آثار دیگر همان انیمه (متنی)."""
    lines = [
        pick_text("surprise_pick", context) or "🎲",
        "",
        f"🎬 {_title(group)}",
    ]
    if others:
        lines.append("")
        lines.append(pick_text("surprise_others_title", context) or "📚 آثار دیگه‌ش:")
        shown = others[:8]
        lines += [f"• {_title(row)}" for row in shown]
        if len(others) > len(shown):
            lines.append(f"… و {len(others) - len(shown)} اثر دیگه هم هست")
    elif (group.get("anime_type") or "") == "سینمایی":
        # انیمه‌ی تک‌سینماییِ بی‌فصل: «فصل» گفتن درست نیست.
        lines.append("")
        lines.append(
            pick_text("surprise_only_movie", context)
            or "فعلاً فقط همین سینمایی رو داریم 🎬"
        )
    else:
        lines.append("")
        lines.append(pick_text("surprise_only", context))
    return _fit("\n".join(lines))


# ---------------------------------------------------------------------------
# نمایش پنل (یک پیام: عکس + کپشن، ویرایش درجا)
# ---------------------------------------------------------------------------
async def _show(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    text: str,
    markup: Optional[InlineKeyboardMarkup],
) -> bool:
    state = _state(context)
    chat = update.effective_chat
    query = update.callback_query
    if chat is None and query is not None and query.message is not None:
        chat = query.message.chat
    if chat is None:
        return False
    chat_id = chat.id

    msg_ref = state.get("msg")
    if msg_ref:
        cid, mid = msg_ref
        try:
            if state.get("is_photo"):
                await context.bot.edit_message_caption(
                    chat_id=cid,
                    message_id=mid,
                    caption=_fit(text),
                    reply_markup=markup,
                )
            else:
                await context.bot.edit_message_text(
                    chat_id=cid,
                    message_id=mid,
                    text=_fit(text, 4096),
                    reply_markup=markup,
                )
            return True
        except TelegramError as err:
            logger.info("ویرایش پیام پنل یونا ممکن نشد: %s", err)

    sent = None
    if not msg_ref and os.path.isfile(_AVATAR_PATH):
        try:
            with open(_AVATAR_PATH, "rb") as photo_file:
                sent = await context.bot.send_photo(
                    chat_id=chat_id,
                    photo=photo_file,
                    caption=_fit(text),
                    reply_markup=markup,
                )
        except TelegramError as err:
            logger.info("ارسال عکس پنل یونا ناموفق بود: %s", err)
            sent = None
    if sent is None:
        sent = await context.bot.send_message(
            chat_id=chat_id,
            text=_fit(text, 4096),
            reply_markup=markup,
        )

    state["msg"] = (chat_id, sent.message_id)
    state["is_photo"] = bool(getattr(sent, "photo", None))
    _set_state(context, state)
    return True


async def open_panel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """خانه‌ی پنل یونا را نشان می‌دهد (ویرایش اگر باز است، وگرنه عکس تازه)."""
    user = update.effective_user
    if not user:
        return
    track_user(update)
    text = home_text(user.id, context)
    try:
        proactive = db.get_yuna_proactive(user.id)
    except Exception:  # noqa: BLE001
        proactive = True
    await _show(update, context, text, home_keyboard(proactive))


async def yuna_trigger(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """تریگر متنی «یونا» — بعد از مکالمه‌ها ثبت می‌شود (رجوع به application)."""
    message = update.effective_message
    if not message or not update.effective_user:
        return
    if not _is_yuna_trigger(message.text or ""):
        return
    # بازشدن تازه: وضعیت قبلی پنل پاک می‌شود تا عکس/خوشامد تازه بیاید
    try:
        context.user_data.pop(PANEL_KEY, None)
        context.user_data.pop("group_panel", None)
    except Exception:  # noqa: BLE001
        pass
    await open_panel(update, context)


def _item(state: Dict[str, Any], key: str, raw_idx: str) -> Optional[Dict[str, Any]]:
    try:
        idx = int(raw_idx)
    except (TypeError, ValueError):
        return None
    items = state.get(key) or []
    if 0 <= idx < len(items) and isinstance(items[idx], dict):
        return items[idx]
    return None


async def _open_group(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    row: Dict[str, Any],
) -> None:
    link = db.get_or_create_group_link(
        row.get("anime_name") or "",
        row.get("season_num") or "",
        row.get("part_num") or "",
        row.get("anime_type") or "",
    )
    await deliver_group_panel(update, context, link["share_code"])


async def _render_history(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
) -> None:
    total_groups = db.count_user_history(user_id)
    total_pages = max(1, (total_groups + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)

    state = _state(context)
    if total_groups == 0:
        state["hist_items"] = []
        state["hist_page"] = 0
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("history_empty", context),
            back_keyboard(),
        )
        return

    rows = db.get_user_history(
        user_id, HISTORY_PAGE_SIZE, page * HISTORY_PAGE_SIZE
    )
    items: List[Tuple[Dict[str, Any], bool]] = []
    for row in rows:
        is_fav = db.is_user_favorite(
            user_id,
            row.get("anime_name") or "",
            row.get("season_num") or "",
            row.get("part_num") or "",
            row.get("anime_type") or "",
        )
        items.append((row, is_fav))

    state["hist_items"] = [row for row, _ in items]
    state["hist_page"] = page
    _set_state(context, state)

    totals = db.get_user_download_totals(user_id)
    await _show(
        update,
        context,
        history_text(rows, page, total_pages, totals),
        history_keyboard(items, page, total_pages),
    )


async def _render_favorites(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
) -> None:
    total = db.count_user_favorites(user_id)
    total_pages = max(1, (total + FAVORITES_PAGE_SIZE - 1) // FAVORITES_PAGE_SIZE)
    page = min(max(0, page), total_pages - 1)

    state = _state(context)
    if total == 0:
        state["fav_items"] = []
        state["fav_page"] = 0
        _set_state(context, state)
        await _show(
            update,
            context,
            pick_text("favorite_empty", context),
            back_keyboard(),
        )
        return

    rows = db.get_user_favorites(
        user_id, FAVORITES_PAGE_SIZE, page * FAVORITES_PAGE_SIZE
    )
    state["fav_items"] = rows
    state["fav_page"] = page
    _set_state(context, state)
    await _show(
        update,
        context,
        favorites_text(rows, page, total_pages),
        favorites_keyboard(rows, page, total_pages),
    )


async def handle_yuna_callback(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> None:
    """دکمه‌های پنل یونا (الگوی yuna:...)."""
    query = update.callback_query
    if not query or not query.data or not query.from_user:
        return
    user_id = query.from_user.id
    data = query.data
    state = _state(context)

    # --- بستن پنل ---
    if data == "yuna:close":
        await query.answer()
        text = pick_text("panel_closed", context) or "🌿 پنل بسته شد."
        msg_ref = state.get("msg")
        closed = False
        if msg_ref:
            cid, mid = msg_ref
            try:
                if state.get("is_photo"):
                    await context.bot.edit_message_caption(
                        chat_id=cid, message_id=mid, caption=_fit(text),
                        reply_markup=None,
                    )
                else:
                    await context.bot.edit_message_text(
                        chat_id=cid, message_id=mid, text=_fit(text, 4096),
                        reply_markup=None,
                    )
                closed = True
            except TelegramError:
                closed = False
        if not closed and update.effective_chat is not None:
            try:
                await context.bot.send_message(
                    chat_id=update.effective_chat.id, text=_fit(text, 4096)
                )
            except TelegramError:
                pass
        try:
            context.user_data.pop(PANEL_KEY, None)
        except Exception:  # noqa: BLE001
            pass
        return

    # --- خانه ---
    if data in ("yuna:home", "yuna:open"):
        await query.answer()
        await open_panel(update, context)
        return

    # از اینجا به بعد پیام پنل باید در state باشد
    if not state.get("msg"):
        await query.answer(
            pick_text("error_soft", context) or Msg.PANEL_CLOSED,
            show_alert=True,
        )
        return

    parts = data.split(":")

    # --- تاریخچه ---
    if data.startswith("yuna:hist:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_history(update, context, user_id, page)
        return

    if data.startswith("yuna:hist_open:"):
        row = _item(state, "hist_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        await query.answer()
        await _open_group(update, context, row)
        return

    if data.startswith("yuna:hist_fav:"):
        row = _item(state, "hist_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        result = db.toggle_user_favorite(
            user_id,
            row.get("anime_name") or "",
            row.get("season_num") or "",
            row.get("part_num") or "",
            row.get("anime_type") or "",
        )
        if result == "full":
            await query.answer(pick_text("favorite_full", context), show_alert=True)
            return
        await query.answer(
            "⭐ به علاقه‌مندی‌ها اضافه شد" if result == "added" else "⭐ برداشته شد"
        )
        await _render_history(update, context, user_id, int(state.get("hist_page") or 0))
        return

    # --- علاقه‌مندی‌ها ---
    if data.startswith("yuna:favs:"):
        await query.answer()
        try:
            page = int(parts[2]) if len(parts) > 2 else 0
        except ValueError:
            page = 0
        await _render_favorites(update, context, user_id, page)
        return

    if data.startswith("yuna:fav_open:"):
        row = _item(state, "fav_items", parts[2] if len(parts) > 2 else "")
        if not row:
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        await query.answer()
        await _open_group(update, context, row)
        return

    if data.startswith("yuna:fav_del:"):
        row = _item(state, "fav_items", parts[2] if len(parts) > 2 else "")
        if not row or not row.get("id"):
            await query.answer(Msg.GROUP_LINK_EMPTY, show_alert=True)
            return
        db.delete_user_favorite(int(row["id"]), user_id)
        await query.answer("🗑️ برداشته شد")
        await _render_favorites(
            update, context, user_id, int(state.get("fav_page") or 0)
        )
        return

    # --- غافلگیری: فقط پیشنهاد (ارسال با دکمه‌ی «بفرستش» است) ---
    if data == "yuna:surprise":
        await query.answer()
        suggestion = db.get_random_anime_suggestion(
            state.get("last_surprise_name")
        )
        if not suggestion:
            await _show(
                update,
                context,
                pick_text("error_soft", context),
                back_keyboard(),
            )
            return
        group = suggestion["group"]
        state = _state(context)
        state["last_surprise_name"] = group.get("anime_name")
        state["last_surprise_code"] = group.get("share_code")
        _set_state(context, state)
        # درخواست مالک: زدن «یه انیمه انتخاب کن» درجا انیمه را نمی‌فرستد؛
        # فقط پیشنهاد را نشان می‌دهد و ارسال با دکمه‌ی «بفرستش» است.
        await _show(
            update,
            context,
            surprise_text(group, suggestion["others"], context),
            surprise_keyboard(),
        )
        return

    # --- غافلگیری: ارسال پیشنهاد فعلی با دکمه‌ی «بفرستش» ---
    if data == "yuna:surprise_send":
        share_code = state.get("last_surprise_code") or ""
        if not share_code:
            await query.answer(
                "اول 🎲 یه انیمه انتخاب کن، بعد بفرستش 🌿",
                show_alert=True,
            )
            return
        await query.answer("📤 در حال ارسال…")
        await deliver_group_panel(update, context, share_code)
        # دکمه‌ی ارسال حذف می‌شود تا با یک کیبورد کهنه دوباره ارسال نشود.
        try:
            await query.edit_message_reply_markup(
                reply_markup=surprise_keyboard(sent=True)
            )
        except TelegramError as err:
            logger.info("حذف دکمه‌ی ارسال غافلگیری ممکن نشد: %s", err)
        return

    # --- پیام‌های گاه‌به‌گاه روشن/خاموش ---
    if data == "yuna:pro":
        current = db.get_yuna_proactive(user_id)
        db.set_yuna_proactive(user_id, not current)
        await query.answer(
            "🔔 پیام‌های گاه‌به‌گاه یونا روشن شد"
            if not current
            else "🔕 پیام‌های گاه‌به‌گاه یونا خاموش شد"
        )
        await open_panel(update, context)
        return

    # --- درخواست و پشتیبانی: در زیرفازهای ب۳/ب۴ ساخته می‌شوند ---
    if data in ("yuna:req", "yuna:sup"):
        await query.answer()
        await _show(
            update,
            context,
            pick_text("coming_soon", context),
            back_keyboard(),
        )
        return

    await query.answer(Msg.INVALID_COMMAND)
