"""خلاصه داستان فصل/پارت (R10+B14) — یک خلاصه برای هر (نام، فصل، پارت).

ردیف‌های قدیمی (پیش از B14) با part_num='' ذخیره شده‌اند و به‌عنوان
«خلاصهٔ اشتراکی کل فصل» عمل می‌کنند: اگر برای (نام، فصل، پارت) خلاصهٔ
مستقیمی ثبت نشده باشد، همان ردیف اشتراکی برگردانده می‌شود (fallback).
"""

import logging
import random
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_SELECT_COLS = """
    id, anime_name, season_num, part_num, summary_text,
    photo_file_id, photo_chat_id, photo_msg_id,
    created_by, created_at, updated_at
"""


class SummariesMixin:
    def get_season_summary(
        self,
        anime_name: str,
        season_num: str,
        part_num: str = "",
    ) -> Optional[Dict[str, Any]]:
        """خلاصهٔ (نام، فصل، پارت)؛ fallback به ردیف اشتراکی part=''.

        اگر هیچ‌کدام ثبت نشده باشد None.
        """
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT {_SELECT_COLS} FROM season_summaries "
                "WHERE anime_name = ? AND season_num = ? AND part_num = ?",
                (anime_name, season_num or "", part_num or ""),
            ).fetchone()
            if row is None and (part_num or "") != "":
                # B14: خلاصهٔ اشتراکی قدیمیِ کل فصل
                row = connection.execute(
                    f"SELECT {_SELECT_COLS} FROM season_summaries "
                    "WHERE anime_name = ? AND season_num = ? "
                    "AND part_num = ''",
                    (anime_name, season_num or ""),
                ).fetchone()
            return dict(row) if row else None

    def get_game_round(self) -> Optional[Dict[str, Any]]:
        """فاز ۵: یک دور بازی حدس انیمه از روی خلاصه‌های ثبت‌شده.

        خروجی: {"summary": ردیف خلاصه، "options": ۴ اسم به‌هم‌ریخته،
        "answer": اسم درست} — اگر داده کافی نباشد (کمتر از ۴ عنوان
        یکتا یا خلاصهٔ خالی) None."""
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT {_SELECT_COLS} FROM season_summaries "
                "WHERE COALESCE(summary_text, '') != '' "
                "ORDER BY RANDOM() LIMIT 1"
            ).fetchone()
            if not row:
                return None
            others = connection.execute(
                "SELECT DISTINCT anime_name FROM season_summaries "
                "WHERE anime_name != ? "
                "ORDER BY RANDOM() LIMIT 3",
                (row["anime_name"],),
            ).fetchall()
        if len(others) < 3:
            return None
        options: List[str] = [row["anime_name"]] + [
            r["anime_name"] for r in others
        ]
        random.shuffle(options)
        return {
            "summary": dict(row),
            "options": options,
            "answer": row["anime_name"],
        }

    def count_season_summaries(self) -> int:
        """شمار کل رکوردهای خلاصهٔ داستان (R15: کارت آمار دیتابیس)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) FROM season_summaries"
            ).fetchone()
            return int(row[0]) if row else 0

    def get_season_summary_by_id(
        self,
        summary_id: int,
    ) -> Optional[Dict[str, Any]]:
        """خلاصه با شماره رکورد — برای لینک اشتراک‌گذاری sm<id>."""
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT {_SELECT_COLS} FROM season_summaries WHERE id = ?",
                (summary_id,),
            ).fetchone()
            return dict(row) if row else None

    def set_season_summary(
        self,
        anime_name: str,
        season_num: str,
        summary_text: str,
        photo_file_id: Optional[str] = None,
        created_by: Optional[int] = None,
        part_num: str = "",
        photo_chat_id: Optional[Any] = None,
        photo_msg_id: Optional[int] = None,
    ) -> None:
        """ثبت/به‌روزرسانی خلاصه (upsert روی نام+فصل+پارت).

        در به‌روزرسانی، created_by رکورد اصلی حفظ می‌شود. ردیف
        اشتراکی قدیمی (part='') دست‌نخورده می‌ماند تا پارت‌های دیگر
        همچنان fallback داشته باشند.
        """
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO season_summaries (
                    anime_name, season_num, part_num, summary_text,
                    photo_file_id, photo_chat_id, photo_msg_id,
                    created_by, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(anime_name, season_num, part_num) DO UPDATE SET
                    summary_text = excluded.summary_text,
                    photo_file_id = excluded.photo_file_id,
                    photo_chat_id = excluded.photo_chat_id,
                    photo_msg_id = excluded.photo_msg_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    anime_name,
                    season_num or "",
                    part_num or "",
                    summary_text,
                    photo_file_id,
                    photo_chat_id,
                    photo_msg_id,
                    created_by,
                ),
            )

    def set_summary_photo(
        self,
        summary_id: int,
        photo_chat_id: Any = None,
        photo_msg_id: Optional[int] = None,
        photo_file_id: Optional[str] = None,
    ) -> None:
        """R33: جایگزینی/حذف عکس یک خلاصه بدون تغییر متن.

        عکسِ کانالی (chat_id + msg_id) اولویت دارد؛ اگر نبود، همان
        `photo_file_id` قدیمی ذخیره می‌شود (سازگاری).
        """
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE season_summaries SET
                    photo_chat_id = ?,
                    photo_msg_id = ?,
                    photo_file_id = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    photo_chat_id,
                    photo_msg_id,
                    photo_file_id,
                    int(summary_id),
                ),
            )

    def delete_season_summary(
        self,
        anime_name: str,
        season_num: str,
        part_num: str = "",
    ) -> bool:
        """حذف خلاصهٔ (نام، فصل، پارت)؛ اگر نبود، ردیف اشتراکی فصل.

        خروجی = آیا رکوردی حذف شد.
        """
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM season_summaries "
                "WHERE anime_name = ? AND season_num = ? AND part_num = ?",
                (anime_name, season_num or "", part_num or ""),
            )
            if cursor.rowcount == 0 and (part_num or "") != "":
                # آنچه کاربر دیده ردیف اشتراکی بوده ⇒ همان حذف می‌شود
                cursor = connection.execute(
                    "DELETE FROM season_summaries "
                    "WHERE anime_name = ? AND season_num = ? "
                    "AND part_num = ''",
                    (anime_name, season_num or ""),
                )
            return cursor.rowcount > 0
