"""پنل یونا: تاریخچه‌ی کاربر، علاقه‌مندی‌ها، انتخاب تصادفی و پیام گاه‌به‌گاه.

جدول‌های این بخش در core.py ساخته می‌شوند؛ این میکس‌این فقط
کوئری‌های پنل یونا را نگه می‌دارد تا فایل‌های موجود دست‌نخورده بمانند.
"""

import logging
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
        """ثبت تیکت؛ خروجی ("created"|"open_exists"|"invalid", row|None).

        هر کاربر فقط یک تیکتِ باز می‌تواند داشته باشد؛ بعد از پاسخ
        ادمین، پیام بعدی تیکت تازه‌ای می‌شود (مدل طراحی ۴.۴).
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
            row = connection.execute(
                "SELECT * FROM support_tickets WHERE id = ?",
                (cursor.lastrowid,),
            ).fetchone()
        return "created", dict(row) if row else None

    def get_support_ticket(self, ticket_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM support_tickets WHERE id = ?", (ticket_id,)
            ).fetchone()
        return dict(row) if row else None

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

    def answer_support_ticket(
        self,
        ticket_id: int,
        reply_text: str,
        admin_id: Optional[int] = None,
        admin_name: Optional[str] = None,
    ) -> bool:
        """ثبت پاسخ فقط روی تیکتِ باز؛ نام ادمین همراه پاسخ ذخیره می‌شود."""
        clean = str(reply_text or "").strip()[:2000]
        if not clean:
            return False
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE support_tickets
                SET status = ?,
                    reply_text = ?,
                    replied_by = ?,
                    replied_by_name = ?,
                    replied_at = CURRENT_TIMESTAMP
                WHERE id = ? AND status = ?
                """,
                (SUPPORT_ANSWERED, clean, admin_id, admin_name,
                 ticket_id, SUPPORT_OPEN),
            )
        return cursor.rowcount > 0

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

    def get_random_anime_suggestion(
        self,
        exclude_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """یک انیمه‌ی تصادفی از آرشیو + گروه «اول» آن و بقیه‌ی آثارش.

        خروجی: {"group": گروه پیشنهادی (فصل اول)، "others": [بقیه‌ی گروه‌ها]}
        یا None اگر انیمه‌ی واجد شرایطی نباشد.

        قاعده‌ی سینمایی (درخواست مالک): یک سینمایی فقط وقتی می‌تواند
        پیشنهادِ قابل‌ارسال باشد که آن انیمه هیچ اثر فصلی/سریالی
        نداشته باشد و به آن اسم فقط یک سینمایی وجود داشته باشد
        (انیمه‌ی تک‌سینمایی). سینماییِ انیمه‌ی فصلی یا سینمایی‌های
        چندتاییِ بی‌فصل، پیشنهاد اصلی نمی‌شوند و آن انیمه از غافلگیری
        کنار گذاشته می‌شود؛ در انیمه‌ی فصلی، سینمایی‌ها فقط در لیست
        متنیِ آثار دیگر می‌آیند.

        انیمه‌ای که exclude_name باشد (آخرین پیشنهاد) انتخاب نمی‌شود
        مگر انیمه‌ی واجد شرایط دیگری نباشد.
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
            # همه‌ی نام‌های فعال به‌صورت تصادفی؛ انیمه‌ی قبلی (exclude)
            # آخر می‌آید تا فقط اگر گزینه‌ی دیگری نبود دوباره انتخاب شود.
            rows = connection.execute(
                f"""
                SELECT gl.anime_name
                FROM group_links gl
                WHERE COALESCE(gl.status, 'active') = 'active'
                  {active_exists}
                GROUP BY gl.anime_name
                ORDER BY RANDOM()
                """
            ).fetchall()
            candidate_names = [row[0] for row in rows]
            if exclude_name and exclude_name in candidate_names:
                candidate_names.remove(exclude_name)
                candidate_names.append(exclude_name)

            for name in candidate_names:
                group_rows = connection.execute(
                    f"""
                    SELECT
                        gl.share_code,
                        gl.anime_name,
                        gl.season_num,
                        gl.part_num,
                        gl.anime_type
                    FROM group_links gl
                    WHERE gl.anime_name = ?
                      AND COALESCE(gl.status, 'active') = 'active'
                        {active_exists}
                    """,
                    (name,),
                ).fetchall()

                # کدهای تکراریِ یک گروه (چند share_code برای یک کلید)
                # در لیست آثار یکی حساب می‌شوند.
                seen_keys = set()
                groups: List[Dict[str, Any]] = []
                for row in group_rows:
                    group = dict(row)
                    key = (
                        group.get("season_num") or "",
                        group.get("part_num") or "",
                        group.get("anime_type") or "",
                    )
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    groups.append(group)
                if not groups:
                    continue
                groups.sort(key=self._surprise_sort_key)

                non_cinema = [
                    g for g in groups if (g.get("anime_type") or "") != "سینمایی"
                ]
                cinemas = [
                    g for g in groups if (g.get("anime_type") or "") == "سینمایی"
                ]
                if non_cinema:
                    # انیمه‌ی فصلی/سریالی: فصل اول پیشنهاد می‌شود و
                    # سینمایی‌هایش فقط متنی در آثار دیگر می‌مانند.
                    primary = non_cinema[0]
                elif len(cinemas) == 1:
                    # انیمه‌ی تک‌سینماییِ بی‌فصل: همان سینمایی پیشنهاد می‌شود.
                    primary = cinemas[0]
                else:
                    # چند سینماییِ بی‌فصل: طبق قاعده‌ی مالک پیشنهاد نمی‌شود.
                    continue

                others = [g for g in groups if g is not primary]
                return {"group": primary, "others": others}

        return None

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
