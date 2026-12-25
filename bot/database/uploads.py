"""CRUD لینک‌های آپلود + شمارش‌ها."""

import json
import logging
import re
import sqlite3
import uuid
from contextlib import contextmanager
from typing import Any, Dict, List, Optional, Tuple

from ..config import config
from ..constants import (
    ALLOWED_ONGOING_UPDATE_FIELDS,
    ALLOWED_UPLOAD_UPDATE_FIELDS,
)

logger = logging.getLogger(__name__)

class UploadsMixin:

    def save_upload(
        self,
        session_id: str,
        data: Dict[str, Any],
        admin_id: int,
    ) -> None:
        channel_chat_id = data.get("channel_chat_id")

        if channel_chat_id is not None:
            channel_chat_id = str(channel_chat_id)

        airing_status = data.get("airing_status") or (
            self.derive_airing_status(channel_chat_id)
        )

        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO uploads (
                    session_id,
                    anime_name,
                    season_num,
                    part_num,
                    episode_range,
                    quality,
                    channel_msg_range,
                    admin_id,
                    is_ongoing,
                    ongoing_anime_id,
                    anime_type,
                    channel_chat_id,
                    airing_status,
                    is_bluray
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    data["anime_name"],
                    data.get("season_num"),
                    data.get("part_num"),
                    data["episode_range"],
                    data["quality"],
                    data["channel_msg_range"],
                    admin_id,
                    int(data.get("is_ongoing", 0)),
                    data.get("ongoing_anime_id"),
                    data.get("anime_type", ""),
                    channel_chat_id,
                    airing_status,
                    int(data.get("is_bluray", 0) or 0),
                ),
            )

    def get_upload(
        self,
        session_id: str,
    ) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    anime_name,
                    season_num,
                    part_num,
                    episode_range,
                    quality,
                    channel_msg_range,
                    COALESCE(status, 'active') AS status,
                    COALESCE(anime_type, '') AS anime_type,
                    channel_chat_id,
                    COALESCE(is_bluray, 0) AS is_bluray
                FROM uploads
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()

        return dict(row) if row else None

    def get_upload_by_id(
        self,
        session_id: str,
    ) -> Optional[Dict[str, Any]]:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT
                    session_id,
                    anime_name,
                    season_num,
                    part_num,
                    episode_range,
                    quality,
                    channel_msg_range,
                    COALESCE(status, 'active') AS status,
                    admin_id,
                    created_at,
                    COALESCE(is_ongoing, 0) AS is_ongoing,
                    ongoing_anime_id,
                    COALESCE(anime_type, '') AS anime_type,
                    channel_chat_id,
                    airing_status,
                    COALESCE(is_finished, 0) AS is_finished,
                    COALESCE(is_bluray, 0) AS is_bluray
                FROM uploads
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()

        return dict(row) if row else None

    def get_all_uploads(
        self,
        page: int = 0,
    ) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    session_id,
                    anime_name,
                    season_num,
                    part_num,
                    episode_range,
                    quality,
                    channel_msg_range,
                    COALESCE(status, 'active') AS status,
                    created_at,
                    COALESCE(is_ongoing, 0) AS is_ongoing,
                    COALESCE(anime_type, '') AS anime_type
                FROM uploads
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (
                    config.PAGE_SIZE,
                    page * config.PAGE_SIZE,
                ),
            ).fetchall()

        return [dict(row) for row in rows]

    def get_upload_identities(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> List[Tuple[str, str, str]]:
        """R15: هویت (نام، فصل، پارت) لینک‌های یک بازهٔ زمانی.

        برای شمارش انیمه‌های یکتای هر دوره در «📈 آمار آپلود» —
        یکتاسازی نمایشی (نام ظاهری) در لایهٔ آمار انجام می‌شود.
        start/end رشتهٔ UTC هستند (خروجی period_boundaries).
        """
        sql = "SELECT anime_name, season_num, part_num FROM uploads"
        conditions = []
        params: list = []
        if start is not None:
            conditions.append("created_at >= ?")
            params.append(start)
        if end is not None:
            conditions.append("created_at < ?")
            params.append(end)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)

        with self.connect() as connection:
            return [
                (r[0], r[1], r[2])
                for r in connection.execute(sql, params).fetchall()
            ]

    def count_all_uploads(self) -> int:
        with self.connect() as connection:
            return connection.execute(
                "SELECT COUNT(*) FROM uploads"
            ).fetchone()[0]

    def search_uploads(
        self,
        term: str,
        page: int = 0,
    ) -> List[Dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    session_id,
                    anime_name,
                    season_num,
                    part_num,
                    episode_range,
                    quality,
                    channel_msg_range,
                    COALESCE(status, 'active') AS status,
                    created_at,
                    COALESCE(is_ongoing, 0) AS is_ongoing,
                    COALESCE(anime_type, '') AS anime_type
                FROM uploads
                WHERE anime_name LIKE ?
                ORDER BY created_at DESC
                LIMIT ? OFFSET ?
                """,
                (
                    f"%{term}%",
                    config.PAGE_SIZE,
                    page * config.PAGE_SIZE,
                ),
            ).fetchall()

        return [dict(row) for row in rows]

    def count_search_uploads(
        self,
        term: str,
    ) -> int:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT COUNT(*)
                FROM uploads
                WHERE anime_name LIKE ?
                """,
                (f"%{term}%",),
            ).fetchone()[0]

    def update_upload(
        self,
        session_id: str,
        field: str,
        value: Any,
    ) -> bool:
        if field not in ALLOWED_UPLOAD_UPDATE_FIELDS:
            logger.error(
                "تلاش برای به‌روزرسانی ستون غیرمجاز: %s",
                field,
            )
            return False

        with self.connect() as connection:
            # R53: کلید قدیمی گروه را قبل از ویرایش بردار — اگر فصل/پارت/
            # نام/نوع عوض شود، لینک فصل با **حفظ کد** هم‌گام می‌شود.
            before = connection.execute(
                """
                SELECT anime_name, season_num, part_num, anime_type
                FROM uploads
                WHERE session_id = ?
                """,
                (session_id,),
            ).fetchone()

            cursor = connection.execute(
                f"""
                UPDATE uploads
                SET {field} = ?
                WHERE session_id = ?
                """,
                (
                    value,
                    session_id,
                ),
            )
            changed = cursor.rowcount > 0

            identity_fields = {
                "anime_name", "season_num", "part_num", "anime_type",
            }
            rekey_args = None
            if changed and before and field in identity_fields:
                old_key = (
                    before["anime_name"] or "",
                    (before["season_num"] or "").strip(),
                    (before["part_num"] or "").strip(),
                    (before["anime_type"] or "").strip(),
                )
                new_key = (
                    before["anime_name"] or "",
                    (before["season_num"] or "").strip(),
                    (before["part_num"] or "").strip(),
                    (before["anime_type"] or "").strip(),
                )
                if field == "anime_name":
                    new_key = (str(value or "").strip(), new_key[1],
                               new_key[2], new_key[3])
                elif field == "season_num":
                    new_key = (new_key[0], str(value or "").strip(),
                               new_key[2], new_key[3])
                elif field == "part_num":
                    new_key = (new_key[0], new_key[1],
                               str(value or "").strip(), new_key[3])
                elif field == "anime_type":
                    new_key = (new_key[0], new_key[1], new_key[2],
                               str(value or "").strip())

                if old_key != new_key:
                    # R53: بعد از بستن connection (commit) اجرا می‌شود تا
                    # rekey وضعیت تازهٔ uploads را ببیند، نه وضعیت داخل
                    # تراکنش باز را.
                    rekey_args = (old_key, new_key)

        if rekey_args:
            self.rekey_group_links(*rekey_args)

        return changed

    def toggle_status(
        self,
        session_id: str,
    ) -> bool:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT status
                FROM uploads
                WHERE session_id = ?
                """,
                (session_id,),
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
                UPDATE uploads
                SET status = ?
                WHERE session_id = ?
                """,
                (
                    new_status,
                    session_id,
                ),
            )

            return True

    def delete_upload(
        self,
        session_id: str,
    ) -> bool:
        with self.connect() as connection:
            cursor = connection.execute(
                """
                DELETE FROM uploads
                WHERE session_id = ?
                """,
                (session_id,),
            )

            return cursor.rowcount > 0

    def split_upload_range(
        self,
        session_id: str,
        apply: bool = False,
    ) -> Dict[str, Any]:
        """فاز ۱: تکی‌کردن بازه‌ی یک لینک (قسمت‌ها ↔ پیام‌های کانال).

        جفت‌ها به ترتیب تایپ کاربر ساخته می‌شوند (قسمت i ↔ پیام i).
        شرط اجرا: هر دو فهرست بیش از یک آیدی داشته باشند و طولشان برابر
        باشد؛ وگرنه هیچ تغییری نمی‌کند و `reason` برمی‌گردد:
        «not_found» | «not_range» | «mismatch».

        با `apply=True`: لینک اصلی اولین جفت را نگه می‌دارد (همان
        `session_id` ⇒ لینک تکیِ فعلی، دانلودها/گزارش‌ها/نام ظاهری‌اش
        حفظ می‌شوند) و بقیه لینک‌های تازه می‌گیرند. لینک فصل (share_code)
        دست‌نخورده می‌ماند چون کلیدش (نام+فصل+پارت) عوض نشده است.
        خروجی: {ok, reason, pairs:[(episode,msg_id)], episodes, messages,
        count, session_id, quality, episode_range, channel_msg_range}
        """
        from ..utils import parse_id_list

        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM uploads WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return {
                    "ok": False, "reason": "not_found", "session_id": session_id,
                    "pairs": [], "episodes": [], "messages": [], "count": 0,
                }

            data = dict(row)
            episodes = parse_id_list(
                data.get("episode_range") or "", allow_zero=True
            ) or []
            messages = parse_id_list(data.get("channel_msg_range") or "") or []
            base = {
                "session_id": session_id,
                "quality": data.get("quality"),
                "episode_range": data.get("episode_range"),
                "channel_msg_range": data.get("channel_msg_range"),
                "episodes": episodes,
                "messages": messages,
            }

            if len(episodes) < 2 or len(messages) < 2:
                return {**base, "ok": False, "reason": "not_range",
                        "pairs": [], "count": 0}

            pairs = list(zip(episodes, messages))
            if len(episodes) != len(messages):
                return {**base, "ok": False, "reason": "mismatch",
                        "pairs": pairs, "count": len(pairs)}

            result = {**base, "ok": True, "reason": "",
                      "pairs": pairs, "count": len(pairs)}
            if not apply:
                return result

            # لینک اصلی = اولین قسمت (session_id و وابسته‌هایش حفظ می‌شود)
            connection.execute(
                """
                UPDATE uploads
                SET episode_range = ?, channel_msg_range = ?
                WHERE session_id = ?
                """,
                (str(pairs[0][0]), str(pairs[0][1]), session_id),
            )

            columns = list(data.keys())
            for episode, msg_id in pairs[1:]:
                new_row = dict(data)
                new_row["session_id"] = str(uuid.uuid4())
                new_row["episode_range"] = str(episode)
                new_row["channel_msg_range"] = str(msg_id)
                connection.execute(
                    f"""
                    INSERT INTO uploads ({", ".join(columns)})
                    VALUES ({", ".join("?" for _ in columns)})
                    """,
                    tuple(new_row[col] for col in columns),
                )

            return result

    def merge_single_episodes(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        episodes: List[int],
        apply: bool = False,
    ) -> Dict[str, Any]:
        """معکوسِ تکی‌کردن: جمع‌کردن لینک‌های تک‌قسمتی در یک بازه.

        دامنه همان نام+فصل+پارت است (مثل پنل فصل و تاگل بلوری) و
        جمع‌شدن **به‌تفکیک کیفیت + کانال (دیتابیس) + بلوری** انجام
        می‌شود تا کیفیت‌ها و دیتابیس‌های هم‌فصل با هم قاطی نشوند.
        هر باکت وقتی واجد شرایط است که برای **همه** قسمت‌های خواسته‌شده
        دقیقاً یک لینک تک‌قسمتی داشته باشد، هیچ بازهٔ چندقسمتیِ پوشاننده
        قسمت‌های خواسته‌شده و هیچ پیام کانال تکراری در کار نباشد.

        با `apply=True`: لینک قسمت اول (کوچک‌ترین قسمت) می‌ماند و بازهٔ
        قسمت‌ها و پیام‌ها رویش نوشته می‌شود؛ بقیه لینک‌های تکی حذف
        می‌شوند ولی دانلودها و گزارش‌هایشان به لینک بازمانده منتقل
        می‌شود تا آمار و سابقه از بین نرود (نام ظاهریِ لینک‌محورِ
        لینک‌های حذف‌شده cascade حذف می‌شود). اگر هرکدام از لینک‌های
        باکت فعال باشد، لینک بازماندهٔ بازه‌ای هم فعال می‌شود.

        خروجی: {ok, reason, episodes, episode_range,
        buckets:[{quality, channel_chat_id, bluray, survivor,
        sessions, messages, channel_msg_range}], skipped:[...],
        merged_buckets, removed_links}
        """
        from ..utils import parse_id_list

        def _compress(ids: List[int]) -> str:
            if not ids:
                return ""
            runs: List[str] = []
            start = prev = ids[0]
            for value in ids[1:]:
                if value == prev + 1:
                    prev = value
                    continue
                runs.append(f"{start}-{prev}" if prev > start else str(start))
                start = prev = value
            runs.append(f"{start}-{prev}" if prev > start else str(start))
            return ",".join(runs)

        wanted = sorted({int(e) for e in (episodes or [])})
        base: Dict[str, Any] = {
            "episodes": wanted,
            "episode_range": _compress(wanted),
            "buckets": [],
            "skipped": [],
            "merged_buckets": 0,
            "removed_links": 0,
        }
        if len(wanted) < 2:
            return {**base, "ok": False, "reason": "invalid_episodes"}

        with self.connect() as connection:
            rows = [
                dict(row)
                for row in connection.execute(
                    """
                    SELECT * FROM uploads
                    WHERE
                        anime_name = ?
                        AND COALESCE(season_num, '') = COALESCE(?, '')
                        AND COALESCE(part_num, '') = COALESCE(?, '')
                    """,
                    (anime_name, season_num, part_num),
                ).fetchall()
            ]
            if not rows:
                return {**base, "ok": False, "reason": "no_rows"}

            # باکت‌بندی: (کیفیت، کانال، بلوری) — ترتیب اولین ظهور حفظ شود
            buckets_map: Dict[tuple, List[dict]] = {}
            for row in rows:
                key = (
                    row.get("quality") or "",
                    str(row.get("channel_chat_id") or ""),
                    int(row.get("is_bluray") or 0),
                )
                buckets_map.setdefault(key, []).append(row)

            for (quality, channel_chat_id, bluray), brows in buckets_map.items():
                parsed = [
                    (
                        row,
                        parse_id_list(
                            row.get("episode_range") or "", allow_zero=True
                        )
                        or [],
                    )
                    for row in brows
                ]
                singles: Dict[int, dict] = {}
                duplicates = set()
                for row, eps in parsed:
                    if len(eps) == 1:
                        if eps[0] in singles:
                            duplicates.add(eps[0])
                        else:
                            singles[eps[0]] = row
                missing = [e for e in wanted if e not in singles]
                duplicate = sorted(duplicates.intersection(wanted))
                covered = sorted(
                    {
                        e
                        for e in wanted
                        for _row, eps in parsed
                        if len(eps) > 1 and e in eps
                    }
                )
                messages: List[int] = []
                no_message_episodes: List[int] = []
                for episode in wanted:
                    single = singles.get(episode)
                    if not single:
                        continue
                    msgs = (
                        parse_id_list(single.get("channel_msg_range") or "")
                        or []
                    )
                    if not msgs:
                        no_message_episodes.append(episode)
                    messages.extend(msgs)
                duplicate_messages = len(messages) != len(set(messages))

                if (
                    missing
                    or duplicate
                    or covered
                    or duplicate_messages
                    or no_message_episodes
                ):
                    base["skipped"].append(
                        {
                            "quality": quality,
                            "channel_chat_id": channel_chat_id,
                            "bluray": bluray,
                            "missing": missing,
                            "duplicate": duplicate,
                            "covered": covered,
                            "duplicate_messages": duplicate_messages,
                            "no_message_episodes": no_message_episodes,
                        }
                    )
                    continue

                ordered = [singles[e] for e in wanted]
                base["buckets"].append(
                    {
                        "quality": quality,
                        "channel_chat_id": channel_chat_id,
                        "bluray": bluray,
                        "survivor": ordered[0].get("session_id"),
                        "sessions": [
                            r.get("session_id") for r in ordered
                        ],
                        "messages": messages,
                        "channel_msg_range": _compress(messages),
                        "any_active": any(
                            (r.get("status") or "active") == "active"
                            for r in ordered
                        ),
                        "_ordered_rows": ordered,
                    }
                )

            if not base["buckets"]:
                return {**base, "ok": False, "reason": "no_eligible"}

            base["merged_buckets"] = len(base["buckets"])
            base["removed_links"] = sum(
                len(b["sessions"]) - 1 for b in base["buckets"]
            )
            result = {**base, "ok": True, "reason": ""}
            if not apply:
                # ردیف‌های کامل فقط برای اجرای apply لازم‌اند
                for bucket in result["buckets"]:
                    bucket.pop("_ordered_rows", None)
                return result

            for bucket in base["buckets"]:
                ordered = bucket.pop("_ordered_rows")
                survivor = bucket["survivor"]
                updates = "episode_range = ?, channel_msg_range = ?"
                params: list = [
                    base["episode_range"],
                    bucket["channel_msg_range"],
                ]
                if bucket.get("any_active"):
                    updates += ", status = 'active'"
                params.append(survivor)
                connection.execute(
                    f"UPDATE uploads SET {updates} WHERE session_id = ?",
                    tuple(params),
                )
                others = [r.get("session_id") for r in ordered[1:]]
                if others:
                    placeholders = ",".join("?" for _ in others)
                    # سابقهٔ دانلود/گزارش لینک‌های ادغام‌شده حفظ شود
                    connection.execute(
                        f"""
                        UPDATE downloads SET session_id = ?
                        WHERE session_id IN ({placeholders})
                        """,
                        (survivor, *others),
                    )
                    connection.execute(
                        f"""
                        UPDATE reports SET session_id = ?
                        WHERE session_id IN ({placeholders})
                        """,
                        (survivor, *others),
                    )
                    connection.execute(
                        f"""
                        DELETE FROM anime_extra_names
                        WHERE session_id IN ({placeholders})
                        """,
                        tuple(others),
                    )
                    connection.execute(
                        f"""
                        DELETE FROM uploads
                        WHERE session_id IN ({placeholders})
                        """,
                        tuple(others),
                    )
            return result

    # ------------------------------------------------------------------
    # اتمام پخش برگشت‌پذیر (مرحله ۴ — R7)
    # کلید تطبیق: نام + فصل + پارت (تأکید کاربر: فقط همین سه‌تایی)
    # ------------------------------------------------------------------
    def count_uploads_triple(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
    ) -> int:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT COUNT(*)
                FROM uploads
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                """,
                (anime_name, season_num, part_num),
            ).fetchone()[0]

    def get_last_uploaded_episode(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
    ) -> str:
        """بزرگ‌ترین شماره/کد قسمتِ آپلودشده برای این نام+فصل+پارت ('' اگر هیچ).

        روی همهٔ لینک‌های همان سه‌گانه (آپلود معمولی و درحال‌پخش) حساب می‌کند:
        بازهٔ «1-12» یعنی ۱۲، فهرست «1,3,7» یعنی ۷ و کد آزاد فرعی‌ها
        («20.5»/«19R») با عدد ابتدای کد مقایسه می‌شود و خودِ کد برمی‌گردد.
        """
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT episode_range
                FROM uploads
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                """,
                (anime_name, season_num, part_num),
            ).fetchall()
        best_value: Optional[float] = None
        best_display = ""
        for row in rows:
            raw = str(row["episode_range"] or "").strip()
            if not raw:
                continue
            for token in re.split(r"[,\s]+", raw):
                token = token.strip()
                if not token:
                    continue
                # بازه: انتهای بازه ملاک است («1-12» ← 12)؛ منفیِ تنها رد می‌شود
                candidate = token.rsplit("-", 1)[-1].strip()
                if not candidate:
                    continue
                match = re.match(r"(\d+(?:\.\d+)?)", candidate)
                if not match:
                    continue
                try:
                    value = float(match.group(1))
                except ValueError:
                    continue
                if best_value is None or value > best_value:
                    best_value = value
                    best_display = candidate
        return best_display

    def count_finished_uploads(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
    ) -> int:
        with self.connect() as connection:
            return connection.execute(
                """
                SELECT COUNT(*)
                FROM uploads
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                    AND COALESCE(is_finished, 0) = 1
                """,
                (anime_name, season_num, part_num),
            ).fetchone()[0]

    def set_finished_for_triple(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        finished: bool,
    ) -> int:
        """لینک‌های هم‌نام+هم‌فصل+هم‌پارت را اتمام/درحال پخش می‌کند.

        تعداد لینک‌های تغییرکرده را برمی‌گرداند.
        """
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE uploads
                SET is_finished = ?
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                """,
                (
                    int(finished),
                    anime_name,
                    season_num,
                    part_num,
                ),
            )

            return cursor.rowcount

    def group_any_active(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
    ) -> bool:
        """۱.۲۵: آیا این فصل/پارت دست‌کم یک لینک فعال دارد؟"""
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT COUNT(*) AS cnt FROM uploads
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                    AND COALESCE(status, 'active') = 'active'
                """,
                (anime_name, season_num, part_num),
            ).fetchone()
            return bool(row and row["cnt"])

    def set_group_status(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        active: bool,
    ) -> int:
        """۱.۲۵: فعال/غیرفعال‌کردن **همه** لینک‌های یک فصل/پارت.

        فقط لینک‌هایی که وضعیتشان عوض می‌شود شمرده می‌شوند
        (نسخهٔ گروهیِ تاگل وضعیتِ جزئیات لینک)."""
        new_status = "active" if active else "inactive"
        with self.connect() as connection:
            cursor = connection.execute(
                """
                UPDATE uploads
                SET status = ?
                WHERE
                    anime_name = ?
                    AND COALESCE(season_num, '') = COALESCE(?, '')
                    AND COALESCE(part_num, '') = COALESCE(?, '')
                    AND COALESCE(status, 'active') <> ?
                """,
                (new_status, anime_name, season_num, part_num, new_status),
            )
            return cursor.rowcount

    def get_group_bluray(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        episode_range: Optional[str] = None,
    ) -> int:
        """B20/B22: وضعیت بلوری گروه — اگر حتی یک لینک بلوری باشد ۱.

        با episode_range فقط لینک‌های همان اپیزود بررسی می‌شوند
        (None = کل فصل/پارت/سینمایی).
        """
        sql = """
            SELECT COALESCE(MAX(is_bluray), 0) AS bl
            FROM uploads
            WHERE
                anime_name = ?
                AND COALESCE(season_num, '') = COALESCE(?, '')
                AND COALESCE(part_num, '') = COALESCE(?, '')
        """
        params: list = [anime_name, season_num, part_num]
        if episode_range is not None:
            sql += " AND COALESCE(episode_range, '') = ?"
            params.append(episode_range)
        with self.connect() as connection:
            row = connection.execute(sql, tuple(params)).fetchone()

            return int(row["bl"]) if row else 0

    def set_group_bluray(
        self,
        anime_name: str,
        season_num: Optional[str],
        part_num: Optional[str],
        is_bluray: int,
        episode_range: Optional[str] = None,
    ) -> int:
        """B20/B22: لینک‌های هم‌نام+هم‌فصل+هم‌پارت را بلوری/غیربلوری
        می‌کند (دوطرفه). با episode_range فقط همان اپیزود.
        تعداد لینک‌های تغییرکرده را برمی‌گرداند."""
        sql = """
            UPDATE uploads
            SET is_bluray = ?
            WHERE
                anime_name = ?
                AND COALESCE(season_num, '') = COALESCE(?, '')
                AND COALESCE(part_num, '') = COALESCE(?, '')
        """
        params: list = [int(is_bluray), anime_name, season_num, part_num]
        if episode_range is not None:
            sql += " AND COALESCE(episode_range, '') = ?"
            params.append(episode_range)
        with self.connect() as connection:
            cursor = connection.execute(sql, tuple(params))

            return cursor.rowcount

    def get_quality_counts(self) -> List[Dict[str, Any]]:
        """R13: تعداد لینک‌ها به تفکیک کیفیت (نزولی)."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    COALESCE(quality, '') AS quality,
                    COUNT(*) AS cnt
                FROM uploads
                GROUP BY COALESCE(quality, '')
                ORDER BY COUNT(*) DESC
                """
            ).fetchall()

        return [dict(row) for row in rows]

    def get_stats_groups(self) -> List[Dict[str, Any]]:
        """R13: گروه‌های فیزیکی (نام، فصل، پارت، نوع) با تعداد لینک
        و وضعیت بلوری — برای آمار دیتابیس."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT
                    anime_name,
                    COALESCE(season_num, '') AS season_num,
                    COALESCE(part_num, '') AS part_num,
                    COALESCE(anime_type, '') AS anime_type,
                    COUNT(*) AS cnt,
                    COALESCE(MAX(is_bluray), 0) AS bluray
                FROM uploads
                GROUP BY
                    anime_name,
                    COALESCE(season_num, ''),
                    COALESCE(part_num, ''),
                    COALESCE(anime_type, '')
                """
            ).fetchall()

        return [dict(row) for row in rows]

    def get_upload_ranges(
        self,
        start: Optional[str] = None,
        end: Optional[str] = None,
    ) -> List[str]:
        """R14: بازهٔ پیام‌های لینک‌ها با فیلتر اختیاری دوره (created_at).

        start/end رشتهٔ UTC هستند (خروجی period_boundaries). بدون آرگومان
        = همهٔ لینک‌ها.
        """
        sql = "SELECT channel_msg_range FROM uploads"
        conditions = []
        params: list = []
        if start is not None:
            conditions.append("created_at >= ?")
            params.append(start)
        if end is not None:
            conditions.append("created_at < ?")
            params.append(end)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)

        with self.connect() as connection:
            rows = connection.execute(sql, tuple(params)).fetchall()

        return [row[0] for row in rows]
