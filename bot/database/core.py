"""هسته: اتصال، اسکیما و migrationها."""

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

class CoreMixin:

    def __init__(self, path: str):
        self.path = path

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        # P14: اگر نوشتن دیگری قفل را نگه داشت، تا ۵ ثانیه صبر کن
        connection.execute("PRAGMA busy_timeout = 5000")
        # R14: با WAL، حالت NORMAL امن است و fsync بسیار کمتری دارد
        connection.execute("PRAGMA synchronous = NORMAL")

        try:
            yield connection
            connection.commit()
        finally:
            connection.close()

    def init(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS uploads (
                    session_id TEXT PRIMARY KEY,
                    anime_name TEXT NOT NULL,
                    season_num TEXT,
                    part_num TEXT,
                    episode_range TEXT NOT NULL,
                    quality TEXT NOT NULL,
                    channel_msg_range TEXT NOT NULL,
                    admin_id INTEGER NOT NULL,
                    status TEXT DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id INTEGER PRIMARY KEY,
                    username TEXT,
                    first_name TEXT,
                    last_name TEXT,
                    first_seen TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    last_activity TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    ongoing_notifications INTEGER DEFAULT 1
                );

                CREATE TABLE IF NOT EXISTS downloads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (session_id)
                        REFERENCES uploads(session_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS reports (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    report_text TEXT,
                    status TEXT DEFAULT 'pending',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (session_id)
                        REFERENCES uploads(session_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS ongoing_animes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    anime_name TEXT NOT NULL,
                    season_num TEXT,
                    part_num TEXT,
                    airing_day TEXT,
                    status TEXT DEFAULT 'active',
                    admin_id INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS posts (
                    post_id TEXT PRIMARY KEY,
                    post_name TEXT NOT NULL,
                    admin_id INTEGER NOT NULL,
                    status TEXT DEFAULT 'active',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS post_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id TEXT NOT NULL,
                    chat_id INTEGER NOT NULL,
                    message_id INTEGER NOT NULL,
                    message_order INTEGER NOT NULL,
                    FOREIGN KEY (post_id)
                        REFERENCES posts(post_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS post_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    post_id TEXT NOT NULL,
                    user_id INTEGER NOT NULL,
                    delivered_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (post_id)
                        REFERENCES posts(post_id)
                        ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS custom_databases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    chat_id TEXT NOT NULL,
                    created_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS anime_extra_names (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL DEFAULT 'anime',
                    anime_name TEXT NOT NULL DEFAULT '',
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    extra_name TEXT NOT NULL COLLATE NOCASE,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(
                        scope, anime_name, season_num,
                        part_num, session_id, extra_name
                    )
                );

                CREATE TABLE IF NOT EXISTS anime_display_names (
                    anime_name TEXT NOT NULL,
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    display_name TEXT NOT NULL,
                    PRIMARY KEY (anime_name, season_num, part_num)
                );

                CREATE TABLE IF NOT EXISTS link_display_names (
                    session_id TEXT PRIMARY KEY
                        REFERENCES uploads(session_id)
                        ON DELETE CASCADE,
                    display_name TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS view_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    view_type TEXT NOT NULL DEFAULT 'summary',
                    anime_name TEXT NOT NULL DEFAULT '',
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    post_id TEXT NOT NULL DEFAULT '',
                    post_name TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS file_captions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    uses INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS season_summaries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    anime_name TEXT NOT NULL,
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    summary_text TEXT NOT NULL DEFAULT '',
                    photo_file_id TEXT,
                    photo_chat_id TEXT,
                    photo_msg_id INTEGER,
                    created_by INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(anime_name, season_num, part_num)
                );

                CREATE INDEX IF NOT EXISTS idx_downloads_session
                    ON downloads(session_id);

                CREATE INDEX IF NOT EXISTS idx_reports_session
                    ON reports(session_id);

                CREATE INDEX IF NOT EXISTS idx_reports_status
                    ON reports(status);

                CREATE INDEX IF NOT EXISTS idx_ongoing_status
                    ON ongoing_animes(status);

                CREATE INDEX IF NOT EXISTS idx_post_messages_post
                    ON post_messages(post_id);

                CREATE INDEX IF NOT EXISTS idx_view_events_created
                    ON view_events(created_at);

                CREATE INDEX IF NOT EXISTS idx_view_events_user
                    ON view_events(user_id);

                -- R26: لینک پایدار هر فصل/پارت/سینمایی/OVA (پنل کاربر)
                CREATE TABLE IF NOT EXISTS group_links (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    anime_name TEXT NOT NULL,
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    anime_type TEXT NOT NULL DEFAULT '',
                    share_code TEXT NOT NULL UNIQUE,
                    status TEXT NOT NULL DEFAULT 'active',
                    panel_split INTEGER NOT NULL DEFAULT 0,
                    is_family INTEGER NOT NULL DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                -- R53: ایندکس کلید گروه (چند کد می‌توانند به یک کلید اشاره کنند)
                CREATE INDEX IF NOT EXISTS idx_group_links_key
                    ON group_links(anime_name, season_num, part_num);

                -- ۲.۰.۵: عکس اختصاصی پنل لینک فصل برای کل انیمه
                -- (به‌ازای نام واقعی؛ در نبودش بنر پیش‌فرض یونا می‌آید).
                -- عکس کانالی (chat+msg) بر file_id اولویت دارد (الگوی R33).
                CREATE TABLE IF NOT EXISTS group_panel_photos (
                    anime_name TEXT PRIMARY KEY,
                    photo_file_id TEXT,
                    photo_chat_id INTEGER,
                    photo_msg_id INTEGER,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                -- فاز ۲: پک‌های پست ویژه کانال برای پیام گاه‌به‌گاه یونا
                CREATE TABLE IF NOT EXISTS featured_packs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    is_selected INTEGER NOT NULL DEFAULT 0,
                    admin_id INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS featured_post_parts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pack_id INTEGER NOT NULL
                        REFERENCES featured_packs(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    url TEXT NOT NULL,
                    part_order INTEGER NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_featured_parts_pack
                    ON featured_post_parts(pack_id, part_order);

                -- ۲.۰.۱: پیام‌های پیشنهادِ اختصاصی هر پک (چندتا؛ تصادفی یکی
                -- می‌رود) و استیکرهای هر پک در چند دسته (همراه پیشنهاد پک
                -- یکی از استیکرها فرستاده می‌شود).
                CREATE TABLE IF NOT EXISTS featured_pack_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pack_id INTEGER NOT NULL
                        REFERENCES featured_packs(id) ON DELETE CASCADE,
                    text TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_featured_msgs_pack
                    ON featured_pack_messages(pack_id, id);

                CREATE TABLE IF NOT EXISTS featured_pack_sticker_categories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pack_id INTEGER NOT NULL
                        REFERENCES featured_packs(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS featured_pack_stickers (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category_id INTEGER NOT NULL
                        REFERENCES featured_pack_sticker_categories(id)
                        ON DELETE CASCADE,
                    pack_id INTEGER NOT NULL
                        REFERENCES featured_packs(id) ON DELETE CASCADE,
                    file_id TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_featured_stickers_pack
                    ON featured_pack_stickers(pack_id, category_id);
                CREATE INDEX IF NOT EXISTS idx_featured_stcats_pack
                    ON featured_pack_sticker_categories(pack_id, id);

                -- فاز ۴: اشتراک اعلان قسمت جدید انیمه‌های درحال پخش
                CREATE TABLE IF NOT EXISTS ongoing_subscriptions (
                    user_id INTEGER NOT NULL,
                    ongoing_id INTEGER NOT NULL
                        REFERENCES ongoing_animes(id) ON DELETE CASCADE,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (user_id, ongoing_id)
                );

                CREATE INDEX IF NOT EXISTS idx_ongoing_subs_anime
                    ON ongoing_subscriptions(ongoing_id);

                -- فاز ۳ اصلاحیه: متن دستی ادمین برای هر روز پخش (برای
                -- انیمه‌هایی که پوشش نمی‌دهیم). day خالی = «زمان مشخص نیست»
                CREATE TABLE IF NOT EXISTS season_day_notes (
                    day TEXT PRIMARY KEY,
                    note_text TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_group_links_code
                    ON group_links(share_code);

                -- فاز ب: پنل یونا (علاقه‌مندی، درخواست، پشتیبانی، پیام گاه‌به‌گاه)
                CREATE TABLE IF NOT EXISTS user_favorites (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    anime_name TEXT NOT NULL,
                    season_num TEXT NOT NULL DEFAULT '',
                    part_num TEXT NOT NULL DEFAULT '',
                    anime_type TEXT NOT NULL DEFAULT '',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(
                        user_id, anime_name, season_num,
                        part_num, anime_type
                    )
                );

                CREATE INDEX IF NOT EXISTS idx_favorites_user
                    ON user_favorites(user_id);

                CREATE TABLE IF NOT EXISTS anime_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    anime_name TEXT NOT NULL,
                    note TEXT,
                    status TEXT DEFAULT 'pending',
                    share_code TEXT,
                    handled_by INTEGER,
                    handled_by_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    handled_at TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_requests_status
                    ON anime_requests(status);

                CREATE INDEX IF NOT EXISTS idx_requests_user
                    ON anime_requests(user_id);

                CREATE TABLE IF NOT EXISTS support_tickets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    username TEXT,
                    text TEXT NOT NULL,
                    status TEXT DEFAULT 'open',
                    reply_text TEXT,
                    replied_by INTEGER,
                    replied_by_name TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    replied_at TIMESTAMP
                );

                -- نخ گفتگوی تیکت (اصلاحیه‌ی فاز ب۴): هر تیکت می‌تواند
                -- چند سؤال کاربر و چند پاسخ ادمین داشته باشد؛ پاسخ ادمین
                -- با reply_to_id به سؤال مشخص خودش وصل می‌شود تا ادمین
                -- از لیست سؤال‌ها انتخاب کند جواب کدام را بدهد.
                CREATE TABLE IF NOT EXISTS support_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id INTEGER NOT NULL,
                    sender_type TEXT NOT NULL,
                    text TEXT NOT NULL,
                    admin_id INTEGER,
                    admin_name TEXT,
                    reply_to_id INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (ticket_id)
                        REFERENCES support_tickets(id)
                        ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_tickets_status
                    ON support_tickets(status);

                CREATE INDEX IF NOT EXISTS idx_tickets_user
                    ON support_tickets(user_id);

                CREATE TABLE IF NOT EXISTS yuna_proactive_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL DEFAULT 'tip',
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                CREATE INDEX IF NOT EXISTS idx_proactive_user
                    ON yuna_proactive_log(user_id, sent_at);

                CREATE TABLE IF NOT EXISTS light_novel_votes (
                    user_id INTEGER PRIMARY KEY,
                    choice TEXT NOT NULL,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );

                """
            )

            # R14: WAL — خواندن‌ها پشت نوشتن‌ها قفل نمی‌شوند و
            # هزینهٔ fsync هر تراکنش نوشتن به‌شدت کاهش می‌یابد.
            connection.execute("PRAGMA journal_mode = WAL")

            migrations = (
                "ALTER TABLE uploads ADD COLUMN season_num TEXT",
                "ALTER TABLE uploads ADD COLUMN part_num TEXT",
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN is_ongoing INTEGER DEFAULT 0"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN ongoing_anime_id INTEGER"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN anime_type TEXT DEFAULT ''"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN channel_chat_id TEXT"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN airing_status TEXT"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN is_finished INTEGER DEFAULT 0"
                ),
                (
                    "ALTER TABLE uploads "
                    "ADD COLUMN is_bluray INTEGER DEFAULT 0"
                ),
                # R33: عکس خلاصه از کانال (جایگزین پایدار file_id)
                (
                    "ALTER TABLE season_summaries "
                    "ADD COLUMN photo_chat_id TEXT"
                ),
                (
                    "ALTER TABLE season_summaries "
                    "ADD COLUMN photo_msg_id INTEGER"
                ),
                # فاز ب: پنل یونا — opt-out پیام گاه‌به‌گاه + معرفی یک‌باره‌ی پنل
                (
                    "ALTER TABLE users "
                    "ADD COLUMN yuna_proactive INTEGER DEFAULT 1"
                ),
                (
                    "ALTER TABLE users "
                    "ADD COLUMN yuna_intro_sent INTEGER DEFAULT 0"
                ),
                # فاز ۱ اصلاحیه: تکی‌بودن نمایشی پنل فصل (بدون تغییر مدیریت)
                (
                    "ALTER TABLE group_links "
                    "ADD COLUMN panel_split INTEGER NOT NULL DEFAULT 0"
                ),
                # فاز ۲: ارجاع لاگ ارسال پست ویژه (کدام پک به کدام کاربر رفت)
                (
                    "ALTER TABLE yuna_proactive_log "
                    "ADD COLUMN ref_id TEXT"
                ),
                # فاز ۲ اصلاحیه: پک «منتخب» (برای شیوه انتخاب «فقط منتخب‌ها»)
                (
                    "ALTER TABLE featured_packs "
                    "ADD COLUMN is_selected INTEGER NOT NULL DEFAULT 0"
                ),
                # فاز ۳: روز پخش هفتگی انیمهٔ درحال پخش (شنبه…جمعه؛ خالی=نامشخص)
                "ALTER TABLE ongoing_animes ADD COLUMN airing_day TEXT",
                # فاز ۴: کلید کلی اعلان قسمت جدید برای کاربر (پیش‌فرض روشن)
                (
                    "ALTER TABLE users "
                    "ADD COLUMN ongoing_notifications INTEGER DEFAULT 1"
                ),
                # فاز ۵: پرچم «خانوادگی» روی لینک فصل + آمار بازی حدس کاربر
                (
                    "ALTER TABLE group_links "
                    "ADD COLUMN is_family INTEGER NOT NULL DEFAULT 0"
                ),
                (
                    "ALTER TABLE users "
                    "ADD COLUMN guess_score INTEGER DEFAULT 0"
                ),
                (
                    "ALTER TABLE users "
                    "ADD COLUMN guess_streak INTEGER DEFAULT 0"
                ),
                (
                    "ALTER TABLE users "
                    "ADD COLUMN guess_best INTEGER DEFAULT 0"
                ),
            )

            for migration in migrations:
                try:
                    connection.execute(migration)
                except sqlite3.OperationalError as exc:
                    # P8: فقط «ستون تکراری» بی‌ضرر است؛ بقیه خطاها لاگ شوند.
                    if "duplicate column" not in str(exc).lower():
                        logger.warning(
                            "مهاجرت %s ناموفق بود: %s", migration, exc
                        )

            # R14: ایندکس‌های سرعت — عمداً *بعد از* مهاجرت ALTER ستون‌ها
            # تا روی دیتابیس‌های قدیمی (بدون season_num و ...) هم init
            # شکست نخورد.
            connection.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_uploads_name_season_part
                    ON uploads(anime_name, season_num, part_num);

                CREATE INDEX IF NOT EXISTS idx_uploads_status
                    ON uploads(status);

                CREATE INDEX IF NOT EXISTS idx_uploads_created
                    ON uploads(created_at);

                CREATE INDEX IF NOT EXISTS idx_downloads_user
                    ON downloads(user_id);

                CREATE INDEX IF NOT EXISTS idx_downloads_date
                    ON downloads(downloaded_at);

                CREATE INDEX IF NOT EXISTS idx_summaries_name
                    ON season_summaries(anime_name);

                CREATE INDEX IF NOT EXISTS idx_display_names_name
                    ON anime_display_names(anime_name);

                CREATE INDEX IF NOT EXISTS idx_support_messages_ticket
                    ON support_messages(ticket_id, id);
                """
            )

            # --- ب۴ اصلاحیه: پرکردن نخ گفتگو از تیکت‌های قدیمی ---
            # تیکت‌های قبل از support_messages فقط یک text و حداکثر یک
            # reply_text دارند؛ همان‌ها به‌عنوان اولین سؤال/پاسخِ نخ
            # ثبت می‌شوند تا هیچ تاریخی گم نشود. idempotent است: فقط
            # تیکتِ بی‌پیام پر می‌شود (هر init دوباره صدا زده می‌شود).
            try:
                connection.executescript(
                    """
                    INSERT INTO support_messages
                        (ticket_id, sender_type, text, created_at)
                    SELECT id, 'user', text,
                           COALESCE(created_at, CURRENT_TIMESTAMP)
                    FROM support_tickets t
                    WHERE NOT EXISTS (
                        SELECT 1 FROM support_messages m
                        WHERE m.ticket_id = t.id
                    );

                    INSERT INTO support_messages
                        (ticket_id, sender_type, text, admin_id,
                         admin_name, reply_to_id, created_at)
                    SELECT t.id, 'admin', t.reply_text, t.replied_by,
                           t.replied_by_name, m.id,
                           COALESCE(t.replied_at, CURRENT_TIMESTAMP)
                    FROM support_tickets t
                    JOIN support_messages m ON m.id = (
                        SELECT MIN(id) FROM support_messages
                        WHERE ticket_id = t.id AND sender_type = 'user'
                    )
                    WHERE t.reply_text IS NOT NULL
                      AND TRIM(t.reply_text) <> ''
                      AND NOT EXISTS (
                        SELECT 1 FROM support_messages a
                        WHERE a.ticket_id = t.id
                          AND a.sender_type = 'admin'
                    );
                    """
                )
            except sqlite3.Error as exc:
                logger.warning("پرکردن نخ پشتیبانی ناموفق بود: %s", exc)

            # --- R53: حذف UNIQUE ترکیبی group_links (چند کد برای یک کلید) ---
            # قبلاً هر (نام، فصل، پارت، نوع) فقط یک کد لینک داشت و در ادغام/
            # جابه‌جایی، کد قدیمی حذف می‌شد («لینک فصل عوض شد»). حالا چند
            # کد می‌توانند به یک کلید اشاره کنند تا هیچ لینکی از کار نیفتد.
            try:
                row = connection.execute(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type='table' AND name='group_links'"
                ).fetchone()
                ddl = (row[0] or "") if row else ""
                if "UNIQUE (anime_name, season_num, part_num, anime_type)" in ddl:
                    connection.executescript(
                        """
                        BEGIN;
                        CREATE TABLE group_links_new (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            anime_name TEXT NOT NULL,
                            season_num TEXT NOT NULL DEFAULT '',
                            part_num TEXT NOT NULL DEFAULT '',
                            anime_type TEXT NOT NULL DEFAULT '',
                            share_code TEXT NOT NULL UNIQUE,
                            status TEXT NOT NULL DEFAULT 'active',
                            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                        );
                        INSERT INTO group_links_new
                            (id, anime_name, season_num, part_num,
                             anime_type, share_code, status,
                             created_at, updated_at)
                        SELECT id, anime_name, season_num, part_num,
                               anime_type, share_code, status,
                               created_at, updated_at
                        FROM group_links;
                        DROP TABLE group_links;
                        ALTER TABLE group_links_new RENAME TO group_links;
                        CREATE INDEX IF NOT EXISTS idx_group_links_code
                            ON group_links(share_code);
                        CREATE INDEX IF NOT EXISTS idx_group_links_key
                            ON group_links(anime_name, season_num, part_num);
                        COMMIT;
                        """
                    )
                    logger.info(
                        "R53: ساختار group_links به‌روز شد (چند کد برای هر کلید)."
                    )
            except sqlite3.Error as exc:      # noqa: PERF203
                logger.warning("مهاجرت group_links (R53) ناموفق بود: %s", exc)

            # --- R12-1: مهاجرت جدول نام ظاهری به سطح (نام، فصل، پارت) ---
            # ردیف‌های قدیمی (به‌ازای کل نام واقعی) با season='' و part=''
            # نگه داشته می‌شوند = «برچسب پیش‌فرض کل نام» ⇒ گروه‌بندی
            # فعلی بلافاصله بعد از مهاجرت دقیقاً مثل قبل می‌ماند.
            cols = [
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(anime_display_names)"
                ).fetchall()
            ]
            if cols and "season_num" not in cols:
                connection.execute(
                    "ALTER TABLE anime_display_names "
                    "RENAME TO anime_display_names_old"
                )
                connection.execute(
                    """
                    CREATE TABLE anime_display_names (
                        anime_name TEXT NOT NULL,
                        season_num TEXT NOT NULL DEFAULT '',
                        part_num TEXT NOT NULL DEFAULT '',
                        display_name TEXT NOT NULL,
                        PRIMARY KEY (anime_name, season_num, part_num)
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO anime_display_names "
                    "    (anime_name, season_num, part_num, display_name) "
                    "SELECT anime_name, '', '', display_name "
                    "FROM anime_display_names_old"
                )
                connection.execute(
                    "DROP TABLE anime_display_names_old"
                )

            # --- B14: افزودن part_num به جدول خلاصه داستان ---
            # خلاصهٔ هر (نام، فصل، پارت) جدا ثبت می‌شود. ردیف‌های قدیمی
            # با part_num='' نگه داشته می‌شوند = «خلاصهٔ اشتراکی فصل» و
            # تا وقتی خلاصهٔ پارت‌مشخص ثبت نشود، به‌عنوان fallback برای
            # همهٔ پارت‌ها نمایش داده می‌شوند. idها حفظ می‌شوند ⇒ لینک‌های
            # اشتراک‌گذاری sm<id> نمی‌شکنند (شرط R4).
            cols = [
                row[1]
                for row in connection.execute(
                    "PRAGMA table_info(season_summaries)"
                ).fetchall()
            ]
            if cols and "part_num" not in cols:
                connection.execute(
                    "ALTER TABLE season_summaries "
                    "RENAME TO season_summaries_old"
                )
                connection.execute(
                    """
                    CREATE TABLE season_summaries (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        anime_name TEXT NOT NULL,
                        season_num TEXT NOT NULL DEFAULT '',
                        part_num TEXT NOT NULL DEFAULT '',
                        summary_text TEXT NOT NULL DEFAULT '',
                        photo_file_id TEXT,
                        created_by INTEGER,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE(anime_name, season_num, part_num)
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO season_summaries "
                    "    (id, anime_name, season_num, part_num, "
                    "     summary_text, photo_file_id, created_by, "
                    "     created_at, updated_at) "
                    "SELECT id, anime_name, season_num, '', "
                    "       summary_text, photo_file_id, created_by, "
                    "       created_at, updated_at "
                    "FROM season_summaries_old"
                )
                connection.execute(
                    "DROP TABLE season_summaries_old"
                )

            # --- مهاجرت داده: نام کیفیت x256 → x265 (idempotent) ---
            connection.execute(
                "UPDATE uploads SET quality = '720p x265' "
                "WHERE quality = '720p x256'"
            )
            connection.execute(
                "UPDATE uploads SET quality = '1080p x265' "
                "WHERE quality = '1080p x256'"
            )

            # --- مهاجرت داده: پر کردن airing_status از روی کانال ---
            # قانون: نام دیتابیس حاوی «درحال» ⇒ درحال پخش؛
            # بقیه (اتمام پخش/سینمایی) ⇒ اتمام پخش
            for db_entry in config.DATABASES:
                status = (
                    "درحال پخش"
                    if "درحال" in db_entry["name"]
                    else "اتمام پخش"
                )
                connection.execute(
                    """
                    UPDATE uploads
                    SET airing_status = ?
                    WHERE COALESCE(channel_chat_id, '') = ?
                      AND COALESCE(airing_status, '') = ''
                    """,
                    (status, str(db_entry["chat_id"])),
                )

            # ردیف‌های بدون کانال مشخص ⇒ پیش‌فرض اولین دیتابیس env
            if config.DATABASES:
                default_entry = config.DATABASES[0]
                default_status = (
                    "درحال پخش"
                    if "درحال" in default_entry["name"]
                    else "اتمام پخش"
                )
                connection.execute(
                    """
                    UPDATE uploads
                    SET airing_status = ?
                    WHERE COALESCE(channel_chat_id, '') = ''
                      AND COALESCE(airing_status, '') = ''
                    """,
                    (default_status,),
                )

            # R44: زیرساخت API فقط‌خواندنی (فقط جدول‌های تازه + تریگر؛
            # هیچ ستونی به جدول‌های موجود اضافه نمی‌شود و داده‌های فعلی
            # دست‌نخورده می‌مانند).
            try:
                from ..api.store import ensure_api_schema, seed_change_baseline

                ensure_api_schema(connection)
                seed_change_baseline(connection)
            except Exception as err:      # noqa: BLE001 — استارت نباید بشکند
                logger.warning("آماده‌سازی API ممکن نشد: %s", err)

            # باقی‌مانده (کانال ناشناخته) ⇒ اتمام پخش
            connection.execute(
                "UPDATE uploads SET airing_status = 'اتمام پخش' "
                "WHERE COALESCE(airing_status, '') = ''"
            )

            # --- فاز ۱ / R3: انتقال یک‌باره env به settings (فقط کلیدهای غایب) ---
            self._import_env_settings(connection)

            # --- بارگذاری settings (دیتابیس) روی config؛ دیتابیس برنده است ---
            self._load_settings(connection)

        logger.info("دیتابیس بررسی و آماده شد.")

    def wal_checkpoint(self) -> None:
        """R14: محتوای فایل جانبی WAL را به فایل اصلی دیتابیس منتقل کن.

        قبل از بک‌آپِ کپی-خام فراخوانی شود تا کپی کامل باشد.
        """
        try:
            with self.connect() as connection:
                connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error as exc:
            logger.warning("wal_checkpoint ناموفق بود: %s", exc)
