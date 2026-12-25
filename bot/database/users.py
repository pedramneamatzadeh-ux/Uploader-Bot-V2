"""کاربران، دانلودها و گزارش‌ها."""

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

class UsersMixin:

    # ------------------------------------------------------------------
    # Users
    # ------------------------------------------------------------------
    def save_or_update_user(
        self,
        user_id: int,
        username: Optional[str] = None,
        first_name: Optional[str] = None,
        last_name: Optional[str] = None,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO users (
                    user_id,
                    username,
                    first_name,
                    last_name
                )
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    username = excluded.username,
                    first_name = excluded.first_name,
                    last_name = excluded.last_name,
                    last_activity = CURRENT_TIMESTAMP
                """,
                (
                    user_id,
                    username,
                    first_name,
                    last_name,
                ),
            )

    def get_all_users(self) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM users
                ORDER BY last_activity DESC
                """
            ).fetchall()

        return [dict(row) for row in rows]

    def get_all_user_ids(self) -> List[int]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT user_id FROM users"
            ).fetchall()

        return [row[0] for row in rows]

    def count_users(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM users"
            ).fetchone()[0]

    # ------------------------------------------------------------------
    # Downloads
    # ------------------------------------------------------------------
    def record_download(
        self,
        session_id: str,
        user_id: int,
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO downloads (
                    session_id,
                    user_id
                )
                VALUES (?, ?)
                """,
                (session_id, user_id),
            )

    def get_top_anime_grouped(
        self,
        limit: int = 10,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """R8b: پرطرفدارها گروه‌بندی‌شده بر (نام، نوع، فصل، پارت).

        همه کیفیت‌ها با هم شمارش می‌شوند:
        - users_count = کاربران یکتا (هر کاربر برای هر فصل/پارت یک‌بار،
          حتی اگر چند کیفیت یا چندبار دانلود کرده باشد)
        - total_count = کل واقعی دانلودها
        """
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    uploads.anime_name,
                    COALESCE(uploads.anime_type, '') AS anime_type,
                    COALESCE(uploads.season_num, '') AS season_num,
                    COALESCE(uploads.part_num, '') AS part_num,
                    COUNT(DISTINCT downloads.user_id) AS users_count,
                    COUNT(downloads.id) AS total_count
                FROM downloads
                JOIN uploads
                    ON downloads.session_id = uploads.session_id
                GROUP BY
                    uploads.anime_name,
                    anime_type,
                    season_num,
                    part_num
                ORDER BY users_count DESC, total_count DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()

        return [dict(row) for row in rows]

    def count_top_anime_groups(self) -> int:
        """R8b: تعداد کل گروه‌های (نام، نوع، فصل، پارت) دارای دانلود."""
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT 1
                    FROM downloads
                    JOIN uploads
                        ON downloads.session_id = uploads.session_id
                    GROUP BY
                        uploads.anime_name,
                        COALESCE(uploads.anime_type, ''),
                        COALESCE(uploads.season_num, ''),
                        COALESCE(uploads.part_num, '')
                )
                """
            ).fetchone()[0]

    def get_user_download_info(self) -> Dict[int, Dict[str, Any]]:
        """R8a: برای هر کاربر — آخرین دانلود + شمار یکتای فصل/پارت.

        خروجی: {user_id: {"last": {...} یا None, "uniq": int}}
        """
        with self.connect() as connection:
            last_rows = connection.execute(
                """
                SELECT
                    downloads.user_id,
                    downloads.session_id,
                    uploads.anime_name,
                    COALESCE(uploads.anime_type, '') AS anime_type,
                    COALESCE(uploads.season_num, '') AS season_num,
                    COALESCE(uploads.part_num, '') AS part_num,
                    uploads.quality,
                    downloads.downloaded_at
                FROM downloads
                JOIN uploads
                    ON downloads.session_id = uploads.session_id
                WHERE downloads.id IN (
                    SELECT MAX(id) FROM downloads GROUP BY user_id
                )
                """
            ).fetchall()
            uniq_rows = connection.execute(
                """
                SELECT
                    downloads.user_id,
                    COUNT(DISTINCT
                        uploads.anime_name || '|' ||
                        COALESCE(uploads.anime_type, '') || '|' ||
                        COALESCE(uploads.season_num, '') || '|' ||
                        COALESCE(uploads.part_num, '')
                    ) AS uniq_count
                FROM downloads
                JOIN uploads
                    ON downloads.session_id = uploads.session_id
                GROUP BY downloads.user_id
                """
            ).fetchall()

        info: Dict[int, Dict[str, Any]] = {}
        for row in uniq_rows:
            info[row["user_id"]] = {"last": None, "uniq": row["uniq_count"]}
        for row in last_rows:
            entry = info.setdefault(
                row["user_id"], {"last": None, "uniq": 0}
            )
            entry["last"] = dict(row)
        return info

    def count_total_downloads(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM downloads"
            ).fetchone()[0]

    def get_period_stats(
        self,
        start: str,
        end: Optional[str] = None,
        limit: int = 10,
    ) -> Dict[str, Any]:
        """R8d — آمار دانلودها در بازهٔ [start, end) (رشته‌های UTC).

        ``end=None`` ⇒ تا همین لحظه. خروجی:
        - total: کل دانلودها (بدون JOIN ⇒ دانلودهای لینک حذف‌شده هم شمرده می‌شوند)
        - users: کاربران یکتا
        - groups: فصل/پارت یکتا (نام، نوع، فصل، پارت) — با JOIN روی uploads
        - top: لیست پرطرفدارها (گروه‌بندی مثل R8b، مرتب 👥 سپس 📥)
        """
        where_plain = "downloaded_at >= ?"
        where_join = "downloads.downloaded_at >= ?"
        params: List[Any] = [start]
        if end is not None:
            where_plain += " AND downloaded_at < ?"
            where_join += " AND downloads.downloaded_at < ?"
            params.append(end)

        with self.connect() as connection:
            summary = connection.execute(
                f"""
                SELECT
                    COUNT(*) AS total,
                    COUNT(DISTINCT user_id) AS users
                FROM downloads
                WHERE {where_plain}
                """,
                params,
            ).fetchone()

            groups_row = connection.execute(
                f"""
                SELECT COUNT(*) FROM (
                    SELECT 1
                    FROM downloads
                    JOIN uploads
                        ON downloads.session_id = uploads.session_id
                    WHERE {where_join}
                    GROUP BY
                        uploads.anime_name,
                        COALESCE(uploads.anime_type, ''),
                        COALESCE(uploads.season_num, ''),
                        COALESCE(uploads.part_num, '')
                )
                """,
                params,
            ).fetchone()

            top = connection.execute(
                f"""
                SELECT
                    uploads.anime_name,
                    COALESCE(uploads.anime_type, '') AS anime_type,
                    COALESCE(uploads.season_num, '') AS season_num,
                    COALESCE(uploads.part_num, '') AS part_num,
                    COUNT(DISTINCT downloads.user_id) AS users_count,
                    COUNT(downloads.id) AS total_count
                FROM downloads
                JOIN uploads
                    ON downloads.session_id = uploads.session_id
                WHERE {where_join}
                GROUP BY
                    uploads.anime_name,
                    anime_type,
                    season_num,
                    part_num
                ORDER BY users_count DESC, total_count DESC
                LIMIT ?
                """,
                params + [limit],
            ).fetchall()

        return {
            "total": summary[0] if summary else 0,
            "users": summary[1] if summary else 0,
            "groups": groups_row[0] if groups_row else 0,
            "top": [dict(row) for row in top],
        }

    # ------------------------------------------------------------------
    # Reports
    # ------------------------------------------------------------------
    def save_report(
        self,
        session_id: str,
        user_id: int,
        text: Optional[str] = None,
    ) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO reports (
                    session_id,
                    user_id,
                    report_text
                )
                VALUES (?, ?, ?)
                """,
                (
                    session_id,
                    user_id,
                    text,
                ),
            )

            return cursor.lastrowid

    def get_all_reports(
        self,
        status: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        query = """
            SELECT
                reports.id,
                reports.session_id,
                reports.user_id,
                reports.report_text,
                reports.status,
                reports.created_at,
                uploads.anime_name,
                uploads.quality
            FROM reports
            JOIN uploads
                ON reports.session_id = uploads.session_id
        """

        params = ()

        if status:
            query += " WHERE reports.status = ?"
            params = (status,)

        query += " ORDER BY reports.created_at DESC"

        with self.connect() as connection:
            rows = connection.execute(
                query,
                params,
            ).fetchall()

        return [dict(row) for row in rows]

    def get_report_by_id(
        self,
        report_id: int,
    ) -> Optional[Dict[str, Any]]:
        """R8c: جزئیات کامل یک گزارش + اطلاعات فایل + یوزرنیم گزارش‌دهنده."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    reports.id,
                    reports.session_id,
                    reports.user_id,
                    reports.report_text,
                    reports.status,
                    reports.created_at,
                    uploads.anime_name,
                    COALESCE(uploads.anime_type, '') AS anime_type,
                    COALESCE(uploads.season_num, '') AS season_num,
                    COALESCE(uploads.part_num, '') AS part_num,
                    uploads.episode_range,
                    uploads.quality,
                    uploads.channel_chat_id,
                    uploads.channel_msg_range,
                    COALESCE(uploads.status, 'active') AS upload_status,
                    users.username AS reporter_username
                FROM reports
                JOIN uploads
                    ON reports.session_id = uploads.session_id
                LEFT JOIN users
                    ON users.user_id = reports.user_id
                WHERE reports.id = ?
                """,
                (report_id,),
            ).fetchone()

        return dict(row) if row else None

    def count_reports(
        self,
        status: Optional[str] = None,
    ) -> int:
        with self.connect() as connection:
            if status:
                return connection.execute(
                    """
                    SELECT COUNT(*)
                    FROM reports
                    WHERE status = ?
                    """,
                    (status,),
                ).fetchone()[0]

            return connection.execute(
                "SELECT COUNT(*) FROM reports"
            ).fetchone()[0]

    def count_recent_reports(
        self,
        session_id: str,
        minutes: int = 30,
    ) -> int:
        """فاز ۵: تعداد گزارش‌های یک فایل در بازهٔ اخیر (هشدار خرابی).

        وضعیت مهم نیست: گزارش بسته‌شده هم در پنجره شمرده می‌شود تا
        موج خرابیِ تکرارشونده دیده شود."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) FROM reports
                WHERE session_id = ?
                  AND created_at >= datetime('now', ?)
                """,
                (str(session_id), f"-{int(minutes)} minutes"),
            ).fetchone()
        return int(row[0]) if row else 0

    def add_report_detail(self, report_id: int, text: str) -> bool:
        """R35: افزودن «توضیح دقیق‌تر» به همان گزارش (بدون رکورد جدید).

        متن قبلی حفظ می‌شود و متن تازه با برچسب «توضیح تکمیلی» به آن
        اضافه می‌گردد؛ حداکثر ۳۰۰۰ نویسه نگه داشته می‌شود.
        """
        report = self.get_report_by_id(report_id)
        if not report:
            return False

        previous = (report.get("report_text") or "").strip()
        extra = (text or "").strip()
        if not extra:
            return False

        merged = (
            f"{previous}\n\n➕ توضیح تکمیلی ({len(extra)} نویسه):\n{extra}"
            if previous
            else extra
        )[:3000]

        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE reports SET report_text = ? WHERE id = ?",
                (merged, int(report_id)),
            )
        return cursor.rowcount > 0

    def update_report_status(
        self,
        report_id: int,
        status: str,
    ) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE reports
                SET status = ?
                WHERE id = ?
                """,
                (
                    status,
                    report_id,
                ),
            )

            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Uploads
    # ------------------------------------------------------------------
    @staticmethod
    def derive_airing_status(chat_id: Any) -> Optional[str]:
        """وضعیت پخش پیش‌فرض را از روی کانال دیتابیس تعیین می‌کند.

        قانون: نام دیتابیس حاوی «درحال» ⇒ «درحال پخش»؛
        بقیه دیتابیس‌های اصلی (اتمام پخش/سینمایی) ⇒ «اتمام پخش».
        برای کانال‌های سفارشی (خارج از config.DATABASES) مقدار
        برنمی‌گرداند؛ صداکننده باید airing_status را خودش بدهد.
        """
        if chat_id is None or str(chat_id).strip() == "":
            if config.DATABASES:
                chat_id = config.DATABASES[0]["chat_id"]
            else:
                return None

        try:
            cid = int(chat_id)
        except (TypeError, ValueError):
            return None

        for db_entry in config.DATABASES:
            if db_entry["chat_id"] == cid:
                return (
                    "درحال پخش"
                    if "درحال" in db_entry["name"]
                    else "اتمام پخش"
                )

        return None

    # ------------------------------------------------------------------
    # R55 — بازدید خلاصه داستان / پست‌ها (آمار کاربران)
    # ------------------------------------------------------------------
    def record_view_event(
        self,
        user_id: int,
        view_type: str,
        anime_name: str = "",
        season_num: str = "",
        part_num: str = "",
        post_id: str = "",
        post_name: str = "",
    ) -> None:
        """R55: ثبت یک بازدید موفق ('summary' یا 'post') برای آمار.

        مثل record_download — ردیف تازه؛ در کنار آمار دانلود/کاربران
        نگه داشته می‌شود و هیچ دادهٔ قبلی را عوض نمی‌کند.
        """
        kind = "post" if view_type == "post" else "summary"
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO view_events (
                    user_id, view_type, anime_name, season_num,
                    part_num, post_id, post_name
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_id,
                    kind,
                    (anime_name or "").strip(),
                    (season_num or "").strip(),
                    (part_num or "").strip(),
                    (post_id or "").strip(),
                    (post_name or "").strip(),
                ),
            )

    def get_view_counts(self) -> Dict[str, int]:
        """R55: شمار کل بازدیدها — {'summary': N, 'post': M, 'total': N+M}."""
        counts = {"summary": 0, "post": 0, "total": 0}
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT view_type, COUNT(*) AS n
                FROM view_events
                GROUP BY view_type
                """
            ).fetchall()
        for row in rows:
            key = row["view_type"] if row["view_type"] in ("summary", "post") else "summary"
            counts[key] = row["n"]
        counts["total"] = counts["summary"] + counts["post"]
        return counts

    def get_recent_view_events(
        self,
        limit: int = 10,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """R55: آخرین بازدیدها با نام کاربر (جدیدترین اول)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    view_events.*,
                    users.username,
                    users.first_name,
                    users.last_name
                FROM view_events
                LEFT JOIN users
                    ON users.user_id = view_events.user_id
                ORDER BY view_events.id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_view_events(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM view_events"
            ).fetchone()[0]

    def get_user_view_info(self) -> Dict[int, Dict[str, Any]]:
        """R55: برای هر کاربر — شمار بازدید خلاصه/پست + آخرین بازدید.

        خروجی: {user_id: {"summary": n, "post": m, "last": {...} یا None}}
        (دقیقاً هم‌شکل get_user_download_info).
        """
        with self.connect() as connection:
            count_rows = connection.execute(
                """
                SELECT
                    user_id,
                    SUM(CASE WHEN view_type = 'summary' THEN 1 ELSE 0 END)
                        AS summary_count,
                    SUM(CASE WHEN view_type = 'post' THEN 1 ELSE 0 END)
                        AS post_count
                FROM view_events
                GROUP BY user_id
                """
            ).fetchall()
            last_rows = connection.execute(
                """
                SELECT *
                FROM view_events
                WHERE id IN (SELECT MAX(id) FROM view_events GROUP BY user_id)
                """
            ).fetchall()

        info: Dict[int, Dict[str, Any]] = {}
        for row in count_rows:
            info[row["user_id"]] = {
                "summary": row["summary_count"],
                "post": row["post_count"],
                "last": None,
            }
        for row in last_rows:
            entry = info.setdefault(
                row["user_id"], {"summary": 0, "post": 0, "last": None}
            )
            entry["last"] = dict(row)
        return info
