"""پنل یونا: تاریخچه‌ی کاربر، علاقه‌مندی‌ها، انتخاب تصادفی و پیام گاه‌به‌گاه.

جدول‌های این بخش در core.py ساخته می‌شوند؛ این میکس‌این فقط
کوئری‌های پنل یونا را نگه می‌دارد تا فایل‌های موجود دست‌نخورده بمانند.
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_FAVORITES = 25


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
        یا None اگر انیمه‌ی فعالی نباشد. انیمه‌ای که exclude_name باشد
        (آخرین پیشنهاد) انتخاب نمی‌شود مگر تنها انیمه‌ی آرشیو باشد.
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
            def _pick_name(exclude: Optional[str]) -> Optional[str]:
                sql = f"""
                    SELECT gl.anime_name
                    FROM group_links gl
                    WHERE COALESCE(gl.status, 'active') = 'active'
                      {active_exists}
                """
                params: List[Any] = []
                if exclude:
                    sql += " AND gl.anime_name != ?"
                    params.append(exclude)
                sql += " GROUP BY gl.anime_name ORDER BY RANDOM() LIMIT 1"
                row = connection.execute(sql, params).fetchone()
                return row[0] if row else None

            name = _pick_name(exclude_name) or _pick_name(None)
            if not name:
                return None

            rows = connection.execute(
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

        groups = [dict(row) for row in rows]
        if not groups:
            return None
        groups.sort(key=self._surprise_sort_key)
        return {"group": groups[0], "others": groups[1:]}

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
