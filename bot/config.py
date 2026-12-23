import logging
import os
from typing import Any, Dict, List, Optional, Union

from dotenv import load_dotenv


# ریشه پروژه (پوشه‌ای که main.py در آن است) — مستقل از CWD اجرا
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

load_dotenv(os.path.join(_PROJECT_ROOT, ".env"))

logger = logging.getLogger(__name__)


class Config:
    DB_PATH: str = os.path.join(_PROJECT_ROOT, "uploads.db")
    PAGE_SIZE: int = 5
    USERS_PAGE_SIZE: int = 10
    REPORTS_PAGE_SIZE: int = 5

    def __init__(self) -> None:
        self.BOT_TOKEN: str = os.getenv("BOT_TOKEN", "")

        self.OWNER_ID: Optional[int] = self._parse_optional_id(
            os.getenv("OWNER_ID")
        )

        raw_admins = os.getenv("ADMIN_IDS", "")
        self.ADMIN_IDS: List[int] = self._parse_admin_ids(raw_admins)
        # R24 (P12): توکن‌های نامعتبر env دور ریخته نمی‌شوند بی‌صدا —
        # در validate() هشدار داده می‌شوند.
        self.INVALID_ADMIN_IDS: List[str] = self._invalid_admin_tokens(
            raw_admins
        )

        self.DATABASES: List[Dict[str, Any]] = self._parse_databases(
            os.getenv("DATABASES", "")
        )

        # None ⇒ در db.init() از دیتابیس پر می‌شود؛ اگر هیچ‌جا نبود
        # main() خطای زیبا گزارش می‌کند (به‌جای traceback در import — P6)
        # R27: پایهٔ «فایل‌های آپلود»؛ پست و پنل از همین مقدار ارث می‌برند
        # تا رفتار قبلی دست‌نخورده بماند.
        self.DELETE_AFTER_SECONDS: Optional[int] = self._parse_optional_int(
            os.getenv("DELETE_AFTER_SECONDS")
        )

        # R27: سه زمان حذف مستقل (None = ارث‌بری از پایه/غیرفعال)
        self.DELETE_AFTER_SECONDS_POSTS: Optional[int] = (
            self._parse_optional_int(os.getenv("DELETE_AFTER_SECONDS_POSTS"))
        )
        self.DELETE_AFTER_SECONDS_PANEL: Optional[int] = (
            self._parse_optional_int(os.getenv("DELETE_AFTER_SECONDS_PANEL"))
        )
        # R28: خلاصه داستان زمان حذف مستقل خودش را دارد (جدا از پست‌ها)
        self.DELETE_AFTER_SECONDS_SUMMARY: Optional[int] = (
            self._parse_optional_int(os.getenv("DELETE_AFTER_SECONDS_SUMMARY"))
        )

        # R33/R34: کانال‌های نگهداری عکس خلاصه‌ها.
        # اولویت: لیست SUMMARY_PHOTO_CHATS، بعد تک‌مقدار قدیمی، بعد
        # کانال فایل‌ها (DATABASES[0]).
        self.SUMMARY_PHOTO_CHAT: Optional[int] = self._parse_optional_int(
            os.getenv("SUMMARY_PHOTO_CHAT")
        )
        raw_photo_chats = (os.getenv("SUMMARY_PHOTO_CHATS") or "").split(",")
        self.SUMMARY_PHOTO_CHATS: List[int] = [
            value
            for value in (
                self._parse_optional_int(part.strip())
                for part in raw_photo_chats
            )
            if value is not None
        ]

        self.REQUIRED_CHANNELS: List[Union[int, str]] = (
            self._parse_required_channels(
                os.getenv("REQUIRED_CHANNELS", "")
            )
        )

    @staticmethod
    def _invalid_admin_tokens(raw: str) -> List[str]:
        """R24: بخش‌های ADMIN_IDS که عدد نیستند (تایپو/فاصله/حرف)."""
        return [
            part.strip()
            for part in (raw or "").split(",")
            if part.strip() and not part.strip().isdigit()
        ]

    @staticmethod
    def _parse_admin_ids(raw: str) -> List[int]:
        return [
            int(part.strip())
            for part in raw.split(",")
            if part.strip().isdigit()
        ]

    @staticmethod
    def _parse_optional_id(raw: Optional[str]) -> Optional[int]:
        value = (raw or "").strip()

        if value.isdigit():
            return int(value)

        return None

    @staticmethod
    def _parse_optional_int(raw: Optional[str]) -> Optional[int]:
        if raw is None or not raw.strip():
            return None

        try:
            return int(raw.strip())
        except ValueError:
            return None

    @staticmethod
    def _parse_databases(raw: str) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []

        for part in (raw or "").split(","):
            part = part.strip()
            if not part:
                continue

            if ":" in part:
                name, chat_id = part.split(":", 1)
                name = name.strip()
                chat_id = chat_id.strip()
            else:
                name = "دیتابیس"
                chat_id = part.strip()

            if chat_id.lstrip("-").isdigit():
                result.append(
                    {
                        "name": name or "دیتابیس",
                        "chat_id": int(chat_id),
                    }
                )

        return result

    @staticmethod
    def _normalize_channel(
        raw: str,
    ) -> Optional[Union[int, str]]:
        value = (raw or "").strip()

        if not value:
            return None

        if value.lstrip("-").isdigit():
            return int(value)

        if value.endswith("@") and not value.startswith("@"):
            value = "@" + value[:-1].strip()

        if not value.startswith("@"):
            value = "@" + value

        return value if len(value) > 1 else None

    @classmethod
    def _parse_required_channels(
        cls,
        raw: str,
    ) -> List[Union[int, str]]:
        result: List[Union[int, str]] = []

        for part in (raw or "").split(","):
            channel = cls._normalize_channel(part)

            if channel is not None:
                result.append(channel)

        return result

    def delete_seconds(self, kind: str = "files") -> Optional[int]:
        """R27/R28: زمان حذف مؤثر برای «files»/«posts»/«summary»/«panel».

        اگر زمان اختصاصی تنظیم نشده باشد، از زمان فایل‌ها ارث می‌برد
        (سازگاری کامل با تنظیم قبلی)؛ صفر = حذف خودکار خاموش.
        """
        base = self.DELETE_AFTER_SECONDS
        if kind == "posts":
            value = self.DELETE_AFTER_SECONDS_POSTS
        elif kind == "panel":
            value = self.DELETE_AFTER_SECONDS_PANEL
        elif kind == "summary":
            value = self.DELETE_AFTER_SECONDS_SUMMARY
        else:
            value = base

        return base if value is None else value

    # ------------------------------------------------------------------
    # R46: ارسال فایل‌های آپلود بدون کپشن (پیش‌فرض روشن — درخواست کاربر)
    # ------------------------------------------------------------------
    SEND_WITHOUT_CAPTION: bool = True

    # ------------------------------------------------------------------
    # R55 — کپشن سفارشی فایل‌های ارسالی (پنل «🧾 کپشن فایل‌ها»)
    # حالت: '' (خودکار از SEND_WITHOUT_CAPTION) | none | channel |
    # fixed | random_selected | random_all — متن‌ها در جدول file_captions
    # ------------------------------------------------------------------
    CAPTION_MODE: str = ""
    CAPTION_FIXED_ID: int = 0
    CAPTION_SELECTED_IDS: list = []

    # ------------------------------------------------------------------
    # R45: آدرس عمومی API (در settings ذخیره می‌شود؛ مالک از پنل می‌گذارد)
    # ------------------------------------------------------------------
    API_PUBLIC_URL = ""

    @property
    def api_database_path(self) -> str:
        """مسیر دیتابیسی که سرور API می‌خواند (پیش‌فرض: همان uploads.db)."""
        return (os.getenv("PPMETA_API_DB") or "").strip() or self.DB_PATH

    @property
    def api_host(self) -> str:
        return (os.getenv("PPMETA_API_HOST") or "").strip() or "127.0.0.1"

    @property
    def api_port(self) -> int:
        raw = (os.getenv("PPMETA_API_PORT") or "").strip()
        try:
            return int(raw) if raw else 8099
        except ValueError:
            return 8099

    @property
    def api_local_url(self) -> str:
        return f"http://127.0.0.1:{self.api_port}"

    @staticmethod
    def _normalize_api_url(raw: Any) -> str:
        """R45: اعتبارسنجی سادهٔ آدرس API (فقط http/https، بدون فاصله)."""
        text = str(raw or "").strip().rstrip("/")
        if not text or any(ch.isspace() for ch in text):
            return ""
        if not text.startswith(("http://", "https://")):
            return ""
        if "://" not in text or len(text.split("://", 1)[1]) < 3:
            return ""
        return text

    def validate(self) -> None:
        # R24 (P12): آیدی‌های نامعتبر ADMIN_IDS بی‌صدا نادیده گرفته نشوند
        if self.INVALID_ADMIN_IDS:
            logger.warning(
                "⚠️ ADMIN_IDS شامل مقدار نامعتبر بود و این مقادیر حذف "
                "شدند: %s — فقط آیدی عددی تلگرام معتبر است (بقیهٔ آیدی‌ها "
                "سالم هستند).",
                ", ".join(self.INVALID_ADMIN_IDS),
            )

        if (
            not self.BOT_TOKEN
            or self.BOT_TOKEN == "YOUR_BOT_TOKEN_HERE"
        ):
            raise ValueError(
                "لطفاً BOT_TOKEN را در فایل .env تنظیم کنید."
            )

        if self.OWNER_ID is None:
            raise ValueError(
                "لطفاً OWNER_ID (آیدی عددی تلگرام مالک) را "
                "در فایل .env تنظیم کنید."
            )

        if not self.DATABASES:
            raise ValueError(
                "حداقل یک دیتابیس در متغیر DATABASES لازم است."
            )


config = Config()
