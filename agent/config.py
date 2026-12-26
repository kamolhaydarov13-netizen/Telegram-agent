"""Sozlamalar .env faylidan o'qiladi."""
import os
import re
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool) -> bool:
    v = os.getenv(name)
    return default if v is None or v == "" else v.strip().lower() in ("1", "true", "yes", "ha", "on")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name) or default)
    except ValueError:
        return default


TG_API_ID = _int("TG_API_ID", 0)
TG_API_HASH = os.getenv("TG_API_HASH", "").strip()
TG_PHONE = os.getenv("TG_PHONE", "").strip()

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in re.findall(r"-?\d+", os.getenv("TELEGRAM_ADMIN_IDS", ""))}

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest").strip()

_sheet = os.getenv("GOOGLE_SHEET_URL", "").strip()
_m = re.search(r"/d/([a-zA-Z0-9_-]+)", _sheet)
GOOGLE_SHEET_ID = _m.group(1) if _m else _sheet
_cred = os.getenv("GOOGLE_CREDENTIALS_FILE", "credentials.json").strip()
GOOGLE_CREDENTIALS_FILE = Path(_cred) if Path(_cred).is_absolute() else BASE_DIR / _cred
# Muqobil usul: jadvalga ulangan Google Apps Script web app (service account shart emas)
GOOGLE_APPS_SCRIPT_URL = os.getenv("GOOGLE_APPS_SCRIPT_URL", "").strip()
GOOGLE_APPS_SCRIPT_SECRET = os.getenv("GOOGLE_APPS_SCRIPT_SECRET", "").strip()

WEB_USERNAME = os.getenv("WEB_USERNAME", "admin")
WEB_PASSWORD = os.getenv("WEB_PASSWORD", "admin123")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me")
PORT = _int("PORT", 8080)

DOWNLOAD_MEDIA = _bool("DOWNLOAD_MEDIA", True)
MAX_MEDIA_MB = _int("MAX_MEDIA_MB", 50)
SYNC_INTERVAL_MIN = _int("SYNC_INTERVAL_MIN", 60)
AUTO_EXPORT = _bool("AUTO_EXPORT", True)
AUTO_AI = _bool("AUTO_AI", True)
TIMEZONE = os.getenv("TIMEZONE", "Asia/Tashkent")

DATA_DIR = BASE_DIR / "data"
MEDIA_DIR = DATA_DIR / "media"
DB_PATH = DATA_DIR / "agent.db"
SESSION_PATH = DATA_DIR / "user"        # Telethon foydalanuvchi sessiyasi
BOT_SESSION_PATH = DATA_DIR / "bot"     # Telethon bot sessiyasi
MEDIA_DIR.mkdir(parents=True, exist_ok=True)
