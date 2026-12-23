# -*- coding: utf-8 -*-
"""R55 — متن‌های کپشن سفارشی فایل‌ها (پنل «🧾 کپشن فایل‌ها»).

هر متن یک ردیف `file_captions` است؛ حالت ارسال (بدون کپشن / کپشن کانال /
ثابت / رندوم انتخابی / رندوم همه) در settings و config نگه داشته می‌شود.
ستون `uses` شمارندهٔ استفادهٔ هر متن است (پیشنهاد R55).
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)


class CaptionsMixin:
    MAX_FILE_CAPTIONS = 30

    def add_file_caption(self, text: str) -> Optional[int]:
        """افزودن متن کپشن تازه — خروجی: شناسهٔ ردیف جدید (یا None)."""
        clean = (text or "").strip()
        if not clean:
            return None
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT INTO file_captions (text) VALUES (?)",
                (clean,),
            )
            return cursor.lastrowid

    def get_file_captions(self) -> List[Dict[str, Any]]:
        """همهٔ متن‌ها به ترتیب ثبت (قدیمی اول)."""
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM file_captions ORDER BY id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_file_caption(self, caption_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM file_captions WHERE id = ?",
                (int(caption_id),),
            ).fetchone()
        return dict(row) if row else None

    def delete_file_caption(self, caption_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM file_captions WHERE id = ?",
                (int(caption_id),),
            )
            return cursor.rowcount > 0

    def bump_file_caption_use(self, caption_id: int) -> None:
        """شمارندهٔ استفاده — هرگز ارسال فایل را نمی‌شکند."""
        try:
            with self.connect() as connection:
                connection.execute(
                    "UPDATE file_captions SET uses = uses + 1 WHERE id = ?",
                    (int(caption_id),),
                )
        except Exception:  # noqa: BLE001
            logger.debug("به‌روزرسانی شمارندهٔ کپشن ناموفق بود", exc_info=True)

    def count_file_captions(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM file_captions"
            ).fetchone()[0]
