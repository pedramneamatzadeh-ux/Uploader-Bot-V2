# -*- coding: utf-8 -*-
"""R53: اجرای درون‌پروسه‌ای + نگهبان (watchdog) سرور API فقط‌خواندنی.

مشکل گزارش‌شدهٔ کاربر: «API هر از گاهی قطع می‌شد و با زدن «تست اتصال»
درست می‌شد؛ الان دو روز است تست هم «اتصال برقرار نشد» می‌دهد.»

ریشه‌ها:
* سرور API یا جداگانه اجرا می‌شد (`python3 -m bot.api.cli serve`) یا فقط
  با زدن «تست اتصال» درون ربات بالا می‌آمد؛ اگر می‌مُرد هیچ‌کس دوباره
  بالا نمی‌آورد.
* «تست اتصال» هر بار یک سرور **جدید** می‌ساخت (بدون state) و اگر پورت
  اشغال ولی بی‌پاسخ بود، فقط پیام مبهم «اتصال برقرار نشد» می‌داد.

راه‌حل R53:
* `ensure_running()` — idempotent: اگر /healthz پاسخ می‌دهد هیچ کاری
  نمی‌کند؛ اگر نه و پورت آزاد است، سرور را درون پروسه بالا می‌آورد.
* `start_watchdog()` — ترد پس‌زمینه که هر ۳۰ ثانیه سلامت را چک و در
  صورت مرگ، سرور را دوباره راه‌اندازی می‌کند (با لاگ).
* وضعیت دقیق برای پیام «تست اتصال» (سالم / راه‌اندازی‌شده / پورت اشغال
  ولی بی‌پاسخ / خطای دقیق).
"""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

from . import server as api_server

logger = logging.getLogger("bot.api.runner")

_LOCK = threading.Lock()
_STATE: Dict[str, Any] = {
    "server": None,
    "thread": None,
    "started_at": None,
    "last_error": None,
    "restarts": 0,
}
_WATCHDOG_STARTED = False
WATCHDOG_INTERVAL = 30.0


def _probe_host(host: str) -> str:
    """هاستِ قابل اتصال برای پروب (0.0.0.0 ⇒ 127.0.0.1)."""
    host = (host or "127.0.0.1").strip()
    return "127.0.0.1" if host in ("0.0.0.0", "::", "") else host


def health_check(host: Optional[str] = None, port: Optional[int] = None,
                 timeout: float = 3.0) -> Tuple[bool, str]:
    """GET /healthz — (سالم؟، خطا)."""
    settings = api_server.load_settings()
    host = _probe_host(host or settings["host"])
    port = int(port if port is not None else settings["port"])
    url = f"http://{host}:{port}/healthz"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            ok = response.status == 200
            return ok, "" if ok else f"/healthz → HTTP {response.status}"
    except urllib.error.HTTPError as err:
        return False, f"/healthz → HTTP {err.code}"
    except Exception as err:      # noqa: BLE001 — پیام دقیق برای کاربر
        return False, _net_error_text(err)


def _net_error_text(err: Exception) -> str:
    """R53: خطای شبکه ⇒ فارسیِ روشن (به‌جای متن خام انگلیسی)."""
    reason = getattr(err, "reason", None)
    text = f"{err} {reason or ''}".lower()
    if "refused" in text:
        return "اتصال رد شد (connection refused) — سروری روی این پورت نیست"
    if "timed out" in text or "timeout" in text:
        return "پاسخی نرسید (timeout) — سرور گیر کرده یا فایروال راه را بسته"
    if "name or service not known" in text or "getaddrinfo" in text:
        return "نام دامنه پیدا نشد (DNS) — آدرس را بررسی کن"
    if "certificate" in text or "ssl" in text:
        return "خطای SSL/گواهی — آدرس https را بررسی کن"
    return f"پاسخی نرسید ({err})"


def is_running() -> bool:
    """آیا سرور درون‌پروسه‌ای ما زنده است؟"""
    thread = _STATE.get("thread")
    server = _STATE.get("server")
    return bool(server is not None and thread is not None and thread.is_alive())


def ensure_running(
    host: Optional[str] = None,
    port: Optional[int] = None,
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    """R53: سرور API را در صورت نیاز بالا می‌آورد (idempotent).

    خروجی:
        {"running": bool, "healthy": bool, "started": bool,
         "restarted": bool, "port": int, "host": str, "error": str}
    """
    settings = api_server.load_settings()
    host = (host or settings["host"]).strip()
    port = int(port if port is not None else settings["port"])
    probe_host = _probe_host(host)

    healthy, err = health_check(probe_host, port)
    if healthy:
        return {
            "running": True, "healthy": True, "started": False,
            "restarted": False, "host": host, "port": port, "error": "",
        }

    with _LOCK:
        healthy, err = health_check(probe_host, port)
        if healthy:      # در همین فاصله بالا آمده (مثلاً سرور جداگانه)
            return {
                "running": True, "healthy": True, "started": False,
                "restarted": False, "host": host, "port": port, "error": "",
            }

        was_alive = is_running()
        # سرور مردهٔ خودمان را جمع کن
        if _STATE.get("server") is not None and not is_running():
            try:
                _STATE["server"].server_close()
            except Exception:      # noqa: BLE001
                pass
            _STATE["server"] = None
            _STATE["thread"] = None

        recovered_pids: list = []
        try:
            server = api_server.build_server(host, port, db_path)
        except ModuleNotFoundError:
            _STATE["last_error"] = "پکیج bot.api در نصب موجود نیست"
            return {
                "running": False, "healthy": False, "started": False,
                "restarted": False, "host": host, "port": port,
                "error": _STATE["last_error"],
            }
        except OSError as exc:
            # پورت اشغال ولی /healthz بی‌پاسخ — پروسهٔ دیگری گرفته است.
            # ۲.۰.۳: اگر گیرنده سرور جداگانهٔ خودمان
            # (`python3 -m bot.api.cli serve` قدیمی/نیمه‌جان که /healthz
            # پاسخ درست نمی‌دهد، مثلاً HTTP 404) باشد، خودش بسته می‌شود
            # و سرور داخلی بالا می‌آید — دیگر از مالک نمی‌خواهیم دستی
            # پروسه بکشد. تلاش حداکثر هر ۶۰ ثانیه یک‌بار (نگهبان ۳۰ثانیه‌ای).
            killed: list = []
            last_try = float(_STATE.get("last_stale_recovery_at") or 0)
            if time.time() - last_try >= 60:
                _STATE["last_stale_recovery_at"] = time.time()
                killed = _stop_stale_api_cli_processes()
                recovered_pids = killed
            if not killed:
                _STATE["last_error"] = _net_error_text(exc)
                return {
                    "running": False, "healthy": False, "started": False,
                    "restarted": False, "host": host, "port": port,
                    "error": _STATE["last_error"],
                    "port_busy": True,
                    "stale_killed": killed,
                }
            time.sleep(0.3)
            healthy_now, _err_now = health_check(probe_host, port)
            if healthy_now:
                # سرور دیگری (تازه) روی پورت پاسخ می‌دهد؛ دست نزن
                return {
                    "running": True, "healthy": True, "started": False,
                    "restarted": False, "host": host, "port": port,
                    "error": "", "stale_killed": killed,
                }
            try:
                server = api_server.build_server(host, port, db_path)
            except OSError as exc2:
                _STATE["last_error"] = _net_error_text(exc2)
                return {
                    "running": False, "healthy": False, "started": False,
                    "restarted": False, "host": host, "port": port,
                    "error": _STATE["last_error"],
                    "port_busy": True,
                    "stale_killed": killed,
                }
            except Exception as exc2:      # noqa: BLE001
                _STATE["last_error"] = str(exc2)
                return {
                    "running": False, "healthy": False, "started": False,
                    "restarted": False, "host": host, "port": port,
                    "error": str(exc2),
                    "stale_killed": killed,
                }
            # ساخت موفق ⇒ ادامهٔ راه‌اندازی ترد پایین (fallthrough)
        except Exception as exc:      # noqa: BLE001
            _STATE["last_error"] = str(exc)
            return {
                "running": False, "healthy": False, "started": False,
                "restarted": False, "host": host, "port": port,
                "error": str(exc),
            }

        thread = threading.Thread(
            target=_serve_forever_safe,
            args=(server,),
            daemon=True,
            name="popmeta-api",
        )
        thread.start()
        _STATE["server"] = server
        _STATE["thread"] = thread
        _STATE["started_at"] = time.time()
        if was_alive:
            _STATE["restarts"] += 1
        _STATE["last_error"] = None

    # صبر کوتاه برای بالا آمدن سوکت
    for _ in range(10):
        healthy, err = health_check(probe_host, port, timeout=1.0)
        if healthy:
            return {
                "running": True, "healthy": True, "started": True,
                "restarted": bool(was_alive), "host": host, "port": port,
                "error": "", "stale_killed": recovered_pids,
            }
        time.sleep(0.1)

    _STATE["last_error"] = err or "سرور بالا آمد ولی پاسخ نمی‌دهد"
    return {
        "running": True, "healthy": False, "started": True,
        "restarted": bool(was_alive), "host": host, "port": port,
        "error": _STATE["last_error"], "stale_killed": recovered_pids,
    }


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def _stop_stale_api_cli_processes() -> list:
    """۲.۰.۳: بستن پروسه‌های جداگانهٔ `python3 -m bot.api.cli serve`.

    روی هاست لینوکسی از `/proc` پیدا می‌شوند؛ فقط پروسه‌هایی که خطِ
    فرمانشان `bot.api.cli` دارد، متعلق به همین کاربرند و خودِ ربات
    نیستند هدف قرار می‌گیرند (اول SIGTERM، بعد از مهلت کوتاه SIGKILL).
    خروجی: لیست PIDهای هدف‌گرفته‌شده. روی سیستم‌های دیگر بی‌اثر است.
    """
    killed: list = []
    try:
        my_pid = os.getpid()
        my_uid = os.getuid() if hasattr(os, "getuid") else None
        candidates: list = []
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            pid = int(entry)
            if pid == my_pid:
                continue
            try:
                if (
                    my_uid is not None
                    and os.stat(f"/proc/{pid}").st_uid != my_uid
                ):
                    continue
                with open(f"/proc/{pid}/cmdline", "rb") as handle:
                    cmdline = (
                        handle.read()
                        .replace(b"\x00", b" ")
                        .decode("utf-8", "ignore")
                    )
            except OSError:
                continue
            if "bot.api.cli" in cmdline:
                candidates.append(pid)
        for pid in candidates:
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
            killed.append(pid)
        for _ in range(20):
            if not any(_pid_alive(pid) for pid in killed):
                break
            time.sleep(0.1)
        for pid in killed:
            if _pid_alive(pid):
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        if killed:
            logger.warning(
                "۲.۰.۳: پروسهٔ جداگانهٔ سرور API (bot.api.cli) بسته شد: %s",
                killed,
            )
    except Exception:      # noqa: BLE001 — بازیابی هرگز نگهبان را نمی‌کشد
        logger.debug("بستن پروسهٔ جداگانهٔ API ممکن نشد", exc_info=True)
        return []
    return killed


def _serve_forever_safe(server: Any) -> None:
    """serve_forever با لاگِ خطا — مرگ ترد بی‌صدا نماند (R53)."""
    try:
        server.serve_forever()
    except Exception:      # noqa: BLE001
        logger.exception("سرور API با خطا متوقف شد (watchdog دوباره بالا می‌آورد).")
    finally:
        try:
            server.server_close()
        except Exception:      # noqa: BLE001
            pass


def start_watchdog(interval: float = WATCHDOG_INTERVAL) -> bool:
    """R53: نگهبان پس‌زمینه — هر چند ثانیه سلامت API را چک می‌کند.

    idempotent؛ اگر یک‌بار شروع شده باشد دوباره ساخته نمی‌شود.
    خروجی: آیا همین حالا شروع شد؟
    """
    global _WATCHDOG_STARTED
    if _WATCHDOG_STARTED:
        return False
    _WATCHDOG_STARTED = True

    def _loop() -> None:
        logger.info("نگهبان API روشن شد (هر %s ثانیه).", int(interval))
        while True:
            time.sleep(interval)
            try:
                result = ensure_running()
                if result.get("restarted") or result.get("started"):
                    logger.warning(
                        "R53: سرور API دوباره راه‌اندازی شد (پورت %s).",
                        result.get("port"),
                    )
                elif not result.get("healthy") and result.get("error"):
                    # فقط وقتی خودمان مسئولیم لاگ پرتکرار ندهیم
                    if not result.get("port_busy"):
                        logger.debug("نگهبان API: %s", result["error"])
            except Exception:      # noqa: BLE001 — نگهبان هرگز نمی‌میرد
                logger.exception("خطای نگهبان API")

    threading.Thread(
        target=_loop, daemon=True, name="popmeta-api-watchdog"
    ).start()
    return True


def status() -> Dict[str, Any]:
    """وضعیت فعلی برای نمایش در پنل «🔌 API»."""
    settings = api_server.load_settings()
    healthy, err = health_check(timeout=2.0)
    return {
        "running": is_running() or healthy,
        "healthy": healthy,
        "error": err,
        "host": settings["host"],
        "port": settings["port"],
        "restarts": _STATE.get("restarts", 0),
        "last_error": _STATE.get("last_error"),
    }
