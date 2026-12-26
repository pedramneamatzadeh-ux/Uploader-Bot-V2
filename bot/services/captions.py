# -*- coding: utf-8 -*-
"""R55 — سیاست کپشن فایل‌های ارسالی (لینک کیفیت + پنل لینک فصل).

حالت‌ها (پنل «🧾 کپشن فایل‌ها» در تنظیمات — درخواست کاربر):

* 🚫 بدون کپشن (`none`) — رفتار پیش‌فرض R46: کپشن کانال حذف می‌شود.
* 🗄 کپشن کانال (`channel`) — کپی معمولی با کپشنِ ذخیره‌شده در کانال.
* 📌 یک متن ثابت (`fixed`) — یک متن دلخواه از ذخیره‌شده‌ها برای همهٔ
  فایل‌ها ارسال می‌شود.
* 🎲 رندوم بین انتخاب‌شده‌ها (`random_selected`) — هر بار یکی از متن‌هایی
  که مالک تیک زده است.
* 🎲 رندوم بین همه (`random_all`) — هر بار یکی از کل متن‌ها.

سازگاری: اگر `caption_mode` تنظیم نشده باشد، از کلید قدیمی R46
(`send_without_caption`) ساخته می‌شود. متغیرهای {name} {season} {part}
{quality} {episode} در لحظهٔ ارسال با اطلاعات همان فایل پر می‌شوند.
"""

import logging
import random
from typing import Any, Dict, Optional

from ..config import config
from ..database import db

logger = logging.getLogger(__name__)

MODE_NONE = "none"
MODE_CHANNEL = "channel"
MODE_FIXED = "fixed"
MODE_RANDOM_SELECTED = "random_selected"
MODE_RANDOM_ALL = "random_all"
VALID_MODES = (
    MODE_NONE,
    MODE_CHANNEL,
    MODE_FIXED,
    MODE_RANDOM_SELECTED,
    MODE_RANDOM_ALL,
)

MODE_LABELS = {
    MODE_NONE: "🚫 بدون کپشن",
    MODE_CHANNEL: "🗄 کپشن کانال",
    MODE_FIXED: "📌 یک متن ثابت",
    MODE_RANDOM_SELECTED: "🎲 رندوم بین انتخاب‌شده‌ها",
    MODE_RANDOM_ALL: "🎲 رندوم بین همهٔ متن‌ها",
}

MODE_SHORT_LABELS = {
    MODE_NONE: "بدون کپشن",
    MODE_CHANNEL: "کپشن کانال",
    MODE_FIXED: "یک متن ثابت",
    MODE_RANDOM_SELECTED: "رندوم بین انتخاب‌شده‌ها",
    MODE_RANDOM_ALL: "رندوم بین همه",
}


def effective_caption_mode() -> str:
    """حالت مؤثر — اگر تنظیم نشده باشد از کلید قدیمی R46 ساخته می‌شود."""
    mode = (getattr(config, "CAPTION_MODE", "") or "").strip()
    if mode in VALID_MODES:
        return mode
    return (
        MODE_NONE
        if getattr(config, "SEND_WITHOUT_CAPTION", True)
        else MODE_CHANNEL
    )


def caption_mode_label() -> str:
    return MODE_LABELS.get(
        effective_caption_mode(), MODE_LABELS[MODE_NONE]
    )


def caption_mode_short() -> str:
    return MODE_SHORT_LABELS.get(
        effective_caption_mode(), MODE_SHORT_LABELS[MODE_NONE]
    )


def pick_caption() -> Optional[Dict[str, Any]]:
    """انتخاب یک ردیف کپشن طبق حالت فعلی (بدون رندر) یا None.

    None یعنی «کپشن سفارشی فعال نیست» (حالت none/channel یا نبودِ متن).
    """
    mode = effective_caption_mode()
    if mode in (MODE_NONE, MODE_CHANNEL):
        return None

    try:
        captions = db.get_file_captions()
    except Exception:  # noqa: BLE001 — سیاست کپشن هرگز ارسال را نشکند
        logger.warning("خواندن متن‌های کپشن ناموفق بود", exc_info=True)
        return None
    if not captions:
        return None

    if mode == MODE_FIXED:
        fixed_id = int(getattr(config, "CAPTION_FIXED_ID", 0) or 0)
        for cap in captions:
            if cap["id"] == fixed_id:
                return cap
        # متن ثابت حذف/عوض شده ⇒ اولین متن (سکوت نکند)
        return captions[0]

    if mode == MODE_RANDOM_SELECTED:
        selected_ids = [
            int(item)
            for item in (getattr(config, "CAPTION_SELECTED_IDS", None) or [])
        ]
        chosen = [cap for cap in captions if cap["id"] in selected_ids]
        if not chosen:
            # انتخابی خالی ⇒ مثل «رندوم بین همه» رفتار کن (سکوت نکند)
            chosen = captions
        return random.choice(chosen)

    # MODE_RANDOM_ALL
    return random.choice(captions)


def render_caption_text(
    text: str,
    upload_data: Optional[Dict[str, Any]] = None,
) -> str:
    """جایگذاری متغیرها در متن کپشن — خروجی حداکثر ۱۰۲۴ نویسه."""
    data = upload_data or {}
    mapping = {
        "name": str(data.get("anime_name") or ""),
        "season": str(data.get("season_num") or ""),
        "part": str(data.get("part_num") or ""),
        "quality": str(data.get("quality") or ""),
        "episode": str(data.get("episode_range") or ""),
    }
    rendered = str(text or "")
    for key, value in mapping.items():
        rendered = rendered.replace("{" + key + "}", value)
    return rendered.strip()[:1024]


# نشانهٔ «انتخاب بچ داده نشده» — با None (بچ بدون کپشن سفارشی) فرق دارد.
CAPTION_PICK_UNSET = object()


def pick_caption_for_batch() -> Optional[Dict[str, Any]]:
    """۲.۰.۳: یک ردیف کپشن برای کلِ یک بچِ ارسال (درخواست مالک).

    در حالت‌های رندوم، یک‌بار برای همهٔ فایل‌های بچ انتخاب می‌شود تا
    کپشن وسط یک ارسال عوض نشود؛ بچ بعدی انتخاب تازه‌ای می‌گیرد.
    شمارندهٔ استفاده هم یک‌بار (برای کل بچ) زیاد می‌شود.
    None یعنی این بچ کپشن سفارشی ندارد (حالت none/channel یا نبود متن).
    """
    mode = effective_caption_mode()
    if mode in (MODE_NONE, MODE_CHANNEL):
        return None
    picked = pick_caption()
    if picked:
        try:
            db.bump_file_caption_use(picked["id"])
        except Exception:  # noqa: BLE001 — شمارنده هرگز ارسال را نشکند
            logger.debug("شمارندهٔ کپشن به‌روز نشد", exc_info=True)
    return picked


def caption_kwargs_for(
    upload_data: Optional[Dict[str, Any]] = None,
    picked: Any = CAPTION_PICK_UNSET,
) -> Dict[str, Any]:
    """kwargs آماده برای `bot.copy_message` — دیکشنری خالی یعنی کپیِ معمولی.

    * حالت channel ⇒ {} (کپشن کانال دست‌نخورده کپی می‌شود)
    * حالت none ⇒ {"caption": ""} (حذف کپشن کانال — رفتار R46)
    * حالت‌های سفارشی ⇒ {"caption": <متنِ رندرشده>}. اگر متنی ذخیره
      نشده باشد ⇒ مثل none.

    `picked` (۲.۰.۳): اگر از `pick_caption_for_batch` آمده باشد همان
    ردیف برای همهٔ فایل‌های بچ استفاده می‌شود (بدون انتخاب رندوم تازه
    و بدون شمارندهٔ تکراری). اگر داده نشود، رفتار قدیمی (انتخاب به‌ازای
    هر فایل) حفظ می‌شود.
    """
    mode = effective_caption_mode()
    if mode == MODE_CHANNEL:
        return {}
    if mode == MODE_NONE:
        return {"caption": ""}

    if picked is CAPTION_PICK_UNSET:
        picked = pick_caption()
        if picked:
            try:
                db.bump_file_caption_use(picked["id"])
            except Exception:  # noqa: BLE001 — شمارنده هرگز ارسال را نشکند
                logger.debug("شمارندهٔ کپشن به‌روز نشد", exc_info=True)
    if not picked:
        return {"caption": ""}

    return {"caption": render_caption_text(picked["text"], upload_data)}
