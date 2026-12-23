"""R44 — سرور HTTP فقط‌خواندنی برای POPMeta-Bot.

* فقط `GET` (و `HEAD`) پذیرفته می‌شود؛ هر متد دیگر `405` و هیچ‌وقت بدنه‌ای
  نوشته نمی‌شود (داده‌های آپلودر دست‌نخورده می‌مانند).
* احراز هویت: `Authorization: Bearer <token>` با توکن‌های هش‌شده و
  قابل لغو (`python -m bot.api.cli revoke …`).
* پیش‌فرض فقط روی `127.0.0.1` گوش می‌دهد (از اینترنت قابل دسترس نیست).
* برای حجم زیاد: صفحه‌بندی کلید-محور + سقف `limit`.
* هیچ توکن/آیدی کاربر/اطلاعات داخلی در پاسخ‌ها نیست.

پیش‌نیاز: `PPMETA_API_DB` مسیر فایل `uploads.db` و `PPMETA_API_HOST/PORT`.

اجرا:
    python -m bot.api.cli serve            # یا: python -m bot.api.server
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from . import store

logger = logging.getLogger("bot.api")

DEFAULT_DB = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "uploads.db",
)

MAX_LIMIT = 200
DEFAULT_LIMIT = 50
MAX_CHANGES_LIMIT = 500

# ---------------------------------------------------------------------------
# پیکربندی (همه اختیاری؛ بدون هیچ مقدار محرمانهٔ ثابت در کد)
# ---------------------------------------------------------------------------

def load_settings() -> Dict[str, Any]:
    return {
        "db_path": os.getenv("PPMETA_API_DB", "").strip() or DEFAULT_DB,
        "host": os.getenv("PPMETA_API_HOST", "127.0.0.1").strip() or "127.0.0.1",
        "port": _int_env("PPMETA_API_PORT", 8099),
        "max_limit": _int_env("PPMETA_API_MAX_LIMIT", MAX_LIMIT),
        "rate_limit_per_minute": _int_env("PPMETA_API_RATE_LIMIT", 120),
    }


def _int_env(name: str, default: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("مقدار نامعتبر برای %s: %r — پیش‌فرض %s", name, raw, default)
        return default
    return value if value > 0 else default


def _bool_env(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


# ---------------------------------------------------------------------------
# پاسخ‌ها
# ---------------------------------------------------------------------------

def error_body(code: str, message: str, **extra: Any) -> Dict[str, Any]:
    body = {"error": {"code": code, "message": message}}
    body["error"].update(extra)
    return body


def response(
    status: int,
    body: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, Dict[str, Any], Dict[str, str]]:
    return status, (body or {}), (headers or {})


class ApiHandler(BaseHTTPRequestHandler):
    server_version = "POPMetaUploaderAPI/1"
    sys_version = ""

    storage: store.Storage = None       # type: ignore[assignment]
    settings: Dict[str, Any] = {}
    limiter: "RateLimiter" = None       # type: ignore[assignment]

    # ------------------------------------------------------------------ HTTP
    def do_GET(self) -> None:            # noqa: N802 — نام stdlib
        self._handle(body=True)

    def do_HEAD(self) -> None:           # noqa: N802
        self._handle(body=False)

    def do_POST(self) -> None:           # noqa: N802
        self._method_not_allowed()

    def do_PUT(self) -> None:            # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:          # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:         # noqa: N802
        self._method_not_allowed()

    # -------------------------------------------------------------- helpers
    def _method_not_allowed(self) -> None:
        status, body, headers = response(
            405,
            error_body("method_not_allowed",
                       "این API فقط‌خواندنی است؛ فقط GET مجاز است."),
            {"Allow": "GET, HEAD"},
        )
        self._send(status, body, headers)

    def _send(
        self,
        status: int,
        body: Dict[str, Any],
        headers: Optional[Dict[str, str]] = None,
        raw: Optional[bytes] = None,
    ) -> None:
        payload = raw if raw is not None else json.dumps(
            body, ensure_ascii=False, indent=2
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if payload and self.command != "HEAD":
            self.wfile.write(payload)

    def _token(self) -> Optional[str]:
        header = self.headers.get("Authorization", "")
        if header.lower().startswith("bearer "):
            return header[7:].strip()
        # پشتیبانی از هدر اختصاصی برای پروکسی‌هایی که Authorization را
        # مصرف می‌کنند (اختیاری و مستند شده)
        return (self.headers.get("X-API-Key") or "").strip() or None

    def _audit(self, token_id: Optional[str], endpoint: str, status: int) -> None:
        try:
            self.storage.record_audit(token_id, endpoint, status)
        except Exception:       # noqa: BLE001 — لاگ نباید پاسخ را بشکند
            logger.debug("ثبت لاگ دسترسی ناموفق بود", exc_info=True)

    # --------------------------------------------------------------- routing
    def _handle(self, body: bool) -> None:
        started = time.time()
        try:
            status, payload, headers = self._route()
        except store.CursorError:
            status, payload, headers = response(
                400, error_body("bad_cursor",
                                "مقدار cursor معتبر نیست؛ آن را از پاسخ قبلی بردار.")
            )
        except Exception:       # noqa: BLE001 — خطای پیش‌بینی‌نشده
            logger.exception("خطای API")
            status, payload, headers = response(
                500, error_body("internal_error", "خطای داخلی سرور.")
            )
        if not body:
            raw = b""
        else:
            raw = None
        self._send(status, payload, headers, raw=raw)
        logger.info(
            "%s %s → %s (%dms)",
            self.command,
            urlparse(self.path).path,
            status,
            int((time.time() - started) * 1000),
        )

    def _route(self) -> Tuple[int, Dict[str, Any], Dict[str, str]]:
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        params = parse_qs(parsed.query)

        # سلامت (بدون توکن) — هیچ داده‌ای لو نمی‌دهد
        if path in ("/healthz", "/"):
            return response(200, {"ok": True, "service": "popmeta-uploader-api",
                                  "version": 1})

        auth = store.verify_token(self.storage, self._token())
        if not auth.ok:
            self._audit(None, path, 401)
            return response(
                401,
                error_body("unauthorized",
                           "توکن معتبر لازم است (Authorization: Bearer …)."),
                {"WWW-Authenticate": 'Bearer realm="popmeta"'},
            )

        if not self.limiter.allow(auth.token_id):
            self._audit(auth.token_id, path, 429)
            return response(
                429,
                error_body("rate_limited",
                           "تعداد درخواست‌ها زیاد است؛ کمی بعد دوباره تلاش کن."),
                {"Retry-After": "60"},
            )

        store.touch_token(self.storage, auth.token_id)
        token_id = auth.token_id

        try:
            if path == "/v1/channels":
                result = store.list_channels(self.storage, _config())
                unknown = store.unknown_channels(self.storage, _config())
                body = {
                    "channels": result,
                    "unknown_channels": unknown,
                    "meta": {"count": len(result)},
                }

            elif path == "/v1/uploads":
                limit = self._limit(params, DEFAULT_LIMIT)
                result = store.list_uploads(
                    self.storage,
                    limit=limit,
                    cursor=_one(params, "cursor"),
                    channel_chat_id=_one(params, "channel_chat_id"),
                    status=_one(params, "status"),
                    quality=_one(params, "quality"),
                    anime_name=_one(params, "anime_name"),
                    since=_one(params, "since"),
                )
                body = {
                    "items": result["items"],
                    "pagination": result["pagination"],
                }

            elif path.startswith("/v1/uploads/"):
                session_id = path[len("/v1/uploads/"):]
                item = store.get_upload(self.storage, session_id)
                if not item:
                    self._audit(token_id, path, 404)
                    return response(
                        404,
                        error_body("not_found", "رکورد آپلود پیدا نشد."),
                    )
                body = {"item": item}

            elif path == "/v1/changes":
                since = _one(params, "since") or "0"
                if not since.isdigit():
                    return response(
                        400,
                        error_body("bad_parameter",
                                   "since باید عدد صحیح ≥ 0 باشد."),
                    )
                result = store.changes_feed(
                    self.storage,
                    since=int(since),
                    limit=self._limit(params, 100, MAX_CHANGES_LIMIT),
                )
                body = result

            else:
                self._audit(token_id, path, 404)
                return response(
                    404,
                    error_body("not_found", "مسیر پیدا نشد.",
                               endpoints=["/v1/channels", "/v1/uploads",
                                          "/v1/uploads/{id}", "/v1/changes"]),
                )
        except store.CursorError:
            raise
        except Exception:
            self._audit(token_id, path, 500)
            raise

        self._audit(token_id, path, 200)
        return response(200, body)

    def _limit(self, params: Dict[str, list], default: int,
               maximum: int = None) -> int:
        raw = _one(params, "limit")
        cap = min(maximum or self.settings.get("max_limit", MAX_LIMIT),
                  self.settings.get("max_limit", MAX_LIMIT))
        if raw is None:
            return min(default, cap)
        try:
            value = int(raw)
        except ValueError:
            return min(default, cap)
        if value <= 0:
            return min(default, cap)
        return min(value, cap)


def _one(params: Dict[str, list], name: str) -> Optional[str]:
    values = params.get(name) or []
    if not values:
        return None
    value = (values[0] or "").strip()
    return value or None


def _config():
    """فقط برای خواندن نام کانال‌های env — بدون راه‌اندازی ربات."""
    try:
        from ..config import config
        return config
    except Exception:       # noqa: BLE001 — API بدون ربات هم باید کار کند
        class _Empty:
            DATABASES = []
        return _Empty()


# ---------------------------------------------------------------------------
# سرور
# ---------------------------------------------------------------------------

class RateLimiter:
    """محدودکنندهٔ ساده در حافظه (per-token، پنجرهٔ ۶۰ ثانیه)."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute = max(1, int(per_minute))
        self._hits: Dict[str, list] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self._lock:
            window = [t for t in self._hits.get(key, []) if now - t < 60]
            if len(window) >= self.per_minute:
                self._hits[key] = window
                return False
            window.append(now)
            self._hits[key] = window
            return True


class ApiServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def build_server(host: Optional[str] = None, port: Optional[int] = None,
                 db_path: Optional[str] = None) -> ApiServer:
    settings = load_settings()
    if db_path:
        settings["db_path"] = db_path
    if host:
        settings["host"] = host
    if port is not None:
        settings["port"] = int(port)      # 0 ⇒ انتخاب پورت آزاد توسط سیستم

    storage = store.Storage(settings["db_path"])

    handler = type(
        "BoundApiHandler",
        (ApiHandler,),
        {
            "storage": storage,
            "settings": settings,
            "limiter": RateLimiter(settings.get("rate_limit_per_minute", 120)),
        },
    )
    server = ApiServer((settings["host"], settings["port"]), handler)
    server.api_settings = settings          # type: ignore[attr-defined]
    server.storage = storage                # type: ignore[attr-defined]
    server.settings = settings              # type: ignore[attr-defined]
    return server


def main() -> int:
    settings = load_settings()
    logging.basicConfig(
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        level=logging.INFO,
    )
    if not os.path.isfile(settings["db_path"]):
        logger.error("فایل دیتابیس پیدا نشد: %s", settings["db_path"])
        return 2

    server = build_server()
    host, port = settings["host"], settings["port"]
    logger.info("POPMeta read-only API روی http://%s:%s (فقط خواندن)", host, port)
    if host not in {"127.0.0.1", "localhost", "::1"}:
        logger.warning(
            "⚠️ سرور روی %s گوش می‌دهد — مطمئن شو پشت reverse proxy و "
            "فایروال است.", host,
        )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("توقف API")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
