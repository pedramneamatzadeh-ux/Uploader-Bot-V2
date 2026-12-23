"""R34-API — لایهٔ دادهٔ فقط‌خواندنی برای POPMeta-Bot (R44).

این ماژول **فقط می‌خواند**؛ هیچ `INSERT/UPDATE/DELETE` روی داده‌های آپلودر
نمی‌زند. سه چیز را فراهم می‌کند:

1. `ensure_api_schema(db)` — ساخت جدول‌های مخصوص API (توکن‌ها و لاگ تغییرات)
   به‌صورت **کاملاً افزایشی**: `CREATE TABLE IF NOT EXISTS` + چند تریگر که
   فقط در INSERT/UPDATE/DELETE روی `uploads` یک ردیف در لاگ می‌نویسند. هیچ
   ستونی به جدول‌های موجود اضافه نمی‌شود و هیچ ردیف فعلی دست نمی‌خورد؛
   برای داده‌های قبلی «backfill» انجام می‌شود تا از ابتدا یک وضعیت پایه
   در لاگ باشد (و تغییراتِ بعد از راه‌اندازی از همان‌جا قابل پیگیری باشد).

2. `Storage` — باز کردن فایل SQLite به‌صورت **read-only** (حالت `mode=ro`
   و `PRAGMA query_only=1`) و شمارش بازه‌های آیدی/قسمت.

3. کوئری‌های آمادهٔ کانال‌ها، آپلودها، گذشته‌نما (cursor) و فید تغییرات.

قواعد مهم:
• بازه‌های `episode_range` و `channel_msg_range` **خام** در پاسخ می‌مانند و
  فهرست تبدیل‌شده هم جدا داده می‌شود؛ ترتیب ثبت‌شده حفظ می‌شود
  (`parse_id_list` در همین پروژه ترتیب تایپ کاربر را نگه می‌دارد).
• هیچ فیلدی حدس زده نمی‌شود: مقدار نامشخص `null` یا `""` است.
• هیچ اطلاعاتی از کاربران، `admin_id`، توکن ربات یا محتوای کانال در پاسخ
  نیست.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import sqlite3
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# اسکیما (فقط جدول‌های تازه — هیچ ALTER روی جدول‌های موجود)
# ---------------------------------------------------------------------------

API_TABLES = (
    "api_tokens",
    "uploads_change_log",
    "api_read_audit",
)

API_TRIGGERS = (
    "trg_api_uploads_insert",
    "trg_api_uploads_update",
    "trg_api_uploads_delete",
)

_CHANGE_TRIGGERS_SQL = """
CREATE TRIGGER IF NOT EXISTS trg_api_uploads_insert
AFTER INSERT ON uploads
BEGIN
    INSERT INTO uploads_change_log (session_id, op, changed_at)
    VALUES (NEW.session_id, 'created', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
END;

CREATE TRIGGER IF NOT EXISTS trg_api_uploads_update
AFTER UPDATE ON uploads
WHEN OLD.status IS NOT NEW.status
  OR OLD.anime_name IS NOT NEW.anime_name
  OR COALESCE(OLD.season_num, '') <> COALESCE(NEW.season_num, '')
  OR COALESCE(OLD.part_num, '') <> COALESCE(NEW.part_num, '')
  OR OLD.episode_range IS NOT NEW.episode_range
  OR OLD.quality IS NOT NEW.quality
  OR OLD.channel_msg_range IS NOT NEW.channel_msg_range
  OR COALESCE(OLD.anime_type, '') <> COALESCE(NEW.anime_type, '')
  OR COALESCE(OLD.channel_chat_id, '') <> COALESCE(NEW.channel_chat_id, '')
  OR COALESCE(OLD.airing_status, '') <> COALESCE(NEW.airing_status, '')
  OR COALESCE(OLD.is_finished, 0) <> COALESCE(NEW.is_finished, 0)
  OR COALESCE(OLD.is_bluray, 0) <> COALESCE(NEW.is_bluray, 0)
BEGIN
    INSERT INTO uploads_change_log (session_id, op, changed_at)
    VALUES (NEW.session_id, 'updated', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
END;

CREATE TRIGGER IF NOT EXISTS trg_api_uploads_delete
AFTER DELETE ON uploads
BEGIN
    INSERT INTO uploads_change_log (session_id, op, changed_at)
    VALUES (OLD.session_id, 'deleted', strftime('%Y-%m-%dT%H:%M:%fZ', 'now'));
END;
"""


def _connection_of(target):
    """contextmanager یکسان: هم `Database` و هم `sqlite3.Connection` پذیرفته شود.

    این کار برای فراخوانی از داخل `Database.init()` لازم است؛ آنجا یک
    تراکنش باز است و باز کردن اتصال دوم باعث «database is locked» می‌شود.
    """
    if isinstance(target, sqlite3.Connection):
        @contextmanager
        def _direct():
            yield target

        return _direct()
    return target.connect()


def ensure_api_schema(target) -> None:
    """جدول‌ها و تریگرهای API را می‌سازد (idempotent و افزایشی).

    `target` می‌تواند `Database` یا یک `sqlite3.Connection` باز باشد. هیچ
    ستونی به جدول‌های موجود اضافه نمی‌شود و هیچ ردیف فعلی تغییر نمی‌کند.
    """
    with _connection_of(target) as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS api_tokens (
                id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL UNIQUE,
                label TEXT NOT NULL DEFAULT '',
                scopes TEXT NOT NULL DEFAULT 'read',
                created_at TEXT NOT NULL DEFAULT
                    (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                last_used_at TEXT,
                revoked_at TEXT
            );

            CREATE TABLE IF NOT EXISTS uploads_change_log (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                op TEXT NOT NULL,
                changed_at TEXT NOT NULL,
                details TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_uploads_change_log_seq
                ON uploads_change_log(seq);

            CREATE TABLE IF NOT EXISTS api_read_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_id TEXT,
                endpoint TEXT NOT NULL,
                status INTEGER NOT NULL,
                at TEXT NOT NULL
            );
            """
        )
        connection.executescript(_CHANGE_TRIGGERS_SQL)


def seed_change_baseline(target) -> int:
    """برای رکوردهای موجود (قبل از نصب API) یک ردیف «baseline» می‌سازد.

    بدون این کار، اولین فید تغییرات خالی است و POPMeta-Bot نمی‌داند از کجا
    شروع کند. فقط برای رکوردهایی اجرا می‌شود که در لاگ هیچ ردیفی ندارند؛
    بنابراین idempotent است و رکوردهای حذف‌شده را دوباره نمی‌سازد.
    """
    with _connection_of(target) as connection:
        cursor = connection.execute(
            """
            INSERT INTO uploads_change_log (session_id, op, changed_at, details)
            SELECT
                u.session_id,
                'baseline',
                COALESCE(u.created_at, strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
                '{"reason": "seeded-baseline"}'
            FROM uploads AS u
            WHERE NOT EXISTS (
                SELECT 1 FROM uploads_change_log AS l
                WHERE l.session_id = u.session_id
            )
            """
        )
        return cursor.rowcount


# ---------------------------------------------------------------------------
# ابزارهای عمومی
# ---------------------------------------------------------------------------

def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


_DIGIT_MAP = str.maketrans(
    "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"
)


def _clean_id_text(text: Any) -> str:
    """همان پاک‌سازیِ `bot.utils._clean_id_text` (بدون وابستگی به تلگرام).

    ارقام فارسی/عربی ⇒ انگلیسی، «،»⇒«,»، خط‌تیره‌های یونیکد ⇒ «-» و حذف
    فاصله‌های اطراف جداکننده‌ها; فاصلهٔ داخل عدد حفظ می‌شود.
    """
    import re as _re

    clean = str(text if text is not None else "").strip().translate(_DIGIT_MAP)
    for char in ("،", "٬"):
        clean = clean.replace(char, ",")
    for char in ("‐", "‑", "–", "—", "−"):
        clean = clean.replace(char, "-")
    clean = _re.sub(r"[ \t]*,[ \t]*", ",", clean)
    clean = _re.sub(r"[ \t]*-[ \t]*", "-", clean)
    return clean


def parse_order_list(raw: Any) -> Tuple[Optional[List[int]], bool]:
    """بازه/فهرست آیدی را با **حفظ ترتیب ثبت‌شده** به فهرست تبدیل می‌کند.

    دقیقاً همان قواعد و ترتیب `bot.utils.parse_id_list` (تکی، بازه،
    چندتایی و ترکیبی) — ولی مستقل از کتابخانهٔ تلگرام، تا API حتی در
    محیطی که ربات نصب نیست هم کار کند.

    خروجی: (فهرست یا None، معتبر بودن). اگر مقدار خالی یا نامعتبر بود،
    `None` برمی‌گردد و فیلد خام در پاسخ می‌ماند؛ هیچ جای‌گزینی حدسی انجام
    نمی‌شود.
    """
    if raw is None:
        return None, False
    text = _clean_id_text(raw)
    if not text:
        return None, False

    values: List[int] = []
    seen = set()
    for token in text.split(","):
        if not token:
            return None, False
        if "-" in token:
            parts = token.split("-")
            if len(parts) != 2:
                return None, False
            head, tail = parts
            if not (head.isdigit() and tail.isdigit()):
                return None, False
            start, end = int(head), int(tail)
            if end < start:
                return None, False
            chunk = range(start, end + 1)
        else:
            if not token.isdigit():
                return None, False
            chunk = [int(token)]
        for value in chunk:
            if value in seen:
                continue
            seen.add(value)
            values.append(value)
            if len(values) > 10_000:
                return None, False

    if not values:
        return None, False
    return values, True


def _nullify(value: Any) -> Any:
    """رشتهٔ خالی ⇒ None؛ بقیه دست‌نخورده (مقادیر نامشخص حدس زده نمی‌شوند)."""
    if isinstance(value, str):
        text = value.strip()
        return text if text else None
    return value


# ---------------------------------------------------------------------------
# ذخیره‌سازی فقط‌خواندنی
# ---------------------------------------------------------------------------

class ReadOnlyError(RuntimeError):
    """تلاش برای نوشتن در اتصال فقط‌خواندنی."""


class Storage:
    """اتصال فقط‌خواندنی به فایل SQLite آپلودر.

    • `mode=ro` حتی اگر کدی اشتباهاً UPDATE بزند، خطای «readonly» می‌دهد.
    • `query_only=1` هم به‌عنوان لایهٔ دوم.
    • جدول‌های موقت برای عملیات نوشتنِ API (توکن/لاگ) در همین فایل
      ساخته می‌شوند و از مسیر `write_connect()` انجام می‌شوند — جدا از
      اتصال خواندن.
    """

    def __init__(self, path: str, timeout: float = 5.0) -> None:
        self.path = os.path.abspath(path)
        self.timeout = timeout

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        uri = f"file:{self.path}?mode=ro"
        connection = sqlite3.connect(
            uri, uri=True, timeout=self.timeout, isolation_level=None
        )
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA query_only = 1")
            connection.execute("PRAGMA busy_timeout = 5000")
            yield connection
        finally:
            connection.close()

    # نوشتن فقط برای جدول‌های API (توکن/لاگ) — هرگز روی uploads
    @contextmanager
    def write_connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.path, timeout=self.timeout)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA busy_timeout = 5000")
            yield connection
            connection.commit()
        finally:
            connection.close()

    def record_audit(self, token_id: Optional[str], endpoint: str,
                     status: int) -> None:
        """ثبت یک ردیف در `api_read_audit` (تنها نوشتنِ زمان درخواست).

        عمداً SQL ثابت است تا هیچ مسیری برای نوشتن روی جدول‌های آپلودر از
        این کلاس وجود نداشته باشد.
        """
        with self.write_connect() as connection:
            connection.execute(
                "INSERT INTO api_read_audit (token_id, endpoint, status, at) "
                "VALUES (?, ?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))",
                (token_id, endpoint[:200], int(status)),
            )

    def prune_audit(self, days: int = 30) -> int:
        """حذف لاگ‌های قدیمی‌تر از N روز (فقط جدول API)."""
        with self.write_connect() as connection:
            cursor = connection.execute(
                "DELETE FROM api_read_audit "
                "WHERE julianday('now') - julianday(at) > ?",
                (int(days),),
            )
            return cursor.rowcount


# ---------------------------------------------------------------------------
# احراز هویت
# ---------------------------------------------------------------------------

HASH_ITERATIONS = 120_000
_TOKEN_PREFIX = "pmb_"


def _hash_token(token: str, salt: str) -> str:
    digest = hashlib.pbkdf2_hmac(
        "sha256", token.encode("utf-8"), salt.encode("utf-8"), HASH_ITERATIONS
    )
    return digest.hex()


def create_token(
    storage: Storage,
    label: str = "",
    token: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    """توکن تازه می‌سازد و **فقط هش** را ذخیره می‌کند.

    خروجی: (توکن خام — فقط یک‌بار به کاربر نشان داده می‌شود، رکورد)
    """
    import secrets

    raw = token or (_TOKEN_PREFIX + secrets.token_urlsafe(32))
    token_id = "tok_" + secrets.token_hex(6)
    salt = secrets.token_hex(16)
    stored = f"pbkdf2${HASH_ITERATIONS}${salt}${_hash_token(raw, salt)}"
    with storage.write_connect() as connection:
        connection.execute(
            """
            INSERT INTO api_tokens (id, token_hash, label, scopes)
            VALUES (?, ?, ?, 'read')
            """,
            (token_id, stored, label.strip()),
        )
    return raw, {"id": token_id, "label": label.strip(), "scopes": "read"}


def _verify_against(stored: str, token: str) -> bool:
    try:
        scheme, iterations, salt, digest = stored.split("$", 3)
    except ValueError:
        return False
    if scheme != "pbkdf2":
        return False
    try:
        rounds = int(iterations)
    except ValueError:
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256", token.encode("utf-8"), salt.encode("utf-8"), rounds
    ).hex()
    return hmac.compare_digest(computed, digest)


class AuthResult:
    __slots__ = ("ok", "token_id", "reason")

    def __init__(self, ok: bool, token_id: Optional[str] = None,
                 reason: str = "") -> None:
        self.ok = ok
        self.token_id = token_id
        self.reason = reason


def verify_token(storage: Storage, token: Optional[str]) -> AuthResult:
    """توکن bearer را بررسی می‌کند: وجود، لغو نشدن، هش صحیح."""
    if not token or not isinstance(token, str):
        return AuthResult(False, reason="missing")
    token = token.strip()
    if len(token) < 16:
        return AuthResult(False, reason="invalid")

    with storage.connect() as connection:
        rows = connection.execute(
            """
            SELECT id, token_hash, revoked_at
            FROM api_tokens
            WHERE revoked_at IS NULL
            """
        ).fetchall()

    for row in rows:
        if _verify_against(row["token_hash"], token):
            return AuthResult(True, row["id"])
    return AuthResult(False, reason="invalid")


def touch_token(storage: Storage, token_id: str) -> None:
    with storage.write_connect() as connection:
        connection.execute(
            """
            UPDATE api_tokens
            SET last_used_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ?
            """,
            (token_id,),
        )


def revoke_token(storage: Storage, token_id: str) -> bool:
    with storage.write_connect() as connection:
        cursor = connection.execute(
            """
            UPDATE api_tokens
            SET revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE id = ? AND revoked_at IS NULL
            """,
            (token_id,),
        )
        return cursor.rowcount > 0


def revoke_all_tokens(storage: Storage) -> int:
    """همهٔ توکن‌های فعال را لغو می‌کند (خروجی: تعداد)."""
    with storage.write_connect() as connection:
        cursor = connection.execute(
            """
            UPDATE api_tokens
            SET revoked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
            WHERE revoked_at IS NULL
            """
        )
        return cursor.rowcount


def active_token_count(storage: Storage) -> int:
    with storage.connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS c FROM api_tokens WHERE revoked_at IS NULL"
        ).fetchone()
    return int(row["c"] or 0)


def mark_tokens_used(storage: Storage) -> int:
    """برای دکمهٔ «تست اتصال» — شمارش توکن‌هایی که واقعاً استفاده شده‌اند."""
    with storage.connect() as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS c FROM api_tokens "
            "WHERE revoked_at IS NULL AND last_used_at IS NOT NULL"
        ).fetchone()
    return int(row["c"] or 0)


def list_tokens(storage: Storage) -> List[Dict[str, Any]]:
    with storage.connect() as connection:
        rows = connection.execute(
            """
            SELECT id, label, scopes, created_at, last_used_at, revoked_at
            FROM api_tokens
            ORDER BY created_at ASC
            """
        ).fetchall()
    return [
        {
            "id": row["id"],
            "label": row["label"],
            "scopes": row["scopes"],
            "created_at": row["created_at"],
            "last_used_at": row["last_used_at"],
            "revoked_at": row["revoked_at"],
        }
        for row in rows
    ]


# ---------------------------------------------------------------------------
# کانال‌ها
# ---------------------------------------------------------------------------

def list_channels(storage: Storage, config) -> List[Dict[str, Any]]:
    """کانال‌های دیتابیس: env (`DATABASES`) + کانال‌های سفارشی تنظیمات.

    فقط شناسهٔ عددی، نام و منبع. برای هر کانال تعداد رکوردها و بازهٔ
    زمانی ثبت از همان `uploads` شمرده می‌شود (عددی، بدون حدس).
    """
    channels: Dict[str, Dict[str, Any]] = {}

    for entry in getattr(config, "DATABASES", []) or []:
        key = str(entry.get("chat_id", "")).strip()
        if not key:
            continue
        channels[key] = {
            "chat_id": key,
            "id": None,
            "name": entry.get("name") or "",
            "source": "env",
        }

    try:
        with storage.connect() as connection:
            rows = connection.execute(
                "SELECT id, name, chat_id, created_at FROM custom_databases "
                "ORDER BY id ASC"
            ).fetchall()
    except sqlite3.DatabaseError:
        rows = []

    for row in rows:
        key = str(row["chat_id"] or "").strip()
        if not key:
            continue
        # کانال env اولویت دارد (نام و id آن پایدارتر است)
        if key in channels:
            channels[key].setdefault("custom_id", row["id"])
            continue
        channels[key] = {
            "chat_id": key,
            "id": row["id"],
            "name": row["name"] or "",
            "source": "settings",
        }

    with storage.connect() as connection:
        stats = {
            str(row["channel_chat_id"]): row
            for row in connection.execute(
                """
                SELECT
                    COALESCE(channel_chat_id, '') AS channel_chat_id,
                    COUNT(*) AS total,
                    SUM(CASE WHEN COALESCE(status, 'active') = 'active'
                             THEN 1 ELSE 0 END) AS active,
                    MIN(created_at) AS first_created_at,
                    MAX(created_at) AS last_created_at
                FROM uploads
                GROUP BY COALESCE(channel_chat_id, '')
                """
            ).fetchall()
        }

    result = []
    for key, info in channels.items():
        row = stats.get(key)
        result.append(
            {
                "chat_id": key,
                "custom_database_id": info.get("id"),
                "name": info.get("name") or "",
                "source": info["source"],
                "records": int(row["total"]) if row else 0,
                "active_records": int(row["active"] or 0) if row else 0,
                "first_created_at": row["first_created_at"] if row else None,
                "last_created_at": row["last_created_at"] if row else None,
            }
        )
    result.sort(key=lambda item: (item["name"] or "", item["chat_id"]))
    return result


def unknown_channels(storage: Storage, config) -> List[Dict[str, Any]]:
    """کانال‌هایی که در `uploads` هست ولی در env/تنظیمات تعریف نشده‌اند."""
    known = {
        str(entry.get("chat_id", "")).strip()
        for entry in (getattr(config, "DATABASES", []) or [])
    }
    try:
        with storage.connect() as connection:
            known.update(
                str(row["chat_id"]).strip()
                for row in connection.execute(
                    "SELECT chat_id FROM custom_databases"
                ).fetchall()
            )
    except sqlite3.DatabaseError:
        pass

    with storage.connect() as connection:
        rows = connection.execute(
            """
            SELECT COALESCE(channel_chat_id, '') AS channel_chat_id,
                   COUNT(*) AS total
            FROM uploads
            GROUP BY COALESCE(channel_chat_id, '')
            """
        ).fetchall()

    return [
        {"chat_id": str(row["channel_chat_id"]), "records": int(row["total"]),
         "source": "uploads"}
        for row in rows
        if str(row["channel_chat_id"]).strip() not in known
    ]


# ---------------------------------------------------------------------------
# آپلودها
# ---------------------------------------------------------------------------

UPLOAD_COLUMNS = (
    "session_id, anime_name, season_num, part_num, episode_range, quality, "
    "channel_msg_range, COALESCE(status, 'active') AS status, created_at, "
    "anime_type, channel_chat_id, airing_status, "
    "COALESCE(is_finished, 0) AS is_finished, "
    "COALESCE(is_bluray, 0) AS is_bluray"
)


def present_upload(row: sqlite3.Row) -> Dict[str, Any]:
    """یک ردیف دیتابیس را به قالب عمومی API تبدیل می‌کند.

    • `session_id` همان «شناسهٔ یکتای رکورد آپلود» است.
    • `episodes` و `channel_message_ids` فهرست تبدیل‌شده با ترتیب ثبت‌شده
      هستند و مقدار خام (`episode_range_raw` / `channel_msg_range_raw`)
      همیشه کنارشان می‌ماند.
    • هیچ مقدار حدسی تولید نمی‌شود؛ فیلد نامشخص `null` است.
    """
    episodes, episodes_ok = parse_order_list(row["episode_range"])
    message_ids, messages_ok = parse_order_list(row["channel_msg_range"])

    chat_id = _nullify(row["channel_chat_id"])
    return {
        "id": row["session_id"],
        "status": row["status"] or "active",
        "channel_chat_id": str(chat_id) if chat_id is not None else None,
        "anime_name": row["anime_name"],
        "season_num": _nullify(row["season_num"]),
        "part_num": _nullify(row["part_num"]),
        "anime_type": _nullify(row["anime_type"]),
        "quality": row["quality"],
        "episode_range_raw": _nullify(row["episode_range"]),
        "episodes": episodes,
        "episodes_parse_ok": episodes_ok,
        "episode_count": len(episodes) if episodes else None,
        "channel_msg_range_raw": _nullify(row["channel_msg_range"]),
        "channel_message_ids": message_ids,
        "channel_messages_parse_ok": messages_ok,
        "channel_message_count": len(message_ids) if message_ids else None,
        "airing_status": _nullify(row["airing_status"]),
        "is_finished": bool(row["is_finished"]),
        "is_bluray": bool(row["is_bluray"]),
        "created_at": row["created_at"],
        "updated_at": None,  # در ساختار فعلی ستون updated_at برای uploads نیست
    }


def _encode_cursor(row: sqlite3.Row) -> str:
    payload = json.dumps(
        {"c": row["created_at"], "s": row["session_id"]},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(payload).decode("ascii")


def _decode_cursor(cursor: str) -> Optional[Tuple[str, str]]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8")
        data = json.loads(raw)
        created, session_id = data["c"], data["s"]
        if not isinstance(created, str) or not isinstance(session_id, str):
            return None
        return created, session_id
    except Exception:       # noqa: BLE001 — ورودی کاربر است
        return None


class CursorError(ValueError):
    pass


def list_uploads(
    storage: Storage,
    limit: int = 50,
    cursor: Optional[str] = None,
    channel_chat_id: Optional[str] = None,
    status: Optional[str] = None,
    quality: Optional[str] = None,
    anime_name: Optional[str] = None,
    since: Optional[str] = None,
) -> Dict[str, Any]:
    """فهرست رکوردهای آپلود با صفحه‌بندی کلید-محور (keyset).

    ترتیب: `created_at ASC, session_id ASC` (پایدار و بدون پرش/تکرار حتی
    وقتی رکورد تازه اضافه می‌شود). `cursor` همان `next_cursor` پاسخ قبلی
    است.
    """
    params: List[Any] = []
    where = ["1 = 1"]

    if channel_chat_id is not None:
        where.append("COALESCE(channel_chat_id, '') = ?")
        params.append(str(channel_chat_id))
    if status is not None:
        where.append("COALESCE(status, 'active') = ?")
        params.append(status)
    if quality is not None:
        where.append("quality = ?")
        params.append(quality)
    if anime_name is not None:
        where.append("anime_name = ?")
        params.append(anime_name)
    if since is not None:
        where.append("created_at >= ?")
        params.append(since)

    if cursor:
        decoded = _decode_cursor(cursor)
        if not decoded:
            raise CursorError("bad_cursor")
        created, session_id = decoded
        where.append(
            "(created_at > ? OR (created_at = ? AND session_id > ?))"
        )
        params.extend([created, created, session_id])

    sql = (
        f"SELECT {UPLOAD_COLUMNS} FROM uploads WHERE "
        + " AND ".join(where)
        + " ORDER BY created_at ASC, session_id ASC LIMIT ?"
    )
    params.append(int(limit) + 1)

    with storage.connect() as connection:
        rows = connection.execute(sql, tuple(params)).fetchall()

    has_more = len(rows) > limit
    page = rows[:limit]
    items = [present_upload(row) for row in page]
    next_cursor = _encode_cursor(page[-1]) if has_more and page else None

    total = None
    if not cursor:
        count_where = " AND ".join(where)
        with storage.connect() as connection:
            total = connection.execute(
                f"SELECT COUNT(*) AS c FROM uploads WHERE {count_where}",
                tuple(params[:-1]),
            ).fetchone()["c"]

    return {
        "items": items,
        "pagination": {
            "limit": int(limit),
            "returned": len(items),
            "has_more": has_more,
            "next_cursor": next_cursor,
            "total": int(total) if total is not None else None,
        },
    }


def get_upload(storage: Storage, session_id: str) -> Optional[Dict[str, Any]]:
    with storage.connect() as connection:
        row = connection.execute(
            f"SELECT {UPLOAD_COLUMNS} FROM uploads WHERE session_id = ?",
            (session_id,),
        ).fetchone()
    return present_upload(row) if row else None


# ---------------------------------------------------------------------------
# فید تغییرات
# ---------------------------------------------------------------------------

def changes_feed(
    storage: Storage,
    since: int = 0,
    limit: int = 100,
) -> Dict[str, Any]:
    """تغییرات بعد از `since` (شمارهٔ ترتیبی/`seq`).

    `seq` یکدست و افزایشی است؛ کلاینت همین عدد را به‌عنوان `since` بعدی
    نگه می‌دارد. برای هر تغییر وضعیت فعلی رکورد هم ضمیمه می‌شود؛ رکورد
    حذف‌شده `record: null` دارد.
    """
    with storage.connect() as connection:
        rows = connection.execute(
            """
            SELECT seq, session_id, op, changed_at
            FROM uploads_change_log
            WHERE seq > ?
            ORDER BY seq ASC
            LIMIT ?
            """,
            (int(since), int(limit) + 1),
        ).fetchall()

    has_more = len(rows) > limit
    page = rows[:limit]

    ids = list(dict.fromkeys(row["session_id"] for row in page))
    current: Dict[str, Dict[str, Any]] = {}
    if ids:
        with storage.connect() as connection:
            for chunk_start in range(0, len(ids), 200):
                chunk = ids[chunk_start:chunk_start + 200]
                marks = ",".join("?" for _ in chunk)
                for row in connection.execute(
                    f"SELECT {UPLOAD_COLUMNS} FROM uploads "
                    f"WHERE session_id IN ({marks})",
                    tuple(chunk),
                ).fetchall():
                    current[row["session_id"]] = present_upload(row)

    changes = []
    for row in page:
        changes.append(
            {
                "seq": row["seq"],
                "action": row["op"],
                "id": row["session_id"],
                "changed_at": row["changed_at"],
                "record": current.get(row["session_id"]),
            }
        )

    with storage.connect() as connection:
        head = connection.execute(
            "SELECT COALESCE(MAX(seq), 0) AS m FROM uploads_change_log"
        ).fetchone()["m"]

    return {
        "changes": changes,
        "pagination": {
            "limit": int(limit),
            "returned": len(changes),
            "has_more": has_more,
            "next_since": changes[-1]["seq"] if changes else int(since),
            "head_seq": int(head or 0),
        },
    }
