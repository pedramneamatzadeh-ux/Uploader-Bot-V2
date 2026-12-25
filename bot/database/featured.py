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
                    p.admin_id, p.created_at, p.updated_at,
                    COUNT(pp.id) AS parts_count
                FROM featured_packs p
                LEFT JOIN featured_post_parts pp ON pp.pack_id = p.id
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
    def pick_featured_pack_for_user(
        self, user_id: int
    ) -> Optional[Dict[str, Any]]:
        """یک پک فعالِ تصادفی که این کاربر قبلاً ندیده است.

        «ندیده» = در لاگ ارسال (kind='featured') با ref_id برابر id پک
        ثبت نشده. پک بدون پارت واجد شرایط نیست."""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT p.id, p.title, p.category,
                       COALESCE(p.status, 'active') AS status
                FROM featured_packs p
                WHERE COALESCE(p.status, 'active') = 'active'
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
                (int(user_id),),
            ).fetchone()
        return dict(row) if row else None
