"""R26: لینک گروه (فصل/پارت/سینمایی/OVA) + کوئری‌های پنل کاربر.

هر گروه یک `share_code` پایدار دارد که در لینک `?start=s_<code>` استفاده
می‌شود. حذف یا غیرفعال‌شدن لینک‌های کیفیت روی این کد اثری ندارد.
"""

import logging
import secrets
import sqlite3
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# پیشوند کد لینک گروه — session_idهای فعلی UUID هستند و هیچ‌وقت با s_
# شروع نمی‌شوند، پس تفکیک در /start بدون کوئری اضافه ممکن است.
GROUP_CODE_PREFIX = "s_"
_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"
_CODE_LEN = 8


def _count_ranges(joined) -> int:
    """R35: مجموع تعداد آیدی‌های پیام در فهرست بازه‌ها («1-12|13-24»).

    هر آیدی = یک فایل. ورودی `GROUP_CONCAT` است با جداکنندهٔ «|».
    """
    from ..utils import parse_id_list

    total = 0
    for part in str(joined or "").split("|"):
        total += len(parse_id_list(part.strip()) or [])
    return total


class GroupLinkMixin:

    # ------------------------------------------------------------------
    # ساخت / خواندن کد
    # ------------------------------------------------------------------
    @staticmethod
    def _group_key(
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        anime_type: Optional[str],
    ) -> tuple:
        return (
            anime_name or "",
            (season_num or "").strip(),
            (part_num or "").strip(),
            (anime_type or "").strip(),
        )

    @staticmethod
    def _new_code() -> str:
        body = "".join(secrets.choice(_ALPHABET) for _ in range(_CODE_LEN))
        return GROUP_CODE_PREFIX + body

    def get_or_create_group_link(
        self,
        anime_name: str,
        season_num: Optional[str] = None,
        part_num: Optional[str] = None,
        anime_type: Optional[str] = None,
    ) -> Dict[str, Any]:
        """کد گروه را برمی‌گرداند؛ اگر نبود می‌سازد (idempotent).

        R53: اگر کلید دقیق نبود ولی ردیف «یتیم» هم‌نام/هم‌فصل وجود
        داشت (مثلاً پارتِ گروه بعد از آپلود عوض شده)، **همان ردیف با
        همان کد** به کلید جدید منتقل می‌شود — لینک فصل هرگز عوض نمی‌شود.
        خروجی: {"share_code", "status", "created": bool}
        """
        key = self._group_key(anime_name, season_num, part_num, anime_type)

        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT share_code, status,
                       COALESCE(panel_split, 0) AS panel_split
                FROM group_links
                WHERE anime_name = ?
                  AND season_num = ?
                  AND part_num = ?
                  AND anime_type = ?
                ORDER BY id
                LIMIT 1
                """,
                key,
            ).fetchone()

            if row:
                return {
                    "share_code": row["share_code"],
                    "status": row["status"],
                    "panel_split": bool(row["panel_split"]),
                    "created": False,
                }

            # R53: ردیف یتیمِ هم‌نام/هم‌فصل (پارت/نوع قدیمی) را درجا
            # به همین کلید منتقل کن — کد حفظ می‌شود.
            adopted = self._adopt_stale_group_link(connection, key)
            if adopted:
                return {
                    "share_code": adopted["share_code"],
                    "status": adopted["status"],
                    "panel_split": bool(adopted.get("panel_split")),
                    "created": False,
                }

            # ساخت کد یکتا (تصادم تقریباً محال است، ولی محافظت داریم)
            for _ in range(10):
                code = self._new_code()
                try:
                    connection.execute(
                        """
                        INSERT INTO group_links (
                            anime_name, season_num, part_num,
                            anime_type, share_code
                        )
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (*key, code),
                    )
                    return {
                        "share_code": code,
                        "status": "active",
                        "panel_split": False,
                        "created": True,
                    }
                except sqlite3.IntegrityError:
                    exists = connection.execute(
                        "SELECT share_code, "
                        "COALESCE(panel_split, 0) AS panel_split "
                        "FROM group_links "
                        "WHERE anime_name = ? AND season_num = ? "
                        "AND part_num = ? AND anime_type = ?",
                        key,
                    ).fetchone()
                    if exists:  # درخواست هم‌زمان
                        return {
                            "share_code": exists["share_code"],
                            "status": "active",
                            "panel_split": bool(exists["panel_split"]),
                            "created": False,
                        }
                    continue

            raise sqlite3.IntegrityError(
                "ساخت کد یکتا برای لینک گروه ممکن نشد"
            )

    @staticmethod
    def _key_has_uploads(connection, key: tuple) -> bool:
        row = connection.execute(
            """
            SELECT 1 FROM uploads
            WHERE anime_name = ?
              AND COALESCE(season_num, '') = ?
              AND COALESCE(part_num, '') = ?
            LIMIT 1
            """,
            (key[0], key[1], key[2]),
        ).fetchone()
        return row is not None

    def _adopt_stale_group_link(
        self, connection, key: tuple
    ) -> Optional[Dict[str, Any]]:
        """R53: ردیف لینکِ یتیمِ هم‌نام/هم‌فصل را به کلید جدید می‌برد.

        «یتیم» = کلیدش (نام، فصل، پارت) دیگر در uploads نیست. فقط وقتی
        برمی‌گرداند که **دقیقاً یک** ردیف یتیمِ هم‌نام/هم‌فصل وجود داشته
        باشد تا هرگز لینکِ فصل دیگری جابه‌جا نشود.
        """
        rows = connection.execute(
            """
            SELECT id, share_code, status, season_num, part_num, anime_type,
                   COALESCE(panel_split, 0) AS panel_split
            FROM group_links
            WHERE anime_name = ?
              AND season_num = ?
            ORDER BY id
            """,
            (key[0], key[1]),
        ).fetchall()

        stale = [
            row for row in rows
            if (row["part_num"] or "") != (key[2] or "")
            and not self._key_has_uploads(
                connection,
                (key[0], key[1], row["part_num"] or ""),
            )
        ]
        if len(stale) != 1:
            return None

        target = stale[0]
        connection.execute(
            """
            UPDATE group_links
            SET season_num = ?, part_num = ?, anime_type = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (key[1], key[2], key[3], target["id"]),
        )
        logger.info(
            "R53: لینک فصل %s با کلید به‌روز (فصل/پارت) هم‌گام شد.",
            target["share_code"],
        )
        return {
            "share_code": target["share_code"],
            "status": target["status"],
            "panel_split": bool(target["panel_split"]),
        }

    def rekey_group_links(
        self,
        old_key: tuple,
        new_key: tuple,
    ) -> int:
        """R53: جابه‌جایی کلیدِ لینک(های) فصل با **حفظ share_code**.

        وقتی فصل/پارت/نامِ لینک‌ها ویرایش می‌شود و کلید قدیمی از uploads
        خالی می‌شود، ردیف‌های group_links آن کلید به کلید جدید منتقل
        می‌شوند؛ اگر کلید جدید از قبل کد داشته باشد، ردیف قدیمی هم به
        همان کلید می‌چسبد (هر دو کد زنده می‌مانند — هیچ لینکی نمی‌میرد).
        خروجی: تعداد ردیف‌های جابه‌جاشده.
        """
        old_key = self._group_key(*old_key)
        new_key = self._group_key(*new_key)
        if old_key == new_key:
            return 0

        moved = 0
        with self.connect() as connection:
            # اگر هنوز لینکی با کلید قدیمی در uploads هست، گروه قدیمی
            # زنده است و نباید دست بخورد.
            if self._key_has_uploads(connection, old_key):
                return 0

            rows = connection.execute(
                """
                SELECT id FROM group_links
                WHERE anime_name = ?
                  AND season_num = ?
                  AND part_num = ?
                  AND anime_type = ?
                """,
                old_key,
            ).fetchall()
            for row in rows:
                connection.execute(
                    """
                    UPDATE group_links
                    SET anime_name = ?, season_num = ?, part_num = ?,
                        anime_type = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (*new_key, row["id"]),
                )
                moved += 1

        if moved:
            logger.info(
                "R53: کلید %s لینک فصل به‌روز شد (کدها حفظ شدند).",
                moved,
            )
        return moved

    def get_group_link(self, share_code: str) -> Optional[Dict[str, Any]]:
        code = (share_code or "").strip()
        if not code.startswith(GROUP_CODE_PREFIX):
            return None

        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    anime_name,
                    season_num,
                    part_num,
                    anime_type,
                    share_code,
                    status,
                    COALESCE(panel_split, 0) AS panel_split
                FROM group_links
                WHERE share_code = ?
                """,
                (code,),
            ).fetchone()

        return dict(row) if row else None

    def set_group_link_status(self, share_code: str, active: bool) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE group_links
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE share_code = ?
                """,
                ("active" if active else "inactive", (share_code or "").strip()),
            )
            return cursor.rowcount > 0

    def rename_group_season_part(
        self,
        anime_name: str,
        old_season: Optional[str],
        old_part: Optional[str],
        new_season: Optional[str] = None,
        new_part: Optional[str] = None,
    ) -> Dict[str, Any]:
        """۱.۲۵: تغییر فصل/پارتِ کل گروه (همه لینک‌ها + کلیدهای وابسته).

        لینک‌های `uploads` با کلید قدیمی به کلید تازه منتقل می‌شوند و
        ردیف‌های وابسته به کلید گروه هم جابه‌جا می‌شوند تا چیزی گم
        نشود: ردیف `group_links` (کد لینک فصل ثابت می‌ماند؛ اگر کلید
        مقصد از قبل ردیف داشت، پرچم‌های خانوادگی/پنل‌تکی با OR به آن
        منتقل و ردیف قدیمی حذف می‌شود)، نام ظاهری فصل، خلاصهٔ فصل،
        اسم‌های جستجوی گروهی و ردیف‌های درحال‌پخشِ هم‌کلید.

        خروجی: {ok, reason: ''|'same'|'not_found', uploads,
        season_num, part_num} — مقادیر خروجی کلید تازه‌اند.
        """
        old_s = (old_season or "").strip()
        old_p = (old_part or "").strip()
        new_s = old_s if new_season is None else str(new_season).strip()
        new_p = old_p if new_part is None else str(new_part).strip()
        if old_s == "ندارد":
            old_s = ""
        if old_p == "ندارد":
            old_p = ""
        if new_p == "ندارد":
            new_p = ""
        base = {
            "season_num": new_s,
            "part_num": new_p,
            "uploads": 0,
        }
        if (new_s, new_p) == (old_s, old_p):
            return {**base, "ok": False, "reason": "same"}

        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE uploads
                SET season_num = ?, part_num = ?
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = ?
                    AND COALESCE(part_num, '') = ?
                """,
                (new_s, new_p, anime_name, old_s, old_p),
            )
            count = cursor.rowcount
            if not count:
                return {**base, "ok": False, "reason": "not_found"}

            # ردیف لینک فصل: کلیدش منتقل شود، کد اشتراک ثابت بماند
            old_rows = connection.execute(
                """
                SELECT * FROM group_links
                WHERE anime_name = ? AND season_num = ? AND part_num = ?
                """,
                (anime_name, old_s, old_p),
            ).fetchall()
            for row in old_rows:
                target = connection.execute(
                    """
                    SELECT id FROM group_links
                    WHERE anime_name = ? AND season_num = ?
                      AND part_num = ? AND anime_type = ?
                    ORDER BY id LIMIT 1
                    """,
                    (anime_name, new_s, new_p, row["anime_type"]),
                ).fetchone()
                if target and target["id"] != row["id"]:
                    connection.execute(
                        """
                        UPDATE group_links
                        SET is_family = MAX(COALESCE(is_family, 0), ?),
                            panel_split = MAX(COALESCE(panel_split, 0), ?),
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            int(row["is_family"] or 0),
                            int(row["panel_split"] or 0),
                            target["id"],
                        ),
                    )
                    connection.execute(
                        "DELETE FROM group_links WHERE id = ?", (row["id"],)
                    )
                elif not target:
                    connection.execute(
                        """
                        UPDATE group_links
                        SET season_num = ?, part_num = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (new_s, new_p, row["id"]),
                    )

            # نام ظاهری فصل و خلاصهٔ فصل (کلید یکتای نام+فصل+پارت)
            for table in ("anime_display_names", "season_summaries"):
                has_target = connection.execute(
                    f"""
                    SELECT 1 FROM {table}
                    WHERE anime_name = ? AND season_num = ? AND part_num = ?
                    LIMIT 1
                    """,
                    (anime_name, new_s, new_p),
                ).fetchone()
                if has_target:
                    connection.execute(
                        f"""
                        DELETE FROM {table}
                        WHERE anime_name = ? AND season_num = ?
                          AND part_num = ?
                        """,
                        (anime_name, old_s, old_p),
                    )
                else:
                    connection.execute(
                        f"""
                        UPDATE {table}
                        SET season_num = ?, part_num = ?
                        WHERE anime_name = ? AND season_num = ?
                          AND part_num = ?
                        """,
                        (new_s, new_p, anime_name, old_s, old_p),
                    )

            # اسم‌های جستجوی گروهی (با OR IGNORE تا برخورد یکتایی نترکد)
            connection.execute(
                """
                UPDATE OR IGNORE anime_extra_names
                SET season_num = ?, part_num = ?
                WHERE scope = 'group' AND anime_name = ?
                  AND season_num = ? AND part_num = ?
                """,
                (new_s, new_p, anime_name, old_s, old_p),
            )
            connection.execute(
                """
                DELETE FROM anime_extra_names
                WHERE scope = 'group' AND anime_name = ?
                  AND season_num = ? AND part_num = ?
                """,
                (anime_name, old_s, old_p),
            )

            # درحال‌پخش‌های هم‌کلید هم با گروه جابه‌جا شوند
            connection.execute(
                """
                UPDATE ongoing_animes
                SET season_num = ?, part_num = ?
                WHERE anime_name = ?
                  AND COALESCE(season_num, '') = ?
                  AND COALESCE(part_num, '') = ?
                """,
                (new_s, new_p, anime_name, old_s, old_p),
            )

            return {**base, "ok": True, "reason": "", "uploads": count}

    def group_panel_split_for(
        self,
        anime_name: str,
        season_num: Optional[str] = None,
        part_num: Optional[str] = None,
        anime_type: Optional[str] = None,
    ) -> bool:
        """فاز ۱ اصلاحیه: آیا پنل فصل این گروه «فقط نمایشی تکی» است؟
        بدون ساختن ردیف (فقط خواندن) — نبود ردیف یعنی خاموش."""
        key = self._group_key(anime_name, season_num, part_num, anime_type)
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(panel_split, 0) AS panel_split
                FROM group_links
                WHERE anime_name = ? AND season_num = ?
                  AND part_num = ? AND anime_type = ?
                ORDER BY id
                LIMIT 1
                """,
                key,
            ).fetchone()
        return bool(row and row["panel_split"])

    def set_group_panel_split(
        self,
        anime_name: str,
        season_num: Optional[str] = None,
        part_num: Optional[str] = None,
        anime_type: Optional[str] = None,
        split: bool = True,
    ) -> bool:
        """فاز ۱ اصلاحیه: روشن/خاموش‌کردن تکی‌بودن **نمایشی** پنل فصل.

        فقط پرچم `panel_split` روی ردیف لینک فصل عوض می‌شود؛ رکوردهای
        uploads (مدیریت فایل) دست نمی‌خورند. ردیف گروه اگر نبود ساخته
        می‌شود تا پرچم جایی برای نشستن داشته باشد (کد لینک فصل همان
        قبلی می‌ماند)."""
        info = self.get_or_create_group_link(
            anime_name, season_num, part_num, anime_type
        )
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE group_links
                SET panel_split = ?, updated_at = CURRENT_TIMESTAMP
                WHERE share_code = ?
                """,
                (1 if split else 0, info["share_code"]),
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # فاز ۵: پرچم «خانوادگی» روی گروه (بخش خانوادگی پنل یونا)
    # ------------------------------------------------------------------
    def group_is_family_for(
        self,
        anime_name: str,
        season_num: Optional[str] = None,
        part_num: Optional[str] = None,
        anime_type: Optional[str] = None,
    ) -> bool:
        """آیا این گروه «مناسب خانواده» علامت خورده؟ (فقط خواندن)."""
        key = self._group_key(anime_name, season_num, part_num, anime_type)
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(is_family, 0) AS is_family
                FROM group_links
                WHERE anime_name = ? AND season_num = ?
                  AND part_num = ? AND anime_type = ?
                ORDER BY id
                LIMIT 1
                """,
                key,
            ).fetchone()
        return bool(row and row["is_family"])

    def set_group_family(
        self,
        anime_name: str,
        season_num: Optional[str] = None,
        part_num: Optional[str] = None,
        anime_type: Optional[str] = None,
        family: bool = True,
    ) -> bool:
        """علامت‌زدن/برداشتن «خانوادگی» گروه (ردیف لینک فصل ساخته می‌شود)."""
        info = self.get_or_create_group_link(
            anime_name, season_num, part_num, anime_type
        )
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE group_links
                SET is_family = ?, updated_at = CURRENT_TIMESTAMP
                WHERE share_code = ?
                """,
                (1 if family else 0, info["share_code"]),
            )
            return cursor.rowcount > 0

    def list_family_groups(
        self, limit: int = 50, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """گروه‌های خانوادگی فعال برای پنل کاربر (به ترتیب اسم)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    id, anime_name,
                    COALESCE(season_num, '') AS season_num,
                    COALESCE(part_num, '') AS part_num,
                    COALESCE(anime_type, '') AS anime_type,
                    share_code,
                    COALESCE(status, 'active') AS status
                FROM group_links
                WHERE COALESCE(is_family, 0) = 1
                  AND COALESCE(status, 'active') = 'active'
                ORDER BY anime_name COLLATE NOCASE ASC,
                         season_num ASC, part_num ASC
                LIMIT ? OFFSET ?
                """,
                (int(limit), int(offset)),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_family_groups(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM group_links "
                "WHERE COALESCE(is_family, 0) = 1 "
                "AND COALESCE(status, 'active') = 'active'"
            ).fetchone()[0]

    def anime_is_family(self, anime_name: str) -> bool:
        """۲.۰.۳: آیا «کل این انیمه» خانوادگی علامت خورده؟

        یعنی دست‌کم یکی از گروه‌هایش (فصل/پارت/فیلم) پرچم خانوادگی
        دارد — مبنای وضعیت دکمهٔ سطح ۲ مدیریت.
        """
        try:
            groups = self.get_upload_groups(anime_name)
        except Exception:  # noqa: BLE001
            return False
        return any(
            self.group_is_family_for(
                anime_name,
                group.get("season_num") or "",
                group.get("part_num") or "",
                group.get("anime_type") or "",
            )
            for group in groups
        )

    def set_anime_family(self, anime_name: str, family: bool = True) -> int:
        """۲.۰.۳: همهٔ گروه‌های یک انیمه (همهٔ فصل‌ها/پارت‌ها/فیلم‌ها)
        را یک‌جا خانوادگی/غیرخانوادگی می‌کند. خروجی: تعداد گروه‌ها."""
        groups = self.get_upload_groups(anime_name)
        count = 0
        for group in groups:
            if self.set_group_family(
                anime_name,
                group.get("season_num") or "",
                group.get("part_num") or "",
                group.get("anime_type") or "",
                family,
            ):
                count += 1
        return count

    @staticmethod
    def _family_target_key(row: Dict[str, Any]) -> tuple:
        """کلید انتخاب گروه هدف در پنل کاربر: فصل ۱ اول، بعد بقیهٔ
        سریالی‌ها (عددی ↑)، سینمایی‌ها آخر (شماره فیلم ↑)."""
        cinema = 1 if (row.get("anime_type") or "") == "سینمایی" else 0
        season = str(row.get("season_num") or "")
        part = str(row.get("part_num") or "")
        season_key = (0, int(season)) if season.isdigit() else (1, 0)
        part_key = (0, int(part)) if part.isdigit() else (1, 0)
        return (cinema, season_key, part_key, season, part)

    def _family_merged_animes(self) -> List[Dict[str, Any]]:
        """۲.۰.۴: انیمه‌های خانوادگی ادغام‌شده بر اساس نام ظاهری مؤثر.

        گروه‌هایی (فصل/فیلم) که در مدیریت فایل‌ها زیر یک نام ظاهری
        می‌آیند — حتی با نام واقعی متفاوت، مثل فیلم
        «Spy x Family: Code: White» زیر «Spy x Family» — اینجا هم یک
        انیمه حساب می‌شوند. هر ورودی: display_name + names (نام‌های
        واقعی) + works (همهٔ گروه‌های خانوادگی، مرتب با کلید هدف) +
        share_code گروه هدف (فصل ۱؛ اگر فقط فیلم بود همان فیلم).
        """
        with self.connect() as connection:
            fam_rows = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT anime_name,
                           COALESCE(anime_type, '') AS anime_type,
                           COALESCE(season_num, '') AS season_num,
                           COALESCE(part_num, '') AS part_num,
                           share_code
                    FROM group_links
                    WHERE COALESCE(is_family, 0) = 1
                      AND COALESCE(status, 'active') = 'active'
                    """
                ).fetchall()
            ]
        if not fam_rows:
            return []
        # نگاشت (نام واقعی، فصل، پارت، نوع) ← نام ظاهری مؤثر سطح ۱
        display_of: Dict[tuple, str] = {}
        try:
            for group in self._display_name_rows():
                for member in group.get("members") or []:
                    display_of[
                        (
                            member.get("anime_name"),
                            member.get("season_num") or "",
                            member.get("part_num") or "",
                            member.get("anime_type") or "",
                        )
                    ] = group["display_name"]
        except Exception:  # noqa: BLE001 — فالبک: خود نام واقعی
            display_of = {}
        merged: Dict[str, Dict[str, Any]] = {}
        for row in fam_rows:
            key = (
                row["anime_name"],
                row.get("season_num") or "",
                row.get("part_num") or "",
                row.get("anime_type") or "",
            )
            display = display_of.get(key) or row["anime_name"]
            entry = merged.setdefault(
                display,
                {
                    "display_name": display,
                    "anime_name": display,
                    "names": [],
                    "works": [],
                },
            )
            if row["anime_name"] not in entry["names"]:
                entry["names"].append(row["anime_name"])
            entry["works"].append(row)
        result = []
        for display in sorted(merged, key=lambda d: str(d).lower()):
            entry = merged[display]
            entry["works"].sort(key=self._family_target_key)
            target = entry["works"][0]
            entry["share_code"] = target.get("share_code")
            entry["season_num"] = target.get("season_num") or ""
            entry["part_num"] = target.get("part_num") or ""
            entry["anime_type"] = target.get("anime_type") or ""
            entry["is_cinema"] = (
                1 if (target.get("anime_type") or "") == "سینمایی" else 0
            )
            result.append(entry)
        return result

    def list_family_animes(
        self, limit: int = 50, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """۲.۰.۳/۲.۰.۴: انیمه‌های خانوادگی — هر انیمه (بر اساس نام
        ظاهری) یک ردیف با `works` (آثار) و `share_code` گروه هدف.
        مبنای صفحهٔ «👨‍👩‍👧 خانوادگی» پنل کاربر."""
        merged = self._family_merged_animes()
        start = max(0, int(offset))
        return merged[start:start + max(0, int(limit))]

    def count_family_animes(self) -> int:
        """تعداد انیمه‌های یکتای خانوادگی بر اساس نام ظاهری (۲.۰.۴)."""
        return len(self._family_merged_animes())

    # ------------------------------------------------------------------
    # ۲.۰.۵: عکس اختصاصی پنل لینک فصل (برای کل انیمه — همهٔ فصل‌ها)
    # ------------------------------------------------------------------
    def set_group_panel_photo(
        self,
        anime_name: str,
        photo_file_id: Optional[str] = None,
        photo_chat_id: Optional[int] = None,
        photo_msg_id: Optional[int] = None,
    ) -> None:
        """ثبت/جایگزینی عکس پنل فصل انیمه. عکس کانالی بر file_id اولویت دارد."""
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO group_panel_photos
                    (anime_name, photo_file_id, photo_chat_id, photo_msg_id,
                     updated_at)
                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(anime_name) DO UPDATE SET
                    photo_file_id = excluded.photo_file_id,
                    photo_chat_id = excluded.photo_chat_id,
                    photo_msg_id = excluded.photo_msg_id,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (anime_name, photo_file_id, photo_chat_id, photo_msg_id),
            )

    def get_group_panel_photo(
        self, anime_name: str
    ) -> Optional[Dict[str, Any]]:
        """ردیف عکس پنل فصل انیمه یا None (یعنی بنر پیش‌فرض یونا)."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT anime_name, photo_file_id, photo_chat_id, photo_msg_id
                FROM group_panel_photos WHERE anime_name = ?
                """,
                (anime_name,),
            ).fetchone()
        return dict(row) if row else None

    def delete_group_panel_photo(self, anime_name: str) -> bool:
        """حذف عکس پنل فصل انیمه (بازگشت به بنر یونا)."""
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM group_panel_photos WHERE anime_name = ?",
                (anime_name,),
            )
            return cursor.rowcount > 0

    def count_group_links(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM group_links"
            ).fetchone()[0]

    def _sync_group_link_type(self) -> int:
        """R26-fix: نوعِ ثبت‌شده در group_links را با uploads هم‌راستا می‌کند.

        اگر یک گروه (نام+فصل+پارت) در uploads فقط یک نوع داشته باشد، همان
        نوع در ردیف لینک ثبت می‌شود؛ ردیف‌های تکراری (هم‌گروه با نوع متفاوت)
        حذف نمی‌شوند ولی کد فعالِ آن‌ها به همین گروه اشاره می‌کند.
        خروجی: تعداد ردیف‌های اصلاح‌شده.
        """
        fixed = 0
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    anime_name,
                    COALESCE(season_num, '') AS season_num,
                    COALESCE(part_num, '') AS part_num,
                    GROUP_CONCAT(DISTINCT COALESCE(anime_type, '')) AS types
                FROM uploads
                GROUP BY anime_name, COALESCE(season_num, ''),
                         COALESCE(part_num, '')
                """
            ).fetchall()

            for row in rows:
                types = [t for t in (row["types"] or "").split(",") if t]
                if len(types) != 1:
                    continue
                cursor = connection.execute(
                    """
                    UPDATE group_links
                    SET anime_type = ?, updated_at = CURRENT_TIMESTAMP
                    WHERE anime_name = ?
                      AND season_num = ?
                      AND part_num = ?
                      AND anime_type <> ?
                    """,
                    (
                        types[0],
                        row["anime_name"],
                        row["season_num"],
                        row["part_num"],
                        types[0],
                    ),
                )
                fixed += cursor.rowcount

        if fixed:
            logger.info("نوع %s ردیف لینک فصل با uploads هم‌راستا شد.", fixed)

        return fixed

    def _heal_orphan_group_links(self) -> int:
        """R26c/R53: ردیف‌های لینکِ بی‌صاحب را به گروه واقعی وصل می‌کند.

        «بی‌صاحب» = ردیفی که (نام، فصل، پارت) آن دیگر در `uploads` نیست
        (مثلاً پارت بعد از آپلود اضافه/عوض شده است). قواعد R53:
        ۱) اگر همان (نام، فصل) فقط **یک** واریانتِ پارت در uploads داشته
           باشد (مثلاً «بدون پارت» ⇒ «پارت 1») ⇒ ردیف با **حفظ کد** به
           همان واریانت می‌رود — حتی اگر انیمه چند فصل/پارت داشته باشد.
        ۲) وگرنه اگر کل انیمه فقط یک گروه داشته باشد ⇒ همان (رفتار قبلی).
        در برخورد با کد مقصد، ردیف یتیم هم به کلید مقصد می‌چسبد و **حذف
        نمی‌شود** (چند کد برای یک کلید مجاز است — R53).
        خروجی: تعداد ردیف‌های اصلاح‌شده.
        """
        changed = 0

        with self.connect() as connection:
            orphans = connection.execute(
                """
                SELECT id, anime_name, season_num, part_num, anime_type
                FROM group_links AS g
                WHERE NOT EXISTS (
                    SELECT 1 FROM uploads AS u
                    WHERE u.anime_name = g.anime_name
                      AND COALESCE(u.season_num, '') = g.season_num
                      AND COALESCE(u.part_num, '') = g.part_num
                )
                """
            ).fetchall()

            for row in orphans:
                # --- قانون ۱ (R53): همان فصل، تک‌واریانتِ پارت ---
                same_season = connection.execute(
                    """
                    SELECT COALESCE(part_num, '') AS part_num,
                           COALESCE(anime_type, '') AS anime_type
                    FROM uploads
                    WHERE anime_name = ?
                      AND COALESCE(season_num, '') = ?
                    GROUP BY 1, 2
                    """,
                    (row["anime_name"], row["season_num"]),
                ).fetchall()

                if len(same_season) == 1:
                    target = same_season[0]
                    connection.execute(
                        """
                        UPDATE group_links
                        SET part_num = ?, anime_type = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                        """,
                        (
                            target["part_num"],
                            target["anime_type"],
                            row["id"],
                        ),
                    )
                    changed += 1
                    continue

                # --- قانون ۲ (قبلی): کل انیمه فقط یک گروه دارد ---
                targets = connection.execute(
                    """
                    SELECT COALESCE(season_num, '') AS season_num,
                           COALESCE(part_num, '') AS part_num,
                           COALESCE(anime_type, '') AS anime_type
                    FROM uploads
                    WHERE anime_name = ?
                    GROUP BY 1, 2, 3
                    """,
                    (row["anime_name"],),
                ).fetchall()

                if len(targets) != 1:
                    continue

                target = targets[0]
                connection.execute(
                    """
                    UPDATE group_links
                    SET season_num = ?, part_num = ?, anime_type = ?,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = ?
                    """,
                    (
                        target["season_num"],
                        target["part_num"],
                        target["anime_type"],
                        row["id"],
                    ),
                )
                changed += 1

        if changed:
            logger.warning(
                "%s ردیف لینک فصل که با فصل/پارت واقعی هم‌خوان نبود اصلاح شد.",
                changed,
            )

        return changed

    def backfill_group_links(self) -> int:
        """R26: برای همهٔ گروه‌های موجود در uploads کد لینک می‌سازد.

        یک‌بار در استارت اجرا می‌شود؛ گروه‌های دارای کد دست‌نخورده می‌مانند.
        خروجی: تعداد کدهای تازه‌ساخته‌شده.
        """
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT
                    anime_name,
                    COALESCE(season_num, '') AS season_num,
                    COALESCE(part_num, '') AS part_num,
                    COALESCE(anime_type, '') AS anime_type
                FROM uploads
                """
            ).fetchall()

        self._sync_group_link_type()
        self._heal_orphan_group_links()

        created = 0
        for row in rows:
            if not row["anime_name"]:
                continue
            result = self.get_or_create_group_link(
                row["anime_name"],
                row["season_num"],
                row["part_num"],
                row["anime_type"],
            )
            if result["created"]:
                created += 1

        if created:
            logger.info("%s لینک فصل/پارت ساخته شد.", created)

        return created

    # ------------------------------------------------------------------
    # دادهٔ پنل کاربر
    # ------------------------------------------------------------------
    def _resolve_scope(self, group: Dict[str, Any]) -> Dict[str, Any]:
        """R26c/R53: اگر (نام، فصل، پارت) این ردیف در uploads چیزی نداشت،
        نزدیک‌ترین گروهِ امن را برمی‌گرداند.

        R53 — اولویت با **همان فصل** است: اگر این (نام، فصل) فقط یک
        واریانتِ پارت در uploads داشته باشد (مثلاً پارت بعد از ساخت لینک
        اضافه شده باشد) همان انتخاب می‌شود — حتی اگر انیمه چند فصل/پارت
        داشته باشد. وگرنه مثل قبل: فقط وقتی کل انیمه دقیقاً یک گروه دارد.
        """
        name = group.get("anime_name") or ""
        season = group.get("season_num") or ""
        part = group.get("part_num") or ""

        with self.connect() as connection:
            count = connection.execute(
                """
                SELECT COUNT(*) FROM uploads
                WHERE anime_name = ?
                  AND COALESCE(season_num, '') = ?
                  AND COALESCE(part_num, '') = ?
                """,
                (name, season, part),
            ).fetchone()[0]

            if count:
                return group

            # R53: همان فصل، تک‌واریانتِ پارت (مثلاً «پارت ندارد» ⇒ «پارت 1»)
            same_season = connection.execute(
                """
                SELECT
                    COALESCE(part_num, '') AS part_num,
                    COALESCE(anime_type, '') AS anime_type
                FROM uploads
                WHERE anime_name = ?
                  AND COALESCE(season_num, '') = ?
                GROUP BY 1, 2
                """,
                (name, season),
            ).fetchall()

            if len(same_season) == 1:
                fixed = dict(group)
                fixed["part_num"] = same_season[0]["part_num"]
                if same_season[0]["anime_type"]:
                    fixed["anime_type"] = same_season[0]["anime_type"]
                logger.warning(
                    "لینک فصل %s: پارت %r در uploads نبود؛ همان فصل با "
                    "پارت %r نشان داده شد (اطلاعات به‌روز شد).",
                    group.get("share_code"),
                    part,
                    fixed["part_num"],
                )
                return fixed

            rows = connection.execute(
                """
                SELECT
                    COALESCE(season_num, '') AS season_num,
                    COALESCE(part_num, '') AS part_num
                FROM uploads
                WHERE anime_name = ?
                GROUP BY 1, 2
                """,
                (name,),
            ).fetchall()

        if len(rows) != 1:
            return group

        fixed = dict(group)
        fixed["season_num"] = rows[0]["season_num"]
        fixed["part_num"] = rows[0]["part_num"]
        logger.warning(
            "لینک فصل %s: فصل/پارت %r/%r در uploads نبود؛ به %r/%r هدایت شد.",
            group.get("share_code"),
            season,
            part,
            fixed["season_num"],
            fixed["part_num"],
        )
        return fixed

    def get_group_qualities(self, group: Dict[str, Any]) -> List[Dict[str, Any]]:
        """کیفیت‌های موجود یک گروه با تعداد قسمت و لینک فعال."""
        group = self._resolve_scope(group)

        # R26-fix: فقط نام+فصل+پارت معیار است؛ `anime_type` فقط تعیین‌کنندهٔ
        # «سینمایی بودن» (برای برچسب) است، نه فیلتر سخت — ردیف group_links
        # ممکن است از مسیری با نوع خالی/متفاوت ساخته شده باشد و نباید پنل
        # را خالی کند. گروه سینمایی/سریالیِ هم‌نام با شمارهٔ متفاوت هم جدا
        # می‌ماند (شماره فصل/پارت بخشی از کلید است).
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    quality,
                    COUNT(DISTINCT COALESCE(episode_range, '')) AS episodes,
                    SUM(
                        CASE WHEN COALESCE(status, 'active') = 'active'
                             THEN 1 ELSE 0 END
                    ) AS active_links,
                    COUNT(*) AS links,
                    GROUP_CONCAT(
                        COALESCE(channel_msg_range, ''), '|'
                    ) AS ranges
                FROM uploads
                WHERE anime_name = ?
                  AND COALESCE(season_num, '') = COALESCE(?, '')
                  AND COALESCE(part_num, '') = COALESCE(?, '')
                GROUP BY quality
                """,
                (
                    group.get("anime_name", ""),
                    group.get("season_num", ""),
                    group.get("part_num", ""),
                ),
            ).fetchall()

        result = []
        for row in rows:
            if not row["active_links"]:
                # کیفیت بدون لینک فعال نمایش داده نشود
                continue
            item = dict(row)
            # R35: تعداد **فایل**های هر کیفیت (مجموع بازه‌های پیام‌ها)،
            # نه تعداد لینک؛ برای شمارش «چند قسمت» در پنل کاربر.
            item["files"] = _count_ranges(item.pop("ranges", ""))
            if not item["files"]:
                item["files"] = item.get("episodes") or 0
            result.append(item)
        from ..constants import ALL_QUALITIES

        order = {q: idx for idx, q in enumerate(ALL_QUALITIES)}
        result.sort(
            key=lambda row: (
                order.get(row.get("quality"), 99),
                row.get("quality") or "",
            )
        )
        return result

    def get_group_episodes(
        self,
        group: Dict[str, Any],
        quality: str,
    ) -> List[Dict[str, Any]]:
        """قسمت‌های یک کیفیت در یک گروه.

        خروجی: [{"episode_range", "links", "session_ids": [...]}] — مرتب‌سازی
        در لایهٔ نمایش انجام می‌شود (جدیدترین اول).
        """
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    COALESCE(episode_range, '') AS episode_range,
                    COUNT(*) AS links,
                    GROUP_CONCAT(session_id, '|') AS session_ids,
                    SUM(
                        CASE WHEN COALESCE(status, 'active') = 'active'
                             THEN 1 ELSE 0 END
                    ) AS active_links
                FROM uploads
                WHERE anime_name = ?
                  AND COALESCE(season_num, '') = COALESCE(?, '')
                  AND COALESCE(part_num, '') = COALESCE(?, '')
                  AND quality = ?
                GROUP BY COALESCE(episode_range, '')
                """,
                (
                    group.get("anime_name", ""),
                    group.get("season_num", ""),
                    group.get("part_num", ""),
                    quality,
                ),
            ).fetchall()

        episodes: List[Dict[str, Any]] = []
        for row in rows:
            if not row["active_links"]:
                continue
            episode = dict(row)
            episode["session_ids"] = [
                item for item in (row["session_ids"] or "").split("|") if item
            ]
            episodes.append(episode)

        return episodes
