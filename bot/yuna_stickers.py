"""استیکرهای موقعیت‌محور یونا — رجیستری دسته‌ها (فاز ب۵، توسعه‌یافته).

ربات خودش از روی فایل استیکر نمی‌فهمد برای چه موقعیتی است؛ مالک هر
استیکر را زیر یک «دسته» ثبت می‌کند و کدِ هر جای پیام‌رسانی، هنگام ارسال
نام دسته را صدا می‌زند (مثلاً خوشامد ← hello، غافلگیری ← surprised).

ذخیره‌سازی در جدول settings با کلید `yuna_stickers` (JSON):
    {key: {"label": str, "custom": bool, "file_ids": [str, ...]}, ...}

- دسته‌های پیش‌فرض کد (PREDEFINED_CATEGORIES) همیشه در فهرست‌اند و
  حذف نمی‌شوند؛ فقط استیکرهایشان پاک می‌شود.
- مالک می‌تواند از تنظیمات «دسته‌ی تازه» بسازد (custom) تا برای
  موقعیت‌های آینده هم دسته داشته باشد و بعداً حذفش کند.
- سازگاری با گذشته: کلید قدیمی تک‌مقدار `yuna_sticker_file_id` اگر
  باشد و دسته‌ی hello خالی باشد، به‌عنوان اولین استیکر hello خوانده
  می‌شود؛ ثبتِ استیکر در hello همچنین همان کلید قدیمی را به آخرین
  استیکر hello به‌روز نگه می‌دارد (تا کدهای قدیمی هم کار کنند).
"""

import logging
import random
import uuid
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# کلید تنظیمات رجیستری دسته‌های استیکر در جدول settings
SETTINGS_KEY = "yuna_stickers"
# کلید تک‌استیکر قدیمی (ب۵ اولیه) — برای سازگاری عقب‌رو نگه داشته می‌شود
LEGACY_KEY = "yuna_sticker_file_id"

# دسته‌ی پیش‌فرض و ریشه‌ی زنجیره‌ی جایگزین (fallback)
DEFAULT_CATEGORY = "hello"

# دسته‌های پیش‌فرض کد: (کلید، برچسب) — ترتیب نمایش در تنظیمات
PREDEFINED_CATEGORIES: List[Tuple[str, str]] = [
    ("hello", "👋 سلام/خوشامد"),
    ("happy", "🎉 خوشحالی"),
    ("sleepy", "😴 خواب‌آلود"),
    ("surprised", "😲 تعجب"),
    ("thinking", "🤔 فکر/نکته"),
    ("favorite", "⭐ علاقه‌مندی"),
    ("bye", "🌙 خداحافظی/شب‌بخیر"),
]

_MAX_PER_CATEGORY = 50
_MAX_LABEL_LEN = 40


# ---------------------------------------------------------------------------
# بارگذاری / ذخیره
# ---------------------------------------------------------------------------
def _load_registry() -> Dict[str, Dict]:
    """رجیستری کامل (دسته‌های پیش‌فرض + سفارشی)؛ خطای DB یعنی خالی."""
    try:
        from .database import db

        raw = db.get_setting(SETTINGS_KEY)
    except Exception:  # noqa: BLE001 — استیکر نباید به‌خاطر DB بشکند
        logger.debug("خواندن استیکرهای یونا از settings ناموفق بود", exc_info=True)
        raw = None
    registry: Dict[str, Dict] = {}
    if isinstance(raw, dict):
        for key, entry in raw.items():
            if not isinstance(key, str) or not isinstance(entry, dict):
                continue
            file_ids: List[str] = []
            for fid in entry.get("file_ids") or []:
                fid = str(fid or "").strip()
                if fid and fid not in file_ids:
                    file_ids.append(fid)
            registry[key] = {
                "label": str(entry.get("label") or key)[:_MAX_LABEL_LEN],
                "custom": bool(entry.get("custom")),
                "file_ids": file_ids,
            }
    # دسته‌های پیش‌فرض همیشه حاضرند (حتی بدون هیچ استیکری)
    for key, label in PREDEFINED_CATEGORIES:
        entry = registry.setdefault(
            key, {"label": label, "custom": False, "file_ids": []}
        )
        entry["label"] = label
        entry["custom"] = False
    # سازگاری با گذشته: تک‌استیکر قدیمی ⇒ اولین استیکر hello
    if not registry[DEFAULT_CATEGORY]["file_ids"]:
        try:
            from .database import db

            legacy = str(db.get_setting(LEGACY_KEY, "") or "").strip()
        except Exception:  # noqa: BLE001
            legacy = ""
        if legacy:
            registry[DEFAULT_CATEGORY]["file_ids"] = [legacy]
    return registry


def _save_registry(registry: Dict[str, Dict]) -> bool:
    try:
        from .database import db

        db.set_setting(SETTINGS_KEY, registry)
        return True
    except Exception:  # noqa: BLE001
        logger.warning("ذخیره‌ی استیکرهای یونا در settings ناموفق بود", exc_info=True)
        return False


def _sync_legacy(registry: Dict[str, Dict], preferred: str = "") -> None:
    """کلید قدیمی را با hello هماهنگ نگه دار (آخرین ثبت‌شده یا اولینِ باقی‌مانده)."""
    try:
        from .database import db

        hello_ids = (registry.get(DEFAULT_CATEGORY) or {}).get("file_ids") or []
        current = str(db.get_setting(LEGACY_KEY, "") or "").strip()
        if preferred and preferred in hello_ids:
            target = preferred
        elif current in hello_ids:
            target = current
        elif hello_ids:
            target = hello_ids[0]
        else:
            target = ""
        if target != current:
            db.set_setting(LEGACY_KEY, target)
    except Exception:  # noqa: BLE001 — سازگاری عقب‌رو نباید اصل کار را بشکند
        logger.debug("هماهنگ‌سازی استیکر قدیمی یونا ناموفق بود", exc_info=True)


# ---------------------------------------------------------------------------
# خواندن (برای پنل تنظیمات و ارسال)
# ---------------------------------------------------------------------------
def list_categories() -> List[Dict]:
    """فهرست دسته‌ها به ترتیب نمایش: پیش‌فرض‌ها، بعد سفارشی‌ها (به ترتیب ساخت).

    هر عنصر: {"key", "label", "custom", "file_ids"}.
    """
    registry = _load_registry()
    ordered: List[Dict] = []
    seen = set()
    for key, _label in PREDEFINED_CATEGORIES:
        entry = registry[key]
        ordered.append({"key": key, **entry})
        seen.add(key)
    for key, entry in registry.items():
        if key not in seen:
            ordered.append({"key": key, **entry})
    return ordered


def category_label(key: str) -> str:
    for cat in list_categories():
        if cat["key"] == key:
            return str(cat["label"])
    return str(key or "")


def is_known_category(key: str) -> bool:
    return any(cat["key"] == key for cat in list_categories())


def is_custom_category(key: str) -> bool:
    return any(
        cat["key"] == key and cat["custom"] for cat in list_categories()
    )


def get_file_ids(key: str) -> List[str]:
    for cat in list_categories():
        if cat["key"] == key:
            return list(cat["file_ids"])
    return []


def total_stickers() -> int:
    return sum(len(cat["file_ids"]) for cat in list_categories())


def registered_categories() -> int:
    return sum(1 for cat in list_categories() if cat["file_ids"])


def legacy_sticker_id() -> str:
    """استیکر تک‌مقدار قدیمی (برای `proactive_settings` و سازگاری)."""
    try:
        from .database import db

        legacy = str(db.get_setting(LEGACY_KEY, "") or "").strip()
    except Exception:  # noqa: BLE001
        legacy = ""
    if legacy:
        return legacy
    hello_ids = get_file_ids(DEFAULT_CATEGORY)
    return hello_ids[0] if hello_ids else ""


def pick_sticker_id(category: Optional[str] = None) -> str:
    """انتخاب استیکر برای یک موقعیت.

    زنجیره: دسته‌ی خواسته‌شده ← hello ← هر استیکری که ثبت شده.
    اگر category ندهیم، از بین همه‌ی استیکرهای ثبت‌شده تصادفی انتخاب می‌شود.
    هیچ استیکری ثبت نشده باشد، رشته‌ی خالی برمی‌گردد.
    """
    categories = list_categories()
    if category:
        for cat in categories:
            if cat["key"] == category and cat["file_ids"]:
                return random.choice(cat["file_ids"])
        for cat in categories:
            if cat["key"] == DEFAULT_CATEGORY and cat["file_ids"]:
                return random.choice(cat["file_ids"])
    all_ids = [fid for cat in categories for fid in cat["file_ids"]]
    if not all_ids:
        return ""
    return random.choice(all_ids)


# ---------------------------------------------------------------------------
# نوشتن (پنل تنظیمات مالک)
# ---------------------------------------------------------------------------
def register_sticker(key: str, file_id: str) -> bool:
    """افزودن یک استیکر به دسته. False یعنی دسته ناشناخته/تکراری/حجم پر/خطای DB.

    ثبت در دسته‌ی hello همچنین کلید قدیمی `yuna_sticker_file_id` را به
    همین استیکر به‌روز می‌کند (رفتار قبلی ربات حفظ می‌شود).
    """
    fid = str(file_id or "").strip()
    if not fid or any(ch.isspace() for ch in fid):
        return False
    registry = _load_registry()
    entry = registry.get(key)
    if entry is None:
        return False
    if fid in entry["file_ids"] or len(entry["file_ids"]) >= _MAX_PER_CATEGORY:
        return False
    entry["file_ids"].append(fid)
    if not _save_registry(registry):
        return False
    _sync_legacy(registry, preferred=fid if key == DEFAULT_CATEGORY else "")
    return True


def remove_sticker(key: str, index: int) -> bool:
    """حذف استیکرِ شماره‌ی index از یک دسته."""
    registry = _load_registry()
    entry = registry.get(key)
    if entry is None or not (0 <= index < len(entry["file_ids"])):
        return False
    entry["file_ids"].pop(index)
    if not _save_registry(registry):
        return False
    _sync_legacy(registry)
    return True


def clear_category(key: str) -> bool:
    """پاک‌کردن همه‌ی استیکرهای یک دسته (خود دسته می‌ماند)."""
    registry = _load_registry()
    entry = registry.get(key)
    if entry is None:
        return False
    entry["file_ids"] = []
    if not _save_registry(registry):
        return False
    _sync_legacy(registry)
    return True


def add_custom_category(label: str) -> str:
    """ساخت دسته‌ی سفارشی تازه با برچسب مالک؛ کلید ساخته‌شده یا "" در خطا."""
    text = str(label or "").strip()[:_MAX_LABEL_LEN]
    if not text:
        return ""
    registry = _load_registry()
    if any(cat["label"] == text for cat in registry.values()):
        return ""
    key = "custom_" + uuid.uuid4().hex[:6]
    while key in registry:
        key = "custom_" + uuid.uuid4().hex[:6]
    registry[key] = {"label": text, "custom": True, "file_ids": []}
    return key if _save_registry(registry) else ""


def delete_custom_category(key: str) -> bool:
    """حذف کامل یک دسته‌ی سفارشی (دسته‌های پیش‌فرض حذف نمی‌شوند)."""
    registry = _load_registry()
    entry = registry.get(key)
    if entry is None or not entry.get("custom"):
        return False
    del registry[key]
    if not _save_registry(registry):
        return False
    _sync_legacy(registry)
    return True
