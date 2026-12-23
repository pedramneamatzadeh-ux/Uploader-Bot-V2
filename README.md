# POP Anime Uploader Bot — نسخه ۲

ربات تلگرام آپلود و تحویل فایل‌های انیمه کانال POP Anime.

این ریپو از نسخه ۱ (`pedramneamatzadeh-ux/Uploader-Bot`) ساخته شده است؛ کد نسخه ۱ بدون تغییر رفتار کپی شده و توسعه‌ی نسخه ۲ روی همین پایه انجام می‌شود. اسناد و تصمیم‌ها:

- [`PROJECT_OVERVIEW.md`](PROJECT_OVERVIEW.md) — سند معرفی پروژه از دید صاحب پروژه
- [`DEVELOPMENT_LOG.md`](DEVELOPMENT_LOG.md) — لاگ پیشرفت و تصمیم‌های ثبت‌شده
- [`docs/V1_CODE_REVIEW.md`](docs/V1_CODE_REVIEW.md) — بررسی کامل کد نسخه ۱ و پیشنهادهای نسخه ۲ (حضور یونا، قابلیت‌ها، فازبندی)
- [`docs/YUNA_CHARACTER_PROFILE.md`](docs/YUNA_CHARACTER_PROFILE.md) — پرونده‌ی شخصیت یونا و شیرو
- [`docs/TEST_CHECKLIST.md`](docs/TEST_CHECKLIST.md) — چک‌لیست تست فلوهای کاربر و ادمین (خط مبنای نسخه ۲)

## اجرا

پیش‌نیاز: پایتون 3.9 به بالا.

```bash
cp .env.example .env   # مقادیر واقعی را وارد کنید (BOT_TOKEN، OWNER_ID، DATABASES)
pip install -r requirements.txt
python3 main.py
```

نکات مهم:

- فایل‌های انیمه داخل کانال‌های ذخیره‌سازی (`DATABASES`) آپلود می‌شوند؛ ربات فقط بازه‌ی آیدی پیام‌ها را نگه می‌دارد و هنگام تحویل آن‌ها را کپی می‌کند.
- بعد از اولین اجرا، تنظیمات از `.env` به دیتابیس منتقل می‌شود و پنل «⚙️ تنظیمات» مالک در ربات مرجع تغییر آن‌ها می‌شود.
- دیتابیس روی فایل `uploads.db` در ریشه‌ی پروژه است و باید روی سرور پایدار بماند؛ بک‌آپ آن با دکمه‌ی «💾 بک‌آپ» در منوی مالک گرفته می‌شود.
- نسخه‌ی دقیق کتابخانه‌ی تلگرام روی سرور را با `pip show python-telegram-bot` چک کنید (باید 22.7 یا بالاتر باشد؛ سقف `<23` در `requirements.txt` گذاشته شده است).

## ساختار

| مسیر | توضیح |
| --- | --- |
| `main.py` | نقطه‌ی شروع اجرا |
| `bot/` | کد اصلی ربات (هندلرهای کاربر و ادمین، سرویس تحویل، لایه‌ی دیتابیس SQLite) |
| `bot/api/` | سرور API فقط‌خواندنی (R44) برای POPMeta-Bot — اجرای جدا با `python3 -m bot.api.cli serve`؛ مدیریت توکن و آدرس عمومی از پنل تنظیمات («🔌 API») |
| `tools/` | ابزارهای عملیاتی سرور: `bot_fix.py` (تعمیر چیدمان پوشه‌ها)، `diag_group_link.py` (عیب‌یاب لینک فصل) |
| `assets/images/yuna/` | تصاویر یونا و شیرو (آواتار و بنر) |
| `docs/` | اسناد پروژه |

ابزارها از هر پوشه‌ای قابل اجرا هستند:

```bash
python3 tools/bot_fix.py
python3 tools/diag_group_link.py s_xxxx   # یا نام انیمه
```
