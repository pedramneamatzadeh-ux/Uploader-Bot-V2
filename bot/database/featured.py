"""فاز ۲: پک‌های پست ویژهٔ کانال (پیشنهاد در پیام گاه‌به‌گاه یونا).

هر پک یک اسم نمایشی گروهی، یک دسته (آموزشی/معرفی انیمه/…) و پارت‌های
به‌ترتیب دارد؛ هر پارت لینک + اسم خودش را دارد. پک تکی (فقط پارت اول)
هم معتبر است. ارسال تکراری یک پک به یک کاربر با لاگ پیام گاه‌به‌گاه
(kind='featured', ref_id=<pack id>) جلوگیری می‌شود.
"""

import logging
import sqlite3
from typing import Any, Dict, List, Optional

from ..config import config
from ..constants import (
    ALLOWED_ONGOING_UPDATE_FIELDS,
    ALLOWED_UPLOAD_UPDATE_FIELDS,
)

logger = logging.getLogger(__name__)


class FeaturedMixin:

    # ------------------------------------------------------------------
    # ساخت / خواندن پک و پارت‌ها
    # ------------------------------------------------------------------
    def create_featured_pack(
        self,
        title: str,
        category: str,
        admin_id: int,
    ) -> int:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO featured_packs (title, category, admin_id)
                VALUES (?, ?, ?)
                """,
                (str(title or "").strip(), str(category or "").strip(), admin_id),
            )
            return int(cursor.lastrowid)

    def add_featured_part(
        self,
        pack_id: int,
        title: str,
        url: str,
    ) -> int:
        """پارت تازه در انتهای پک؛ شمارهٔ ترتیب برمی‌گردد."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(part_order), 0) AS mx "
                "FROM featured_post_parts WHERE pack_id = ?",
                (pack_id,),
            ).fetchone()
            order = int(row["mx"] or 0) + 1
            connection.execute(
                """
                INSERT INTO featured_post_parts (pack_id, title, url, part_order)
                VALUES (?, ?, ?, ?)
                """,
                (
                    int(pack_id),
                    str(title or "").strip(),
                    str(url or "").strip(),
                    order,
                ),
            )
            connection.execute(
                "UPDATE featured_packs "
                "SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (int(pack_id),),
            )
            return order

    def get_featured_pack(self, pack_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    id, title, category,
                    COALESCE(status, 'active') AS status,
                    COALESCE(is_selected, 0) AS is_selected,
                    admin_id, created_at, updated_at
                FROM featured_packs
                WHERE id = ?
                """,
                (int(pack_id),),
            ).fetchone()
        return dict(row) if row else None

    def get_featured_parts(self, pack_id: int) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT id, pack_id, title, url, part_order, created_at
                FROM featured_post_parts
                WHERE pack_id = ?
                ORDER BY part_order ASC, id ASC
                """,
                (int(pack_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_featured_packs(
        self,
        page: int = 0,
        active_only: bool = False,
    ) -> List[Dict[str, Any]]:
        where = (
            "WHERE COALESCE(p.status, 'active') = 'active'"
            if active_only
            else ""
        )
        with self.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT
                    p.id, p.title, p.category,
                    COALESCE(p.status, 'active') AS status,
                    COALESCE(p.is_selected, 0) AS is_selected,
                    p.admin_id, p.created_at, p.updated_at,
                    COUNT(DISTINCT pp.id) AS parts_count,
                    COUNT(DISTINCT fm.id) AS messages_count,
                    COUNT(DISTINCT fs.id) AS stickers_count
                FROM featured_packs p
                LEFT JOIN featured_post_parts pp ON pp.pack_id = p.id
                LEFT JOIN featured_pack_messages fm ON fm.pack_id = p.id
                LEFT JOIN featured_pack_stickers fs ON fs.pack_id = p.id
                {where}
                GROUP BY p.id
                ORDER BY p.created_at DESC, p.id DESC
                LIMIT ? OFFSET ?
                """,
                (config.PAGE_SIZE, page * config.PAGE_SIZE),
            ).fetchall()
        return [dict(row) for row in rows]

    def count_featured_packs(self, active_only: bool = False) -> int:
        where = (
            "WHERE COALESCE(status, 'active') = 'active'" if active_only else ""
        )
        with self.connect() as connection:
            return connection.execute(
                f"SELECT COUNT(*) FROM featured_packs {where}"
            ).fetchone()[0]

    # ------------------------------------------------------------------
    # ویرایش / وضعیت / حذف
    # ------------------------------------------------------------------
    def toggle_featured_pack(self, pack_id: int) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT status FROM featured_packs WHERE id = ?",
                (int(pack_id),),
            ).fetchone()
            if not row:
                return False
            new_status = (
                "inactive"
                if (row["status"] or "active") == "active"
                else "active"
            )
            connection.execute(
                """
                UPDATE featured_packs
                SET status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (new_status, int(pack_id)),
            )
            return True

    def update_featured_pack(
        self,
        pack_id: int,
        title: Optional[str] = None,
        category: Optional[str] = None,
    ) -> bool:
        sets = []
        params: List[Any] = []
        if title is not None:
            sets.append("title = ?")
            params.append(str(title).strip())
        if category is not None:
            sets.append("category = ?")
            params.append(str(category).strip())
        if not sets:
            return False
        params.append(int(pack_id))
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE featured_packs "
                f"SET {', '.join(sets)}, updated_at = CURRENT_TIMESTAMP "
                "WHERE id = ?",
                tuple(params),
            )
            return cursor.rowcount > 0

    def delete_featured_pack(self, pack_id: int) -> bool:
        """حذف پک و پارت‌هایش (آبشاری با FK؛ صریح هم پاک می‌شود)."""
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM featured_pack_stickers WHERE pack_id = ?",
                (int(pack_id),),
            )
            connection.execute(
                "DELETE FROM featured_pack_sticker_categories "
                "WHERE pack_id = ?",
                (int(pack_id),),
            )
            connection.execute(
                "DELETE FROM featured_pack_messages WHERE pack_id = ?",
                (int(pack_id),),
            )
            connection.execute(
                "DELETE FROM featured_post_parts WHERE pack_id = ?",
                (int(pack_id),),
            )
            cursor = connection.execute(
                "DELETE FROM featured_packs WHERE id = ?",
                (int(pack_id),),
            )
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # انتخاب برای ارسال گاه‌به‌گاه
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # ویرایش پارت‌ها (اصلاحیه: تغییر اسم/لینک و حذف هر پارت)
    # ------------------------------------------------------------------
    def get_featured_part(self, part_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id, pack_id, title, url, part_order, created_at "
                "FROM featured_post_parts WHERE id = ?",
                (int(part_id),),
            ).fetchone()
        return dict(row) if row else None

    def update_featured_part(
        self,
        part_id: int,
        title: Optional[str] = None,
        url: Optional[str] = None,
    ) -> bool:
        sets = []
        params: List[Any] = []
        if title is not None:
            sets.append("title = ?")
            params.append(str(title).strip())
        if url is not None:
            sets.append("url = ?")
            params.append(str(url).strip())
        if not sets:
            return False
        params.append(int(part_id))
        with self.connect() as connection:
            cursor = connection.execute(
                "UPDATE featured_post_parts "
                f"SET {', '.join(sets)} WHERE id = ?",
                tuple(params),
            )
            if cursor.rowcount <= 0:
                return False
            row = connection.execute(
                "SELECT pack_id FROM featured_post_parts WHERE id = ?",
                (int(part_id),),
            ).fetchone()
            if row:
                connection.execute(
                    "UPDATE featured_packs "
                    "SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    (int(row["pack_id"]),),
                )
            return True

    def delete_featured_part(self, part_id: int) -> bool:
        """حذف یک پارت و شماره‌گذاری دوبارهٔ پارت‌های همان پک (۱، ۲، …)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT pack_id FROM featured_post_parts WHERE id = ?",
                (int(part_id),),
            ).fetchone()
            if not row:
                return False
            pack_id = int(row["pack_id"])
            connection.execute(
                "DELETE FROM featured_post_parts WHERE id = ?",
                (int(part_id),),
            )
            remaining = connection.execute(
                "SELECT id FROM featured_post_parts WHERE pack_id = ? "
                "ORDER BY part_order ASC, id ASC",
                (pack_id,),
            ).fetchall()
            for idx, part_row in enumerate(remaining, start=1):
                connection.execute(
                    "UPDATE featured_post_parts SET part_order = ? "
                    "WHERE id = ?",
                    (idx, int(part_row["id"])),
                )
            connection.execute(
                "UPDATE featured_packs "
                "SET updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (pack_id,),
            )
            return True

    def toggle_featured_selected(self, pack_id: int) -> bool:
        """تاگل «⭐ منتخب» پک (برای شیوه انتخاب «فقط منتخب‌ها»)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(is_selected, 0) AS sel "
                "FROM featured_packs WHERE id = ?",
                (int(pack_id),),
            ).fetchone()
            if not row:
                return False
            connection.execute(
                "UPDATE featured_packs SET is_selected = ?, "
                "updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (0 if int(row["sel"] or 0) else 1, int(pack_id)),
            )
            return True

    # ------------------------------------------------------------------
    # شیوه انتخاب پک برای پیشنهاد (تنظیم مالک)
    # ------------------------------------------------------------------
    def featured_pick_settings(self) -> Dict[str, Any]:
        """{'mode': 'random'|'selected'|'pinned', 'pinned_id': int|None}"""
        mode = str(self.get_setting("featured_pick_mode") or "random")
        if mode not in ("random", "selected", "pinned"):
            mode = "random"
        pinned_id = None
        raw = self.get_setting("featured_pinned_pack")
        try:
            if raw is not None and str(raw) != "":
                pinned_id = int(raw)
        except (TypeError, ValueError):
            pinned_id = None
        return {"mode": mode, "pinned_id": pinned_id}

    def set_featured_pick_settings(
        self,
        mode: str,
        pinned_id: Optional[int] = None,
    ) -> None:
        if mode not in ("random", "selected", "pinned"):
            mode = "random"
        self.set_setting("featured_pick_mode", mode)
        if pinned_id is not None:
            self.set_setting("featured_pinned_pack", int(pinned_id))

    def pick_featured_pack_for_user(
        self, user_id: int
    ) -> Optional[Dict[str, Any]]:
        """پک پیشنهادی بعدی برای کاربر طبق شیوه انتخاب مالک.

        - random: هر پک فعالِ ندیده‌شده، تصادفی (رفتار اولیه)
        - selected: فقط پک‌هایی که «⭐ منتخب» خورده‌اند
        - pinned: فقط پک مشخص‌شده (اگر ندیده باشد)
        «ندیده» = در لاگ ارسال (kind='featured') با ref_id برابر id پک
        ثبت نشده. پک بدون پارت واجد شرایط نیست."""
        settings = self.featured_pick_settings()
        extra_sql = ""
        params: List[Any] = []
        if settings["mode"] == "selected":
            extra_sql = "AND COALESCE(p.is_selected, 0) = 1 "
        elif settings["mode"] == "pinned":
            if not settings["pinned_id"]:
                return None
            extra_sql = "AND p.id = ? "
            params.append(int(settings["pinned_id"]))
        # ترتیب پارامترها با ترتیب ?ها در SQL: اول extra (pinned)، بعد user_id
        params.append(int(user_id))

        with self.connect() as connection:
            row = connection.execute(
                f"""
                SELECT p.id, p.title, p.category,
                       COALESCE(p.status, 'active') AS status,
                       COALESCE(p.is_selected, 0) AS is_selected
                FROM featured_packs p
                WHERE COALESCE(p.status, 'active') = 'active'
                  {extra_sql}
                  AND EXISTS (
                        SELECT 1 FROM featured_post_parts pp
                        WHERE pp.pack_id = p.id
                  )
                  AND NOT EXISTS (
                        SELECT 1 FROM yuna_proactive_log lp
                        WHERE lp.user_id = ?
                          AND lp.kind = 'featured'
                          AND lp.ref_id = CAST(p.id AS TEXT)
                  )
                ORDER BY RANDOM()
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------------
    # ۲.۰.۱: پیام‌های پیشنهاد و استیکرهای اختصاصی هر پک + درصد ارسال
    # ------------------------------------------------------------------
    def add_featured_message(self, pack_id: int, text: str) -> int:
        """افزودن یک متن پیشنهاد تازه به پک؛ id برمی‌گردد (۰ در ناموفق)."""
        text = str(text or "").strip()
        if not text or not self.get_featured_pack(int(pack_id)):
            return 0
        with self.connect() as connection:
            cursor = connection.execute(
                "INSERT INTO featured_pack_messages (pack_id, text) "
                "VALUES (?, ?)",
                (int(pack_id), text),
            )
            return int(cursor.lastrowid)

    def get_featured_messages(self, pack_id: int) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, pack_id, text, created_at "
                "FROM featured_pack_messages WHERE pack_id = ? "
                "ORDER BY id ASC",
                (int(pack_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_featured_message(self, message_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id, pack_id, text, created_at "
                "FROM featured_pack_messages WHERE id = ?",
                (int(message_id),),
            ).fetchone()
        return dict(row) if row else None

    def delete_featured_message(self, message_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM featured_pack_messages WHERE id = ?",
                (int(message_id),),
            )
            return cursor.rowcount > 0

    def add_featured_sticker_category(self, pack_id: int, name: str) -> int:
        """دستهٔ استیکر تازه برای پک؛ id برمی‌گردد (۰ = نام تکراری/ناموفق)."""
        name = str(name or "").strip()[:40]
        if not name or not self.get_featured_pack(int(pack_id)):
            return 0
        with self.connect() as connection:
            exists = connection.execute(
                "SELECT 1 FROM featured_pack_sticker_categories "
                "WHERE pack_id = ? AND name = ? COLLATE NOCASE",
                (int(pack_id), name),
            ).fetchone()
            if exists:
                return 0
            cursor = connection.execute(
                "INSERT INTO featured_pack_sticker_categories "
                "(pack_id, name) VALUES (?, ?)",
                (int(pack_id), name),
            )
            return int(cursor.lastrowid)

    def list_featured_sticker_categories(
        self, pack_id: int
    ) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.pack_id, c.name, COUNT(s.id) AS stickers_count
                FROM featured_pack_sticker_categories c
                LEFT JOIN featured_pack_stickers s
                    ON s.category_id = c.id
                WHERE c.pack_id = ?
                GROUP BY c.id
                ORDER BY c.id ASC
                """,
                (int(pack_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_featured_sticker_category(
        self, category_id: int
    ) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT c.id, c.pack_id, c.name,
                       COUNT(s.id) AS stickers_count
                FROM featured_pack_sticker_categories c
                LEFT JOIN featured_pack_stickers s
                    ON s.category_id = c.id
                WHERE c.id = ?
                GROUP BY c.id
                """,
                (int(category_id),),
            ).fetchone()
        return dict(row) if row else None

    def delete_featured_sticker_category(self, category_id: int) -> int:
        """حذف دسته و استیکرهایش؛ pack_id برمی‌گردد (۰ اگر پیدا نشد)."""
        with self.connect() as connection:
            row = connection.execute(
                "SELECT pack_id FROM featured_pack_sticker_categories "
                "WHERE id = ?",
                (int(category_id),),
            ).fetchone()
            if not row:
                return 0
            connection.execute(
                "DELETE FROM featured_pack_stickers WHERE category_id = ?",
                (int(category_id),),
            )
            connection.execute(
                "DELETE FROM featured_pack_sticker_categories WHERE id = ?",
                (int(category_id),),
            )
            return int(row["pack_id"])

    def add_featured_sticker(
        self, pack_id: int, category_id: int, file_id: str
    ) -> bool:
        """ثبت استیکر در دسته (دسته باید مال همین پک باشد؛ تکراری رد می‌شود)."""
        fid = str(file_id or "").strip()
        if not fid or any(ch.isspace() for ch in fid):
            return False
        with self.connect() as connection:
            cat = connection.execute(
                "SELECT pack_id FROM featured_pack_sticker_categories "
                "WHERE id = ?",
                (int(category_id),),
            ).fetchone()
            if not cat or int(cat["pack_id"]) != int(pack_id):
                return False
            dup = connection.execute(
                "SELECT 1 FROM featured_pack_stickers "
                "WHERE category_id = ? AND file_id = ?",
                (int(category_id), fid),
            ).fetchone()
            if dup:
                return False
            connection.execute(
                "INSERT INTO featured_pack_stickers "
                "(category_id, pack_id, file_id) VALUES (?, ?, ?)",
                (int(category_id), int(pack_id), fid),
            )
            return True

    def get_featured_stickers(self, category_id: int) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT id, category_id, pack_id, file_id, created_at "
                "FROM featured_pack_stickers WHERE category_id = ? "
                "ORDER BY id ASC",
                (int(category_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_featured_sticker(self, sticker_id: int) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT id, category_id, pack_id, file_id, created_at "
                "FROM featured_pack_stickers WHERE id = ?",
                (int(sticker_id),),
            ).fetchone()
        return dict(row) if row else None

    def delete_featured_sticker(self, sticker_id: int) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                "DELETE FROM featured_pack_stickers WHERE id = ?",
                (int(sticker_id),),
            )
            return cursor.rowcount > 0

    def pick_featured_pack_sticker(
        self,
        pack_id: int,
        category_id: Optional[int] = None,
    ) -> str:
        """استیکر تصادفیِ پک برای همراهیِ پیشنهاد ('' اگر استیکری نیست).

        با category_id: اول از همان دسته؛ دسته خالی/نامعتبر ⇒ هر استیکر پک.
        """
        with self.connect() as connection:
            if category_id:
                row = connection.execute(
                    "SELECT file_id FROM featured_pack_stickers "
                    "WHERE pack_id = ? AND category_id = ? "
                    "ORDER BY RANDOM() LIMIT 1",
                    (int(pack_id), int(category_id)),
                ).fetchone()
                if row:
                    return str(row["file_id"])
            row = connection.execute(
                "SELECT file_id FROM featured_pack_stickers "
                "WHERE pack_id = ? ORDER BY RANDOM() LIMIT 1",
                (int(pack_id),),
            ).fetchone()
        return str(row["file_id"]) if row else ""

    def featured_pack_extras(self, pack_id: int) -> Dict[str, int]:
        """{'messages', 'stickers', 'categories'} — شمارنده‌های صفحهٔ پک."""
        pack_id = int(pack_id)
        with self.connect() as connection:
            messages = connection.execute(
                "SELECT COUNT(*) FROM featured_pack_messages "
                "WHERE pack_id = ?",
                (pack_id,),
            ).fetchone()[0]
            stickers = connection.execute(
                "SELECT COUNT(*) FROM featured_pack_stickers "
                "WHERE pack_id = ?",
                (pack_id,),
            ).fetchone()[0]
            categories = connection.execute(
                "SELECT COUNT(*) FROM featured_pack_sticker_categories "
                "WHERE pack_id = ?",
                (pack_id,),
            ).fetchone()[0]
        return {
            "messages": int(messages),
            "stickers": int(stickers),
            "categories": int(categories),
        }

    # درصد ارسال پیشنهاد پست ویژه از پیام‌های گاه‌به‌گاه (تنظیم مالک؛
    # پیش‌فرض همان ۴۰٪ ثابتِ قبلی FEATURED_PROACTIVE_PROBABILITY).
    def featured_suggestion_percent(self) -> int:
        try:
            value = int(self.get_setting("featured_suggestion_percent"))
        except (TypeError, ValueError):
            return 40
        return min(100, max(0, value))

    def set_featured_suggestion_percent(self, value: int) -> int:
        clamped = min(100, max(0, int(value)))
        self.set_setting("featured_suggestion_percent", clamped)
        return clamped
