"""R44 — API فقط‌خواندنی برای POPMeta-Bot.

این پکیج هیچ وابستگی بیرونی تازه‌ای ندارد (فقط stdlib) و هیچ بخشی از ربات
آپلودر آن را به‌صورت خودکار اجرا نمی‌کند؛ اجرای آن کاملاً اختیاری است:

    python -m bot.api.cli init
    python -m bot.api.cli token-create --label popmeta
    python -m bot.api.cli serve
"""

from . import store        # noqa: F401
from . import server       # noqa: F401

__all__ = ["store", "server"]
