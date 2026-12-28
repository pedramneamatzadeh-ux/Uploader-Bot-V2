"""پنل یونا: تاریخچه‌ی کاربر، علاقه‌مندی‌ها، انتخاب تصادفی و پیام گاه‌به‌گاه.

جدول‌های این بخش در core.py ساخته می‌شوند؛ این میکس‌این فقط
کوئری‌های پنل یونا را نگه می‌دارد تا فایل‌های موجود دست‌نخورده بمانند.
"""

import logging
import random
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_FAVORITES = 25
# فاز ب۳: سقف درخواست‌های باز هر کاربر (ضد اسپم — تصمیم طراحی ۴.۳)
MAX_OPEN_REQUESTS = 3

# وضعیت‌های درخواست انیمه (درخواست کاربر): pending=در بررسی،
# done=آماده شد، rejected=این بار نشد
REQUEST_PENDING = "pending"
REQUEST_DONE = "done"
REQUEST_REJECTED = "rejected"

# وضعیت‌های تیکت پشتیبانی (فاز ب۴): open=باز، answered=پاسخ داده شد، closed=بسته
SUPPORT_OPEN = "open"
SUPPORT_ANSWERED = "answered"
SUPPORT_CLOSED = "closed"

# فرستنده‌های پیام‌های نخ گفتگوی تیکت (جدول support_messages)
SUPPORT_MSG_USER = "user"
SUPPORT_MSG_ADMIN = "admin"

# رأی علاقه‌مندی لایت ناول یونا (۲.۰.۸): هر کاربر یک رأی، قابل تغییر
LIGHT_NOVEL_CHOICE_LOVE_SOON = "love_soon"
LIGHT_NOVEL_CHOICE_LIKE = "like"
LIGHT_NOVEL_CHOICE_IDC = "idc"
LIGHT_NOVEL_CHOICE_DISLIKE = "dislike"
LIGHT_NOVEL_CHOICES = (
    LIGHT_NOVEL_CHOICE_LOVE_SOON,
    LIGHT_NOVEL_CHOICE_LIKE,
    LIGHT_NOVEL_CHOICE_IDC,
    LIGHT_NOVEL_CHOICE_DISLIKE,
)


class YunaMixin:

    # ------------------------------------------------------------------
    # تاریخچه‌ی دانلود کاربر (از جدول downloads موجود)
    # ------------------------------------------------------------------
    def get_user_history(
        self,
        user_id: int,
        limit: int = 5,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """فصل‌های دانلودشده‌ی یک کاربر، گروه‌بندی‌شده و تازه‌ترین اول."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    u.anime_name,
                    COALESCE(u.anime_type, '') AS anime_type,
                    COALESCE(u.season_num, '') AS season_num,
                    COALESCE(u.part_num, '') AS part_num,
                    COUNT(d.id) AS downloads_count,
                    MAX(d.downloaded_at) AS last_at,
                    (
                        SELECT u2.quality
                        FROM downloads d2
                        JOIN uploads u2
                          ON u2.session_id = d2.session_id
                        WHERE d2.user_id = d.user_id
                          AND u2.anime_name = u.anime_name
                          AND COALESCE(u2.season_num, '')
                              = COALESCE(u.season_num, '')
                          AND COALESCE(u2.part_num, '')
                              = COALESCE(u.part_num, '')
                          AND COALESCE(u2.anime_type, '')
                              = COALESCE(u.anime_type, '')
                        ORDER BY d2.id DESC
                        LIMIT 1
                    ) AS last_quality
                FROM downloads d
                JOIN uploads u
                  ON u.session_id = d.session_id
                WHERE d.user_id = ?
                GROUP BY
                    u.anime_name, anime_type, season_num, part_num
                ORDER BY MAX(d.id) DESC
                LIMIT ? OFFSET ?
                """,
                (user_id, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_user_history(self, user_id: int) -> int:
        """تعداد فصل‌های یکتای دانلودشده‌ی کاربر."""
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT COUNT(*) FROM (
                    SELECT 1
                    FROM downloads d
                    JOIN uploads u
                      ON u.session_id = d.session_id
                    WHERE d.user_id = ?
                    GROUP BY
                        u.anime_name,
                        COALESCE(u.anime_type, ''),
                        COALESCE(u.season_num, ''),
                        COALESCE(u.part_num, '')
                )
                """,
                (user_id,),
            ).fetchone()[0]

    def get_user_download_totals(self, user_id: int) -> Dict[str, Any]:
        """جمع دانلودها و فصل‌های کاربر + آخرین دانلود (برای سربرگ پنل)."""
        with self.connect() as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM downloads WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0]
            last = self.get_last_download(user_id)
        return {
            "total": total,
            "groups": self.count_user_history(user_id),
            "last": last,
        }

    def get_last_download(self, user_id: int) -> Optional[Dict[str, Any]]:
        """آخرین دانلود یک کاربر (هر فایل/لینک) یا None."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    u.anime_name,
                    COALESCE(u.anime_type, '') AS anime_type,
                    COALESCE(u.season_num, '') AS season_num,
                    COALESCE(u.part_num, '') AS part_num,
                    u.quality,
                    d.downloaded_at
                FROM downloads d
                JOIN uploads u
                  ON u.session_id = d.session_id
                WHERE d.user_id = ?
                ORDER BY d.id DESC
                LIMIT 1
                """,
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # علاقه‌مندی‌های کاربر (⭐ از تاریخچه)
    # ------------------------------------------------------------------
    @staticmethod
    def _favorite_key(
        anime_name: str,
        season_num=None,
        part_num=None,
        anime_type=None,
    ) -> tuple:
        return (
            anime_name or "",
            (season_num or "").strip() if isinstance(season_num, str) else (season_num or ""),
            (part_num or "").strip() if isinstance(part_num, str) else (part_num or ""),
            (anime_type or "").strip() if isinstance(anime_type, str) else (anime_type or ""),
        )

    def is_user_favorite(
        self,
        user_id: int,
        anime_name: str,
        season_num=None,
        part_num=None,
        anime_type=None,
    ) -> bool:
        name, season, part, atype = self._favorite_key(
            anime_name, season_num, part_num, anime_type
        )
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT 1 FROM user_favorites
                WHERE user_id = ?
                  AND anime_name = ?
                  AND season_num = ?
                  AND part_num = ?
                  AND anime_type = ?
                LIMIT 1
                """,
                (user_id, name, season, part, atype),
            ).fetchone()
        return row is not None

    def toggle_user_favorite(
        self,
        user_id: int,
        anime_name: str,
        season_num=None,
        part_num=None,
        anime_type=None,
    ) -> str:
        """«added» = اضافه شد، «removed» = برداشته شد، «full» = لیست پر است."""
        name, season, part, atype = self._favorite_key(
            anime_name, season_num, part_num, anime_type
        )
        with self.connect() as connection:
            existing = connection.execute(
                """
                SELECT id FROM user_favorites
                WHERE user_id = ?
                  AND anime_name = ?
                  AND season_num = ?
                  AND part_num = ?
                  AND anime_type = ?
                LIMIT 1
                """,
                (user_id, name, season, part, atype),
            ).fetchone()
            if existing:
                connection.execute(
                    "DELETE FROM user_favorites WHERE id = ?",
                    (existing[0],),
                )
                return "removed"

            count = connection.execute(
                "SELECT COUNT(*) FROM user_favorites WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0]
            if count >= MAX_FAVORITES:
                return "full"

            connection.execute(
                """
                INSERT INTO user_favorites
                    (user_id, anime_name, season_num, part_num, anime_type)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, name, season, part, atype),
            )
            return "added"

    def get_user_favorites(
        self,
        user_id: int,
        limit: int = 5,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM user_favorites
                WHERE user_id = ?
                ORDER BY id DESC
                LIMIT ? OFFSET ?
                """,
                (user_id, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_user_favorites(self, user_id: int) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM user_favorites WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0]

    def delete_user_favorite(self, favorite_id: int, user_id: int) -> bool:
        """حذف علاقه‌مندی فقط اگر مال همان کاربر باشد."""
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM user_favorites WHERE id = ? AND user_id = ?",
                (favorite_id, user_id),
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # درخواست انیمه 📥 (فاز ب۳): ثبت کاربر + پنل ادمین
    # ------------------------------------------------------------------
    @staticmethod
    def _request_key(anime_name: str) -> str:
        """کلید مقایسه‌ی نام درخواست: فاصله‌های اضافی و بزرگی حروف نادیده."""
        return " ".join(str(anime_name or "").split()).casefold()

    def create_anime_request(
        self,
        user_id: int,
        username: Optional[str],
        anime_name: str,
        note: Optional[str] = None,
    ) -> tuple:
        """ثبت درخواست تازه؛ خروجی ("created"|"duplicate"|"full"|"invalid", row|None).

        «duplicate» یعنی همین کاربر درخواستِ باز با همین نام دارد؛
        «full» یعنی سقف درخواست باز (۳) پر است.
        """
        name = " ".join(str(anime_name or "").split())[:200]
        clean_note = (" ".join(str(note or "").split())[:300]) or None
        if not name:
            return "invalid", None
        key = self._request_key(name)
        with self.connect() as connection:
            open_rows = connection.execute(
                """
                SELECT anime_name FROM anime_requests
                WHERE user_id = ? AND status = ?
                """,
                (user_id, REQUEST_PENDING),
            ).fetchall()
            if any(self._request_key(row[0]) == key for row in open_rows):
                return "duplicate", None
            if len(open_rows) >= MAX_OPEN_REQUESTS:
                return "full", None
            cursor = connection.execute(
                """
                INSERT INTO anime_requests
                    (user_id, username, anime_name, note, status)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, username, name, clean_note, REQUEST_PENDING),
            )
            request_id = cursor.lastrowid
            row = connection.execute(
                "SELECT * FROM anime_requests WHERE id = ?", (request_id,)
            ).fetchone()
        return "created", dict(row) if row else None

    @staticmethod
    def _request_status_sql(status: Optional[str]) -> tuple:
        if status in (REQUEST_PENDING, REQUEST_DONE, REQUEST_REJECTED):
            return " AND status = ?", [status]
        return "", []

    def get_user_anime_requests(
        self, user_id: int, limit: int = 4, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """درخواست‌های یک کاربر: بازها اول، بعد تازه‌ترین‌ها."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM anime_requests
                WHERE user_id = ?
                ORDER BY (status = ?) DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (user_id, REQUEST_PENDING, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_user_anime_requests(self, user_id: int) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM anime_requests WHERE user_id = ?",
                (user_id,),
            ).fetchone()[0]

    def get_anime_request(self, request_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM anime_requests WHERE id = ?", (request_id,)
            ).fetchone()
        return dict(row) if row else None

    def list_anime_requests(
        self,
        status: Optional[str] = None,
        limit: int = 5,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """فهرست ادمین. فیلتر «pending» از قدیمی‌ترین (صف رسیدگی) شروع می‌شود."""
        status_sql, params = self._request_status_sql(status)
        order = (
            "ORDER BY (status = ?) DESC, id DESC" if not status_sql
            else "ORDER BY id ASC" if status == REQUEST_PENDING
            else "ORDER BY id DESC"
        )
        order_params = [REQUEST_PENDING] if not status_sql else []
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM anime_requests
                WHERE 1 = 1 {status_sql}
                {order}
                LIMIT ? OFFSET ?
                """,
                (*params, *order_params, limit, offset) if not status_sql
                else (*params, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_anime_requests(self, status: Optional[str] = None) -> int:
        status_sql, params = self._request_status_sql(status)
        with self.connect() as connection:
            return connection.execute(
                f"SELECT COUNT(*) FROM anime_requests WHERE 1 = 1 {status_sql}",
                params,
            ).fetchone()[0]

    def set_anime_request_status(
        self,
        request_id: int,
        status: str,
        handled_by: Optional[int] = None,
        handled_by_name: Optional[str] = None,
        share_code: Optional[str] = None,
    ) -> bool:
        """تغییر وضعیت فقط از حالت pending؛ False یعنی قبلاً رسیدگی شده/نبوده."""
        if status not in (REQUEST_DONE, REQUEST_REJECTED, REQUEST_PENDING):
            return False
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE anime_requests
                SET status = ?,
                    share_code = ?,
                    handled_by = ?,
                    handled_by_name = ?,
                    handled_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = ?
                """,
                (
                    status,
                    share_code,
                    handled_by,
                    handled_by_name,
                    request_id,
                    REQUEST_PENDING,
                ),
            )
        return cursor.rowcount > 0

    def delete_anime_request(self, request_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM anime_requests WHERE id = ?", (request_id,)
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # پشتیبانی 🛟 (فاز ب۴): تیکت سبک کاربر + پاسخ ادمین
    # ------------------------------------------------------------------
    def create_support_ticket(
        self,
        user_id: int,
        username: Optional[str],
        text: str,
    ) -> tuple:
        """ثبت تیکت تازه؛ خروجی ("created"|"open_exists"|"invalid", row|None).

        هر کاربر فقط یک تیکتِ باز می‌تواند داشته باشد. این متد فقط
        تیکتِ تازه می‌سازد؛ ارسال پیام بعدی داخل تیکتِ پاسخ‌داده‌شده
        از submit_support_message می‌گذرد (اصلاحیه‌ی ب۴: تیکتِ پاسخ‌داده
        بسته نمی‌شود و سؤال بعدی همان تیکت ادامه پیدا می‌کند).
        """
        clean = str(text or "").strip()[:1000]
        if not clean:
            return "invalid", None
        with self.connect() as connection:
            existing = connection.execute(
                """
                SELECT * FROM support_tickets
                WHERE user_id = ? AND status = ?
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, SUPPORT_OPEN),
            ).fetchone()
            if existing:
                return "open_exists", dict(existing)
            cursor = connection.execute(
                """
                INSERT INTO support_tickets (user_id, username, text, status)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, username, clean, SUPPORT_OPEN),
            )
            ticket_id = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO support_messages
                    (ticket_id, sender_type, text)
                VALUES (?, ?, ?)
                """,
                (ticket_id, SUPPORT_MSG_USER, clean),
            )
            row = connection.execute(
                "SELECT * FROM support_tickets WHERE id = ?",
                (ticket_id,),
            ).fetchone()
        return "created", dict(row) if row else None

    def get_support_ticket(self, ticket_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
        return dict(row) if row else None

    def get_support_messages(self, ticket_id: int) -> List[Dict[str, Any]]:
        """همه‌ی پیام‌های نخ یک تیکت به ترتیب زمانی (کاربر و ادمین)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM support_messages
                WHERE ticket_id = ?
                ORDER BY id ASC
                """,
                (ticket_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_unanswered_support_messages(
        self, ticket_id: int
    ) -> List[Dict[str, Any]]:
        """سؤال‌های کاربر در این تیکت که هنوز پاسخی به آن‌ها وصل نیست."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT m.* FROM support_messages m
                WHERE m.ticket_id = ?
                  AND m.sender_type = ?
                  AND NOT EXISTS (
                        SELECT 1 FROM support_messages a
                        WHERE a.reply_to_id = m.id
                          AND a.sender_type = ?
                  )
                ORDER BY m.id ASC
                """,
                (ticket_id, SUPPORT_MSG_USER, SUPPORT_MSG_ADMIN),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_active_support_ticket(
        self, user_id: int
    ) -> Optional[Dict[str, Any]]:
        """آخرین تیکتِ بسته‌نشده‌ی کاربر (باز یا پاسخ‌داده) یا None."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM support_tickets
                WHERE user_id = ? AND status IN (?, ?)
                ORDER BY id DESC LIMIT 1
                """,
                (user_id, SUPPORT_OPEN, SUPPORT_ANSWERED),
            ).fetchone()
        return dict(row) if row else None

    def submit_support_message(
        self,
        user_id: int,
        username: Optional[str],
        text: str,
        ticket_id: Optional[int] = None,
    ) -> tuple:
        """ارسال پیام پشتیبانی کاربر؛ خروجی (نتیجه, row|None).

        نتیجه‌ها:
        - "created": تیکتِ تازه ساخته شد (اولین سؤال).
        - "followup": پیام به همان تیکتِ پاسخ‌داده/(مشخص‌شده) اضافه شد
          و وضعیت تیکت دوباره «باز» شد تا ادمین آن را ببیند (اصلاحیه‌ی
          ب۴: دکمه‌ی «سؤال دیگه دارم» روی اعلان پاسخ همین مسیر است).
        - "open_exists": کاربر تیکتِ بازی با سؤالِ بی‌پاسخ دارد و پیام
          تازه‌ی عمومی نباید ثبت شود (صبر تا پاسخ).
        - "invalid": متن خالی.

        اگر ticket_id داده شود و تیکت مال کاربر و بسته‌نشده باشد، پیام
        دقیقاً به همان تیکت می‌رود — حتی اگر سؤالِ بی‌پاسخی هم در آن
        باشد، چون کاربر صریحاً «سؤال دیگه» را از اعلان پاسخ زده است.
        بدون ticket_id، تیکتِ پاسخ‌داده‌ی فعال به‌صورت خودکار ادامه
        پیدا می‌کند (نه تیکتِ تازه).
        """
        clean = str(text or "").strip()[:1000]
        if not clean:
            return "invalid", None

        result = "invalid"
        ticket_row: Optional[Dict[str, Any]] = None
        with self.connect() as connection:
            ticket = None
            if ticket_id:
                row = connection.execute(
                    """
                    SELECT * FROM support_tickets
                    WHERE id = ? AND user_id = ?
                    """,
                    (ticket_id, user_id),
                ).fetchone()
                if row and str(row["status"] or "") != SUPPORT_CLOSED:
                    ticket = row

            if ticket is None:
                open_row = connection.execute(
                    """
                    SELECT * FROM support_tickets
                    WHERE user_id = ? AND status = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (user_id, SUPPORT_OPEN),
                ).fetchone()
                if open_row and not ticket_id:
                    # مسیر عمومی (دکمه‌ی پیام به تیم): سؤالِ بی‌پاسخِ
                    # قبلی هست؛ پیام تازه ثبت نمی‌شود.
                    result = "open_exists"
                    ticket_row = dict(open_row)
                elif open_row and ticket_id:
                    # تیکتِ مشخص بسته/نامعتبر بوده ولی تیکتِ بازِ دیگری
                    # هست؛ همان رفتار مسیر عمومی امن‌تر است.
                    result = "open_exists"
                    ticket_row = dict(open_row)
                else:
                    answered_row = None
                    if not ticket_id:
                        answered_row = connection.execute(
                            """
                            SELECT * FROM support_tickets
                            WHERE user_id = ? AND status = ?
                            ORDER BY id DESC LIMIT 1
                            """,
                            (user_id, SUPPORT_ANSWERED),
                        ).fetchone()
                    if answered_row:
                        ticket = answered_row

            if ticket is not None:
                tid = ticket["id"]
                connection.execute(
                    """
                    INSERT INTO support_messages
                        (ticket_id, sender_type, text)
                    VALUES (?, ?, ?)
                    """,
                    (tid, SUPPORT_MSG_USER, clean),
                )
                connection.execute(
                    """
                    UPDATE support_tickets
                    SET status = ?,
                        username = COALESCE(?, username)
                    WHERE id = ?
                    """,
                    (SUPPORT_OPEN, username, tid),
                )
                row = connection.execute(
                    "SELECT * FROM support_tickets WHERE id = ?", (tid,)
                ).fetchone()
                result = "followup"
                ticket_row = dict(row) if row else None
            elif result != "open_exists":
                cursor = connection.execute(
                    """
                    INSERT INTO support_tickets
                        (user_id, username, text, status)
                    VALUES (?, ?, ?, ?)
                    """,
                    (user_id, username, clean, SUPPORT_OPEN),
                )
                tid = cursor.lastrowid
                connection.execute(
                    """
                    INSERT INTO support_messages
                        (ticket_id, sender_type, text)
                    VALUES (?, ?, ?)
                    """,
                    (tid, SUPPORT_MSG_USER, clean),
                )
                row = connection.execute(
                    "SELECT * FROM support_tickets WHERE id = ?", (tid,)
                ).fetchone()
                result = "created"
                ticket_row = dict(row) if row else None
        return result, ticket_row

    @staticmethod
    def _support_status_sql(status: Optional[str]) -> tuple:
        if status in (SUPPORT_OPEN, SUPPORT_ANSWERED, SUPPORT_CLOSED):
            return " AND status = ?", [status]
        return "", []

    def list_support_tickets(
        self,
        status: Optional[str] = None,
        limit: int = 5,
        offset: int = 0,
    ) -> List[Dict[str, Any]]:
        """فهرست ادمین؛ فیلتر «open» از قدیمی‌ترین (صف رسیدگی) شروع می‌شود."""
        status_sql, params = self._support_status_sql(status)
        order = (
            "ORDER BY (status = ?) DESC, id DESC" if not status_sql
            else "ORDER BY id ASC" if status == SUPPORT_OPEN
            else "ORDER BY id DESC"
        )
        order_params = [SUPPORT_OPEN] if not status_sql else []
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM support_tickets
                WHERE 1 = 1 {status_sql}
                {order}
                LIMIT ? OFFSET ?
                """,
                (*params, *order_params, limit, offset) if not status_sql
                else (*params, limit, offset),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_support_tickets(self, status: Optional[str] = None) -> int:
        status_sql, params = self._support_status_sql(status)
        with self.connect() as connection:
            return connection.execute(
                f"SELECT COUNT(*) FROM support_tickets WHERE 1 = 1 {status_sql}",
                params,
            ).fetchone()[0]

    def answer_support_question(
        self,
        ticket_id: int,
        message_id: int,
        reply_text: str,
        admin_id: Optional[int] = None,
        admin_name: Optional[str] = None,
    ) -> bool:
        """ثبت پاسخ ادمین برای یک سؤال مشخص از نخ تیکت.

        پاسخ با reply_to_id به همان سؤال وصل می‌شود. وضعیت تیکت بعد
        از پاسخ: اگر سؤالِ بی‌پاسخِ دیگری مانده باشد «باز» می‌ماند،
        وگرنه «پاسخ‌داده» می‌شود (ولی بسته نمی‌شود؛ بستن فقط با دست
        ادمین است). روی تیکتِ بسته پاسخ ثبت نمی‌شود.
        فیلدهای reply_* تیکت هم (برای سازگاری قدیمی) با آخرین پاسخ
        به‌روز می‌شوند.
        """
        clean = str(reply_text or "").strip()[:2000]
        if not clean or not message_id:
            return False
        answered = False
        with self.connect() as connection:
            ticket = connection.execute(
                "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
            if not ticket or str(ticket["status"] or "") == SUPPORT_CLOSED:
                return False
            question = connection.execute(
                """
                SELECT * FROM support_messages
                WHERE id = ? AND ticket_id = ? AND sender_type = ?
                """,
                (message_id, ticket_id, SUPPORT_MSG_USER),
            ).fetchone()
            if not question:
                return False
            connection.execute(
                """
                INSERT INTO support_messages
                    (ticket_id, sender_type, text, admin_id, admin_name,
                     reply_to_id)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ticket_id, SUPPORT_MSG_ADMIN, clean, admin_id,
                 admin_name, message_id),
            )
            remaining = connection.execute(
                """
                SELECT COUNT(*) FROM support_messages m
                WHERE m.ticket_id = ?
                  AND m.sender_type = ?
                  AND NOT EXISTS (
                        SELECT 1 FROM support_messages a
                        WHERE a.reply_to_id = m.id
                          AND a.sender_type = ?
                  )
                """,
                (ticket_id, SUPPORT_MSG_USER, SUPPORT_MSG_ADMIN),
            ).fetchone()[0]
            new_status = SUPPORT_OPEN if remaining else SUPPORT_ANSWERED
            cursor = connection.execute(
                """
                UPDATE support_tickets
                SET status = ?,
                    reply_text = ?,
                    replied_by = ?,
                    replied_by_name = ?,
                    replied_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status IN (?, ?)
                """,
                (new_status, clean, admin_id, admin_name,
                 ticket_id, SUPPORT_OPEN, SUPPORT_ANSWERED),
            )
            answered = cursor.rowcount > 0
        return answered

    def answer_support_ticket(
        self,
        ticket_id: int,
        reply_text: str,
        admin_id: Optional[int] = None,
        admin_name: Optional[str] = None,
    ) -> bool:
        """پاسخ به سؤالِ مناسب تیکت (رابط قدیمی، سازگار).

        اگر سؤالِ بی‌پاسخی هست به آخرین سؤالِ بی‌پاسخ پاسخ می‌دهد؛
        اگر همه پاسخ داده شده‌اند، پاسخِ دوباره‌ای به آخرین سؤال ثبت
        می‌کند (ادمین می‌تواند در وضعیت «پاسخ‌داده» هم دوباره پاسخ
        بدهد). روی تیکتِ بسته ممکن نیست.
        """
        messages = self.get_support_messages(ticket_id)
        user_messages = [
            m for m in messages if m.get("sender_type") == SUPPORT_MSG_USER
        ]
        if not user_messages:
            # تیکتِ قدیمیِ بدون نخ (بک‌فیل init نشده): اولین سؤال را
            # از روی text تیکت بساز تا پاسخ به یک سؤال واقعی وصل شود.
            ticket = self.get_support_ticket(ticket_id)
            if not ticket:
                return False
            with self.connect() as connection:
                cursor = connection.execute(
                    """
                    INSERT INTO support_messages
                        (ticket_id, sender_type, text, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (ticket_id, SUPPORT_MSG_USER,
                     str(ticket.get("text") or ""),
                     ticket.get("created_at")),
                )
                target_id = cursor.lastrowid
            return self.answer_support_question(
                ticket_id, target_id, reply_text, admin_id, admin_name
            )
        answered_ids = {
            m.get("reply_to_id")
            for m in messages
            if m.get("sender_type") == SUPPORT_MSG_ADMIN
        }
        pending = [
            m for m in user_messages if m.get("id") not in answered_ids
        ]
        target = pending[-1] if pending else user_messages[-1]
        return self.answer_support_question(
            ticket_id, int(target.get("id") or 0), reply_text,
            admin_id, admin_name,
        )

    def close_support_ticket(self, ticket_id: int) -> bool:
        """بستن تیکت از حالت باز/پاسخ‌داده‌شده (اطلاعات پاسخ حفظ می‌شود)."""
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE support_tickets
                SET status = ?
                WHERE id = ? AND status IN (?, ?)
                """,
                (SUPPORT_CLOSED, ticket_id, SUPPORT_OPEN, SUPPORT_ANSWERED),
            )
        return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # انتخاب تصادفی فصل برای دکمه‌ی غافلگیری 🎲
    # ------------------------------------------------------------------
    def get_random_active_group(
        self,
        exclude_code: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """یک فصل فعالِ تصادفی که دست‌کم یک آپلود فعال دارد."""
        sql = """
            SELECT
                gl.share_code,
                gl.anime_name,
                gl.season_num,
                gl.part_num,
                gl.anime_type
            FROM group_links gl
            WHERE COALESCE(gl.status, 'active') = 'active'
              AND EXISTS (
                    SELECT 1
                    FROM uploads u
                    WHERE u.anime_name = gl.anime_name
                      AND COALESCE(u.season_num, '') = gl.season_num
                      AND COALESCE(u.part_num, '') = gl.part_num
                      AND COALESCE(u.anime_type, '') = gl.anime_type
                      AND COALESCE(u.status, 'active') = 'active'
              )
        """
        params: List[Any] = []
        if exclude_code:
            sql += " AND gl.share_code != ?"
            params.append(exclude_code)
        sql += " ORDER BY RANDOM() LIMIT 1"

        with self.connect() as connection:
            row = connection.execute(sql, params).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # غافلگیری: انتخاب یک انیمه + پیشنهاد فصل اول + آثار دیگرش
    # ------------------------------------------------------------------
    @staticmethod
    def _surprise_sort_key(row: Dict[str, Any]) -> tuple:
        """همان ترتیب آرشیو (groups._group_sort_key) روی ردیف group_links.

        سریالی‌ها اول (فصل عددی صعودی، بعد غیرعددی، بعد بدون فصل)،
        سینمایی‌ها آخر (شماره فیلم صعودی). پس عنصر اول = فصل اول.
        """
        cinema = 1 if (row.get("anime_type") or "") == "سینمایی" else 0

        season = str(row.get("season_num") or "")
        if season.isdigit():
            season_key = (0, int(season), "")
        elif season:
            season_key = (1, 0, season)
        else:
            season_key = (2, 0, "")

        part = str(row.get("part_num") or "")
        if part.isdigit():
            part_key = (0, int(part), "")
        elif part:
            part_key = (1, 0, part)
        else:
            part_key = (2, 0, "")

        return (cinema, season_key, part_key)

    @staticmethod
    def _surprise_identity(name: Optional[str]) -> str:
        """کلید هویت یک انیمه برای گروه‌بندی غافلگیری.

        اسم نمایشی آرشیو ملاک است (مثلاً سینماییِ خامِ «Yuru Camp△ Movie»
        نمایشش «Yuru Camp△» است و زیر همان انیمه می‌رود). اگر نگاشت
        نمایشی نباشد، پسوندهای رایج اسم خام هم حذف می‌شوند تا
        «X Movie» و «X Season 2» زیر «X» گروه‌بندی شوند.
        """
        value = " ".join(str(name or "").split())
        value = re.sub(
            r"[\s\-—–:]+(?:the\s+)?movie(?:\s*\d+)?(?:\s*[:\-–—.].*)?$",
            "",
            value,
            flags=re.IGNORECASE,
        )
        value = re.sub(
            r"[\s\-—–:]+season\s*\d*\s*$", "", value, flags=re.IGNORECASE
        )
        value = re.sub(r"\s*فصل\s*\d+\s*$", "", value)
        return " ".join(value.split()).casefold()

    def get_random_anime_suggestion(
        self,
        exclude_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """یک انیمه‌ی تصادفی از آرشیو + گروه «اول» آن و بقیه‌ی آثارش.

        خروجی: {"group": گروه پیشنهادی (فصل اول)، "others": [بقیه‌ی گروه‌ها]}
        یا None اگر انیمه‌ی واجد شرایطی نباشد.

        گروه‌بندی بر اساس هویت نمایشی انیمه است، نه اسم خام؛ چون در
        آرشیو سینمایی‌ها گاهی اسم جدا دارند (مثلاً «Yuru Camp△ Movie»
        کنار فصل‌های «Yuru Camp△»). قاعده‌ی سینمایی (درخواست مالک):
        سینمایی فقط وقتی پیشنهادِ قابل‌ارسال است که آن انیمه هیچ اثر
        فصلی/سریالی نداشته باشد و فقط یک سینمایی داشته باشد؛ سینماییِ
        انیمه‌ی فصلی فقط در لیست متنیِ آثار دیگر می‌آید.

        exclude_name اسم خام آخرین پیشنهاد است؛ انیمه‌ی متناظرش آخر
        صف می‌آید و فقط اگر گزینه‌ی واجد شرایط دیگری نباشد دوباره
        پیشنهاد می‌شود.
        """
        active_exists = """
              AND EXISTS (
                    SELECT 1
                    FROM uploads u
                    WHERE u.anime_name = gl.anime_name
                      AND COALESCE(u.season_num, '') = gl.season_num
                      AND COALESCE(u.part_num, '') = gl.part_num
                      AND COALESCE(u.anime_type, '') = gl.anime_type
                      AND COALESCE(u.status, 'active') = 'active'
              )
        """
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT
                    gl.share_code,
                    gl.anime_name,
                    gl.season_num,
                    gl.part_num,
                    gl.anime_type
                FROM group_links gl
                WHERE COALESCE(gl.status, 'active') = 'active'
                  {active_exists}
                """
            ).fetchall()
        if not rows:
            return None

        exact_display, by_name_display = self.get_display_index()

        identities: Dict[str, List[Dict[str, Any]]] = {}
        identity_by_raw_name: Dict[str, str] = {}
        seen_global = set()
        for row in rows:
            group = dict(row)
            raw_key = (
                group.get("anime_name") or "",
                group.get("season_num") or "",
                group.get("part_num") or "",
                group.get("anime_type") or "",
            )
            if raw_key in seen_global:
                continue
            seen_global.add(raw_key)

            display = (
                exact_display.get(
                    (
                        raw_key[0],
                        str(raw_key[1]).strip(),
                        str(raw_key[2]).strip(),
                    )
                )
                or by_name_display.get(raw_key[0])
                or raw_key[0]
            )
            identity = self._surprise_identity(display)
            identity_by_raw_name[raw_key[0]] = identity
            identities.setdefault(identity, []).append(group)

        proposals = []
        for identity, groups in identities.items():
            groups.sort(key=self._surprise_sort_key)
            # یک گروهِ واحد (فصل/پارت/نوع یکسان از چند اسم خام) یکی حساب می‌شود
            seen_keys = set()
            deduped: List[Dict[str, Any]] = []
            for group in groups:
                key = (
                    group.get("season_num") or "",
                    group.get("part_num") or "",
                    group.get("anime_type") or "",
                )
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                deduped.append(group)

            non_cinema = [
                g for g in deduped if (g.get("anime_type") or "") != "سینمایی"
            ]
            cinemas = [
                g for g in deduped if (g.get("anime_type") or "") == "سینمایی"
            ]
            if non_cinema:
                primary = non_cinema[0]
            elif len(cinemas) == 1:
                primary = cinemas[0]
            else:
                continue

            others = [g for g in deduped if g is not primary]
            proposals.append((identity, primary, others))

        if not proposals:
            return None

        random.shuffle(proposals)
        if exclude_name:
            excluded_identity = identity_by_raw_name.get(
                exclude_name
            ) or self._surprise_identity(exclude_name)
            for idx, (identity, _primary, _others) in enumerate(proposals):
                if identity == excluded_identity:
                    proposals.append(proposals.pop(idx))
                    break

        _identity, primary, others = proposals[0]
        return {"group": primary, "others": others}

    # ------------------------------------------------------------------
    # پیام‌های گاه‌به‌گاه یونا: opt-in/out هر کاربر
    # ------------------------------------------------------------------
    def get_yuna_proactive(self, user_id: int) -> bool:
        """روشن بودن پیام‌های گاه‌به‌گاه برای کاربر (پیش‌فرض: روشن)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT yuna_proactive FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None or row[0] is None:
            return True
        return bool(row[0])

    def set_yuna_proactive(self, user_id: int, enabled: bool) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO users (user_id, yuna_proactive)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    yuna_proactive = excluded.yuna_proactive,
                    last_activity = CURRENT_TIMESTAMP
                """,
                (user_id, 1 if enabled else 0),
            )

    # ------------------------------------------------------------------
    # فاز ۴: کلید کلی اعلان قسمت جدید + آخرین دانلود (ادامه بده هوشمند)
    # ------------------------------------------------------------------
    def get_ongoing_notifications(self, user_id: int) -> bool:
        """روشن بودن اعلان قسمت جدید برای کاربر (پیش‌فرض: روشن)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT ongoing_notifications FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None or row[0] is None:
            return True
        return bool(row[0])

    def set_ongoing_notifications(self, user_id: int, enabled: bool) -> None:
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO users (user_id, ongoing_notifications)
                VALUES (?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    ongoing_notifications = excluded.ongoing_notifications,
                    last_activity = CURRENT_TIMESTAMP
                """,
                (user_id, 1 if enabled else 0),
            )

    def get_last_download(self, user_id: int) -> Optional[Dict[str, Any]]:
        """آخرین دانلود کاربر (برای «▶️ قسمت بعد» هوشمند)."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    u.anime_name,
                    COALESCE(u.anime_type, '') AS anime_type,
                    COALESCE(u.season_num, '') AS season_num,
                    COALESCE(u.part_num, '') AS part_num,
                    u.quality,
                    u.episode_range,
                    u.ongoing_anime_id
                FROM downloads d
                JOIN uploads u ON u.session_id = d.session_id
                WHERE d.user_id = ?
                ORDER BY d.id DESC
                LIMIT 1
                """,
                (int(user_id),),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # فاز ۵: آمار بازی حدس انیمه در حافظه‌ی کاربر (ستون‌های users)
    # ------------------------------------------------------------------
    def get_user_game_stats(self, user_id: int) -> Dict[str, int]:
        """{'score', 'streak', 'best'} — پیش‌فرض همه صفر."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(guess_score, 0), "
                "COALESCE(guess_streak, 0), "
                "COALESCE(guess_best, 0) "
                "FROM users WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
        if not row:
            return {"score": 0, "streak": 0, "best": 0}
        return {
            "score": int(row[0] or 0),
            "streak": int(row[1] or 0),
            "best": int(row[2] or 0),
        }

    def record_game_result(
        self, user_id: int, correct: bool
    ) -> Dict[str, int]:
        """ثبت نتیجهٔ یک دست بازی: درست ⇒ امتیاز+۱ و زنجیره+۱ (و رکورد)؛
        غلط ⇒ زنجیره صفر. خروجی آمار تازه."""
        stats = self.get_user_game_stats(user_id)
        if correct:
            stats["score"] += 1
            stats["streak"] += 1
            stats["best"] = max(stats["best"], stats["streak"])
        else:
            stats["streak"] = 0
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO users (user_id, guess_score, guess_streak, guess_best)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    guess_score = excluded.guess_score,
                    guess_streak = excluded.guess_streak,
                    guess_best = excluded.guess_best,
                    last_activity = CURRENT_TIMESTAMP
                """,
                (
                    int(user_id),
                    stats["score"],
                    stats["streak"],
                    stats["best"],
                ),
            )
        return stats

    # ------------------------------------------------------------------
    # فاز ۵: آمار شخصی کاربر («📊 آمار من»)
    # ------------------------------------------------------------------
    def get_user_stats(self, user_id: int) -> Dict[str, Any]:
        """تعداد دانلود (کل و این ماه UTC)، پرتکرارترین انیمه، روزهای فعال."""
        uid = int(user_id)
        with self.connect() as connection:
            total = connection.execute(
                "SELECT COUNT(*) FROM downloads WHERE user_id = ?", (uid,)
            ).fetchone()[0]
            month = connection.execute(
                """
                SELECT COUNT(*) FROM downloads
                WHERE user_id = ?
                  AND downloaded_at >= datetime('now', 'start of month')
                """,
                (uid,),
            ).fetchone()[0]
            active_days = connection.execute(
                """
                SELECT COUNT(DISTINCT date(downloaded_at))
                FROM downloads WHERE user_id = ?
                """,
                (uid,),
            ).fetchone()[0]
            top = connection.execute(
                """
                SELECT u.anime_name,
                       COALESCE(u.season_num, '') AS season_num,
                       COUNT(d.id) AS cnt
                FROM downloads d
                JOIN uploads u ON u.session_id = d.session_id
                WHERE d.user_id = ?
                GROUP BY u.anime_name, u.season_num
                ORDER BY cnt DESC, MAX(d.id) DESC
                LIMIT 1
                """,
                (uid,),
            ).fetchone()
            favorites = connection.execute(
                "SELECT COUNT(*) FROM user_favorites WHERE user_id = ?",
                (uid,),
            ).fetchone()[0]
            requests = connection.execute(
                "SELECT COUNT(*) FROM anime_requests WHERE user_id = ?",
                (uid,),
            ).fetchone()[0]
            # ۲.۰.۳: رکورد دانلود در یک روز + تعداد انیمه‌های یکتا
            record = connection.execute(
                """
                SELECT date(downloaded_at) AS day, COUNT(*) AS cnt
                FROM downloads WHERE user_id = ?
                GROUP BY date(downloaded_at)
                ORDER BY cnt DESC, day ASC
                LIMIT 1
                """,
                (uid,),
            ).fetchone()
            unique_animes = connection.execute(
                """
                SELECT COUNT(DISTINCT u.anime_name)
                FROM downloads d
                JOIN uploads u ON u.session_id = d.session_id
                WHERE d.user_id = ?
                """,
                (uid,),
            ).fetchone()[0]
            # ۲.۰.۳: اولین حضور (سالگرد) + فصل‌های درحال پخش دنبال‌شده
            # (فقط وقتی اعلان قسمت جدید برایشان روشن است)
            user_row = connection.execute(
                "SELECT first_seen, COALESCE(guess_score, 0) AS score "
                "FROM users WHERE user_id = ?",
                (uid,),
            ).fetchone()
            watching = connection.execute(
                """
                SELECT COUNT(*)
                FROM ongoing_subscriptions s
                JOIN ongoing_animes o ON o.id = s.ongoing_id
                JOIN users u ON u.user_id = s.user_id
                WHERE s.user_id = ?
                  AND COALESCE(u.ongoing_notifications, 1) = 1
                  AND COALESCE(o.status, 'active') = 'active'
                """,
                (uid,),
            ).fetchone()[0]
            # ۲.۰.۳: رتبه بین کاربرها (بر اساس کل دانلود) و رتبهٔ بازی
            download_rank = connection.execute(
                """
                SELECT 1 + COUNT(*) FROM (
                    SELECT user_id FROM downloads
                    GROUP BY user_id
                    HAVING COUNT(*) > ?
                )
                """,
                (int(total or 0),),
            ).fetchone()[0]
            downloaders_total = connection.execute(
                "SELECT COUNT(DISTINCT user_id) FROM downloads"
            ).fetchone()[0]
            my_score = int(user_row["score"] or 0) if user_row else 0
            game_rank = connection.execute(
                "SELECT 1 + COUNT(*) FROM users WHERE COALESCE(guess_score, 0) > ?",
                (my_score,),
            ).fetchone()[0]
            players_total = connection.execute(
                "SELECT COUNT(*) FROM users WHERE COALESCE(guess_score, 0) > 0"
            ).fetchone()[0]
        return {
            "total_downloads": int(total or 0),
            "month_downloads": int(month or 0),
            "active_days": int(active_days or 0),
            "top_anime": (
                {
                    "anime_name": top["anime_name"],
                    "season_num": top["season_num"] or "",
                    "count": int(top["cnt"] or 0),
                }
                if top
                else None
            ),
            "favorites_count": int(favorites or 0),
            "requests_count": int(requests or 0),
            # ۲.۰.۳ (درخواست مالک برای صفحهٔ «آمار من»)
            "record_day": (
                {"date": record["day"], "count": int(record["cnt"] or 0)}
                if record
                else None
            ),
            "unique_animes": int(unique_animes or 0),
            "joined_at": (user_row["first_seen"] if user_row else None),
            "watching_count": int(watching or 0),
            "download_rank": {
                "rank": int(download_rank or 1),
                "total": int(downloaders_total or 0),
            },
            "game_rank": {
                "rank": int(game_rank or 1),
                "total": int(players_total or 0),
            },
        }

    # ------------------------------------------------------------------
    # پیام‌های گاه‌به‌گاه (فاز ب۵): لاگ ارسال + نامزدهای واجد شرایط
    # ------------------------------------------------------------------
    def record_yuna_proactive(
        self, user_id: int, kind: str = "tip", ref_id: Optional[str] = None
    ) -> None:
        """ثبت ارسال پیام گاه‌به‌گاه (برای فاصله‌ی حداقل و سقف روزانه).

        فاز ۲: برای kind='featured'، ref_id شناسهٔ پک است تا همان پک
        دوباره به همان کاربر پیشنهاد نشود."""
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO yuna_proactive_log (user_id, kind, ref_id)
                VALUES (?, ?, ?)
                """,
                (
                    user_id,
                    str(kind or "tip")[:32],
                    str(ref_id)[:64] if ref_id is not None else None,
                ),
            )

    def count_yuna_proactive_today(self) -> int:
        """تعداد پیام گاه‌به‌گاهِ ارسال‌شده در روز جاری (UTC)."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) FROM yuna_proactive_log
                WHERE date(sent_at) = date('now')
                """
            ).fetchone()
        return int(row[0] or 0) if row else 0

    def get_anniversary_users(self) -> List[Dict[str, Any]]:
        """۲.۰.۳: کاربرانی که امروز سالگرد اولین حضورشان در ربات است
        (ماه‌روزِ `first_seen` = امروز، نه سالِ ورود) و امسال هنوز
        پیام سالگرد نگرفته‌اند. خروجی: user_id + first_seen."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT user_id, first_seen
                FROM users
                WHERE first_seen IS NOT NULL
                  AND date(first_seen) < date('now')
                  AND strftime('%m-%d', first_seen) = strftime('%m-%d', 'now')
                  AND NOT EXISTS (
                        SELECT 1 FROM yuna_proactive_log p
                        WHERE p.user_id = users.user_id
                          AND p.kind = 'anniversary'
                          AND date(p.sent_at) >= date('now', 'start of year')
                  )
                ORDER BY user_id ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def get_proactive_candidates(
        self,
        limit: int,
        interval_days: int = 10,
        active_days: int = 60,
    ) -> List[Dict[str, Any]]:
        """کاربران واجد شرایط پیام گاه‌به‌گاه، به‌صورت تصادفی.

        شرایط: پیام گاه‌به‌گاه برایشان روشن، در `active_days` روز اخیر
        فعال بوده‌اند، و از آخرین پیام گاه‌به‌گاهشان دست‌کم
        `interval_days` روز گذشته (یا هرگز پیامی نگرفته‌اند).
        """
        if limit <= 0:
            return []
        interval_days = max(1, int(interval_days or 10))
        active_days = max(1, int(active_days or 60))
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT u.user_id, u.username
                FROM users u
                WHERE COALESCE(u.yuna_proactive, 1) = 1
                  AND datetime(u.last_activity) >= datetime('now', ?)
                  AND NOT EXISTS (
                        SELECT 1 FROM yuna_proactive_log p
                        WHERE p.user_id = u.user_id
                          AND datetime(p.sent_at) >= datetime('now', ?)
                  )
                ORDER BY RANDOM()
                LIMIT ?
                """,
                (f"-{active_days} days", f"-{interval_days} days", int(limit)),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # معرفی پنل بعد از اولین دانلود (فاز ب۵)
    # ------------------------------------------------------------------
    def claim_yuna_intro(self, user_id: int) -> bool:
        """ادعای اتمیک «معرفی پنل هنوز ارسال نشده»؛ True فقط یک‌بار.

        اگر کاربر هنوز ردیفی ندارد (تماس اولش همین دانلود بوده)، ردیف
        با مقدار ۱ ساخته و claim موفق حساب می‌شود.
        """
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE users SET yuna_intro_sent = 1
                WHERE user_id = ? AND COALESCE(yuna_intro_sent, 0) = 0
                """,
                (user_id,),
            )
            if cursor.rowcount > 0:
                return True
            row = connection.execute(
                "SELECT yuna_intro_sent FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            if row is None:
                connection.execute(
                    """
                    INSERT INTO users (user_id, yuna_intro_sent)
                    VALUES (?, 1)
                    """,
                    (user_id,),
                )
                return True
        return False

    def release_yuna_intro(self, user_id: int) -> None:
        """برگرداندن ادعای معرفی (ارسال ناموفق ماند؛ دانلود بعدی تلاش می‌کند)."""
        with self.connect() as connection:
            connection.execute(
                "UPDATE users SET yuna_intro_sent = 0 WHERE user_id = ?",
                (user_id,),
            )

    def get_yuna_intro_sent(self, user_id: int) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT yuna_intro_sent FROM users WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        return bool(row and row[0])

    # ------------------------------------------------------------------
    # رأی علاقه‌مندی لایت ناول یونا (۲.۰.۸)
    # ------------------------------------------------------------------
    def set_light_novel_vote(self, user_id: int, choice: str) -> bool:
        """ثبت/تغییر رأی کاربر؛ انتخاب نامعتبر رد می‌شود."""
        if choice not in LIGHT_NOVEL_CHOICES:
            return False
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO light_novel_votes (user_id, choice, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(user_id) DO UPDATE SET
                    choice = excluded.choice,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (int(user_id), choice),
            )
        return True

    def get_light_novel_vote(self, user_id: int) -> Optional[str]:
        """رأی فعلی کاربر یا None اگر هنوز رأی نداده."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT choice FROM light_novel_votes WHERE user_id = ?",
                (int(user_id),),
            ).fetchone()
        return row[0] if row else None

    def get_light_novel_vote_counts(self) -> Dict[str, int]:
        """شمارش رأی‌ها برای همهٔ انتخاب‌ها (صفر برای بی‌رأی‌ها)."""
        counts: Dict[str, int] = {choice: 0 for choice in LIGHT_NOVEL_CHOICES}
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT choice, COUNT(*) AS n FROM light_novel_votes
                GROUP BY choice
                """
            ).fetchall()
        for row in rows:
            if row[0] in counts:
                counts[row[0]] = int(row[1])
        return counts
