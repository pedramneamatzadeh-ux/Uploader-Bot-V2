"""R44 — ابزار خط فرمان مدیریت API فقط‌خواندنی.

    python -m bot.api.cli init                     # ساخت جدول‌ها + تریگرها + baseline
    python -m bot.api.cli token-create --label popmeta
    python -m bot.api.cli token-list
    python -m bot.api.cli token-revoke <token_id>
    python -m bot.api.cli channels
    python -m bot.api.cli serve [--host 127.0.0.1] [--port 8099]

* توکن خام فقط **یک‌بار** پس از `token-create` چاپ می‌شود؛ در دیتابیس
  فقط هش PBKDF2 ذخیره می‌شود.
* هیچ مقدار محرمانه‌ای در کد یا مخزن نیست؛ مسیر دیتابیس از
  `PPMETA_API_DB` (یا `--db`) خوانده می‌شود.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys

from . import server as api_server
from . import store


def _storage(args) -> store.Storage:
    path = args.db or os.getenv("PPMETA_API_DB", "").strip() or api_server.DEFAULT_DB
    if not os.path.isfile(path):
        raise SystemExit(f"فایل دیتابیس پیدا نشد: {path}")
    return store.Storage(path)


def _db_object(path: str):
    """یک Database کامل برای اجرای اسکیما (نوشتن فقط روی جدول‌های API)."""
    from ..database import Database

    database = Database(path)
    database.init()
    return database


def cmd_init(args) -> int:
    storage = _storage(args)
    database = _db_object(storage.path)
    store.ensure_api_schema(database)
    seeded = store.seed_change_baseline(database)
    print(f"✅ اسکیمای API آماده است ({storage.path})")
    print(f"📌 baseline برای {seeded} رکورد قدیمی ثبت شد (idempotent).")
    return 0


def cmd_token_create(args) -> int:
    storage = _storage(args)
    database = _db_object(storage.path)
    store.ensure_api_schema(database)
    raw, info = store.create_token(storage, label=args.label or "")
    print("🔑 توکن تازه (فقط همین‌بار نمایش داده می‌شود؛ جای امن ذخیره کن):")
    print(raw)
    print(json.dumps(info, ensure_ascii=False))
    return 0


def cmd_token_list(args) -> int:
    storage = _storage(args)
    database = _db_object(storage.path)
    store.ensure_api_schema(database)
    print(json.dumps(store.list_tokens(storage), ensure_ascii=False, indent=2))
    return 0


def cmd_token_revoke(args) -> int:
    storage = _storage(args)
    database = _db_object(storage.path)
    store.ensure_api_schema(database)
    ok = store.revoke_token(storage, args.token_id)
    print("✅ توکن لغو شد." if ok else "⚠️ توکن پیدا نشد یا قبلاً لغو شده بود.")
    return 0 if ok else 1


def cmd_channels(args) -> int:
    storage = _storage(args)
    channels = store.list_channels(storage, api_server._config())
    unknown = store.unknown_channels(storage, api_server._config())
    print(json.dumps({"channels": channels, "unknown_channels": unknown},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_serve(args) -> int:
    if args.host:
        os.environ["PPMETA_API_HOST"] = args.host
    if args.port:
        os.environ["PPMETA_API_PORT"] = str(args.port)
    if args.db:
        os.environ["PPMETA_API_DB"] = args.db
    return api_server.main()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m bot.api.cli",
        description="مدیریت API فقط‌خواندنی آپلودر برای POPMeta-Bot",
    )
    parser.add_argument("--db", help="مسیر uploads.db (پیش‌فرض: PPMETA_API_DB)")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="ساخت جدول‌ها/تریگرها + baseline")

    p = sub.add_parser("token-create", help="ساخت توکن تازه")
    p.add_argument("--label", default="", help="برچسب (مثلاً popmeta)")

    sub.add_parser("token-list", help="فهرست توکن‌ها (بدون مقدار خام)")

    p = sub.add_parser("token-revoke", help="لغو توکن")
    p.add_argument("token_id")

    sub.add_parser("channels", help="نمایش کانال‌ها از دید API")

    p = sub.add_parser("serve", help="اجرای سرور API")
    p.add_argument("--host")
    p.add_argument("--port", type=int)
    return parser


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s - %(levelname)s - %(message)s")
    args = build_parser().parse_args(argv)
    handlers = {
        "init": cmd_init,
        "token-create": cmd_token_create,
        "token-list": cmd_token_list,
        "token-revoke": cmd_token_revoke,
        "channels": cmd_channels,
        "serve": cmd_serve,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
