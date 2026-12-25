"""انیمه‌های درحال پخش."""

import json
import logging
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

from ..config import config
from ..constants import (
    ALLOWED_ONGOING_UPDATE_FIELDS,
    ALLOWED_UPLOAD_UPDATE_FIELDS,
)

logger = logging.getLogger(__name__)

class OngoingMixin:

    def set_ongoing_airing(
        self,
        ongoing_id: int,
        active: bool,
    ) -> bool:
        """انیمه درحال پخش را فعال/غیرفعال می‌کند (اتمام پخش / بازگشت)."""
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE ongoing_animes
                SET
                    status = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                ("active" if active else "inactive", ongoing_id),
            )

            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Ongoing anime
    # ------------------------------------------------------------------
    def save_ongoing_anime(
        self,
        data: Dict[str, Any],
        admin_id: int,
    ) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO ongoing_animes (
                    anime_name,
                    season_num,
                    part_num,
                    admin_id
                )
                VALUES (?, ?, ?, ?)
                """,
                (
                    data["anime_name"],
                    data.get("season_num"),
                    data.get("part_num"),
                    admin_id,
                ),
            )

            return cursor.lastrowid

    def get_ongoing_anime(
        self,
        anime_id: int,
    ) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    id,
                    anime_name,
                    season_num,
                    part_num,
                    airing_day,
                    COALESCE(status, 'active') AS status,
                    admin_id,
                    created_at,
                    updated_at
                FROM ongoing_animes
                WHERE id = ?
                """,
                (anime_id,),
            ).fetchone()

        return dict(row) if row else None

    def get_ongoing_animes(
        self,
        page: int = 0,
        active_only: bool = False,
        term: Optional[str] = None,
        sort: str = "updated",
        status_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """فاز ۱: جست‌وجو/مرتب‌سازی/فیلتر وضعیت مثل لیست مدیریت فایل‌ها.
        sort: «updated» (آخرین فعالیت — پیش‌فرض قدیمی) | «new» | «old» | «alpha».
        status_filter («active»/«inactive») بر active_only مقدم است."""
        order = {
            "updated": "updated_at DESC, created_at DESC",
            "new": "created_at DESC",
            "old": "created_at ASC",
            "alpha": "anime_name COLLATE NOCASE ASC",
        }.get(sort, "updated_at DESC, created_at DESC")
        conditions = []
        params: List[Any] = []
        effective_status = (
            status_filter
            if status_filter in ("active", "inactive")
            else ("active" if active_only else None)
        )
        if effective_status:
            conditions.append("COALESCE(status, 'active') = ?")
            params.append(effective_status)
        if term:
            conditions.append("anime_name LIKE ?")
            params.append(f"%{term}%")
        where_clause = (
            f"WHERE {' AND '.join(conditions)}" if conditions else ""
        )
        params.extend([config.PAGE_SIZE, page * config.PAGE_SIZE])

        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT
                    id,
                    anime_name,
                    season_num,
                    part_num,
                    airing_day,
                    COALESCE(status, 'active') AS status,
                    admin_id,
                    created_at,
                    updated_at
                FROM ongoing_animes
                {where_clause}
                ORDER BY {order}
                LIMIT ? OFFSET ?
                """,
                tuple(params),
            ).fetchall()

        return [dict(row) for row in rows]

    def count_ongoing_animes(
        self,
        active_only: bool = False,
        term: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> int:
        conditions = []
        params: List[Any] = []
        effective_status = (
            status_filter
            if status_filter in ("active", "inactive")
            else ("active" if active_only else None)
        )
        if effective_status:
            conditions.append("COALESCE(status, 'active') = ?")
            params.append(effective_status)
        if term:
            conditions.append("anime_name LIKE ?")
            params.append(f"%{term}%")
        where_clause = (
            f"WHERE {' AND '.join(conditions)}" if conditions else ""
        )

        with self.connect() as connection:
            return connection.execute(
                f"""
                SELECT COUNT(*)
                FROM ongoing_animes
                {where_clause}
                """,
                tuple(params),
            ).fetchone()[0]

    def update_ongoing_anime(
        self,
        anime_id: int,
        field: str,
        value: Any,
    ) -> bool:
        if field not in ALLOWED_ONGOING_UPDATE_FIELDS:
            logger.error(
                "ستون غیرمجاز برای ongoing_animes: %s",
                field,
            )
            return False

        with self.connect() as connection:
            cursor = connection.execute(
                f"""
                UPDATE ongoing_animes
                SET
                    {field} = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    value,
                    anime_id,
                ),
            )

            return cursor.rowcount > 0

    def toggle_ongoing_status(
        self,
        anime_id: int,
    ) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT status
                FROM ongoing_animes
                WHERE id = ?
                """,
                (anime_id,),
            ).fetchone()

            if not row:
                return False

            new_status = (
                "inactive"
                if row["status"] == "active"
                else "active"
            )

            connection.execute(
                """
                UPDATE ongoing_animes
                SET
                    status = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (
                    new_status,
                    anime_id,
                ),
            )

            return True

    def delete_ongoing_anime(
        self,
        anime_id: int,
    ) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                DELETE FROM ongoing_animes
                WHERE id = ?
                """,
                (anime_id,),
            )

            return cursor.rowcount > 0

    def get_ongoing_by_status(
        self,
        status: str,
    ) -> List[Dict[str, Any]]:
        """R13: لیست کامل انیمه‌ها با وضعیت مشخص (active/inactive)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    id,
                    anime_name,
                    season_num,
                    part_num,
                    airing_day,
                    COALESCE(status, 'active') AS status
                FROM ongoing_animes
                WHERE COALESCE(status, 'active') = ?
                ORDER BY anime_name, season_num, part_num
                """,
                (status,),
            ).fetchall()

        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # فاز ۳: روز پخش هفتگی («📺 انیمه‌های این فصل» در پنل یونا)
    # ------------------------------------------------------------------
    def set_ongoing_airing_day(
        self,
        anime_id: int,
        airing_day: Optional[str],
    ) -> bool:
        """تنظیم روز پخش (شنبه…جمعه)؛ رشته خالی/None یعنی نامشخص."""
        day = str(airing_day or "").strip() or None
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE ongoing_animes
                SET airing_day = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (day, int(anime_id)),
            )
            return cursor.rowcount > 0

    def get_ongoing_by_airing_day(
        self,
        airing_day: str = "",
    ) -> List[Dict[str, Any]]:
        """عنوان‌های فعالِ یک روز پخش (خالی = روز نامشخص)."""
        day = str(airing_day or "").strip()
        with self.connect() as connection:
            if day:
                rows = connection.execute(
                    """
                    SELECT
                        id,
                        anime_name,
                        season_num,
                        part_num,
                        airing_day,
                        COALESCE(status, 'active') AS status
                    FROM ongoing_animes
                    WHERE COALESCE(status, 'active') = 'active'
                      AND airing_day = ?
                    ORDER BY anime_name COLLATE NOCASE ASC,
                             season_num ASC, part_num ASC
                    """,
                    (day,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT
                        id,
                        anime_name,
                        season_num,
                        part_num,
                        airing_day,
                        COALESCE(status, 'active') AS status
                    FROM ongoing_animes
                    WHERE COALESCE(status, 'active') = 'active'
                      AND (airing_day IS NULL OR airing_day = '')
                    ORDER BY anime_name COLLATE NOCASE ASC,
                             season_num ASC, part_num ASC
                    """,
                ).fetchall()

        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # فاز ۳ اصلاحیه: متن دستی ادمین برای هر روز پخش
    # ------------------------------------------------------------------
    def get_season_day_note(self, airing_day: str = "") -> str:
        """متن دستی یک روز ('' = زمان پخش مشخص نیست)؛ نبودنش '' است."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT note_text FROM season_day_notes WHERE day = ?",
                (str(airing_day or ""),),
            ).fetchone()
        return str(row["note_text"] or "") if row else ""

    def set_season_day_note(self, airing_day: str, note_text: str) -> bool:
        """ثبت/به‌روزرسانی متن روز؛ متن خالی ردیف را حذف می‌کند."""
        day = str(airing_day or "")
        text = str(note_text or "").strip()
        with self.connect() as connection:
            if not text:
                cursor = connection.execute(
                    "DELETE FROM season_day_notes WHERE day = ?", (day,)
                )
                return cursor.rowcount > 0
            connection.execute(
                """
                INSERT INTO season_day_notes (day, note_text, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(day) DO UPDATE SET
                    note_text = excluded.note_text,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (day, text),
            )
            return True

    def count_season_day_notes(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM season_day_notes "
                "WHERE COALESCE(note_text, '') != ''"
            ).fetchone()[0]

    # ------------------------------------------------------------------
    # فاز ۴: اشتراک اعلان قسمت جدید («🔔 خبرم کن»)
    # ------------------------------------------------------------------
    def subscribe_ongoing(self, user_id: int, ongoing_id: int) -> bool:
        """اشتراک کاربر به اعلان قسمت جدید؛ True یعنی تازه ثبت شد."""
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT OR IGNORE INTO ongoing_subscriptions "
                "(user_id, ongoing_id) VALUES (?, ?)",
                (int(user_id), int(ongoing_id)),
            )
            return cursor.rowcount > 0

    def unsubscribe_ongoing(self, user_id: int, ongoing_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM ongoing_subscriptions "
                "WHERE user_id = ? AND ongoing_id = ?",
                (int(user_id), int(ongoing_id)),
            )
            return cursor.rowcount > 0

    def is_subscribed_ongoing(self, user_id: int, ongoing_id: int) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT 1 FROM ongoing_subscriptions "
                "WHERE user_id = ? AND ongoing_id = ?",
                (int(user_id), int(ongoing_id)),
            ).fetchone()
        return row is not None

    def get_user_subscriptions(self, user_id: int) -> List[Dict[str, Any]]:
        """عنوان‌های دنبال‌شدهٔ کاربر (با اطلاعات عنوان درحال پخش)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    o.id,
                    o.anime_name,
                    o.season_num,
                    o.part_num,
                    o.airing_day,
                    COALESCE(o.status, 'active') AS status,
                    s.created_at AS subscribed_at
                FROM ongoing_subscriptions s
                JOIN ongoing_animes o ON o.id = s.ongoing_id
                WHERE s.user_id = ?
                ORDER BY o.anime_name COLLATE NOCASE ASC,
                         o.season_num ASC, o.part_num ASC
                """,
                (int(user_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_ongoing_subscribers(self, ongoing_id: int) -> List[int]:
        """شناسهٔ دنبال‌کننده‌هایی که اعلانشان روشن است (کلید کلی)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT s.user_id
                FROM ongoing_subscriptions s
                LEFT JOIN users u ON u.user_id = s.user_id
                WHERE s.ongoing_id = ?
                  AND COALESCE(u.ongoing_notifications, 1) = 1
                ORDER BY s.created_at ASC, s.user_id ASC
                """,
                (int(ongoing_id),),
            ).fetchall()
        return [int(row[0]) for row in rows]
