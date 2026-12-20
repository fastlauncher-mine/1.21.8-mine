from __future__ import annotations

import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env", override=True)


def required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise RuntimeError(f"В .env не заполнено поле {name}")
    return value


DISCORD_TOKEN = required("DISCORD_TOKEN")
GUILD_ID = int(required("GUILD_ID"))
DATABASE_URL = required("DATABASE_URL")
DB_MODE = os.getenv("DB_MODE", "local").strip().lower()
TIMEZONE_NAME = os.getenv("TIMEZONE", "UTC").strip() or "UTC"
TIMEZONE = ZoneInfo(TIMEZONE_NAME)

STAFF_ROLE_IDS = {
    int(value.strip())
    for value in required("STAFF_ROLE_IDS").split(",")
    if value.strip().isdigit()
}
if not STAFF_ROLE_IDS:
    raise RuntimeError("Укажите хотя бы одну роль в STAFF_ROLE_IDS.")
