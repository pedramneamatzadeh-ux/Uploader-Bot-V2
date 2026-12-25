"""پکیج دیتابیس — کلاس Database از mixinها (API بدون تغییر)."""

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

from .core import CoreMixin
from .settings import SettingsMixin
from .users import UsersMixin
from .uploads import UploadsMixin
from .display import DisplayMixin
from .groups import GroupsMixin
from .group_links import GroupLinkMixin
from .extra_names import ExtraNamesMixin
from .ongoingdb import OngoingMixin
from .postsdb import PostsMixin
from .custom_db import CustomDbMixin
from .summaries import SummariesMixin
from .captions import CaptionsMixin  # R55
from .yuna import YunaMixin  # فاز ب: پنل یونا
from .featured import FeaturedMixin  # فاز ۲: پک‌های پست ویژه


class Database(
    CoreMixin,
    SettingsMixin,
    UsersMixin,
    UploadsMixin,
    DisplayMixin,
    GroupsMixin,
    GroupLinkMixin,
    ExtraNamesMixin,
    OngoingMixin,
    PostsMixin,
    CustomDbMixin,
    SummariesMixin,
    CaptionsMixin,  # R55
    YunaMixin,  # فاز ب: پنل یونا
    FeaturedMixin,  # فاز ۲: پک‌های پست ویژه
):
    pass


db = Database(config.DB_PATH)
