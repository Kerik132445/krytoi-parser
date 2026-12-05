from pathlib import Path
import os

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DB_PATH = Path(os.getenv("LEADS_DB_PATH", str(BASE_DIR / "leads.db"))).resolve()
STATIC_DIR = BASE_DIR / "static"
PROFILE_DIR = str(BASE_DIR / ".chrome_profile")
WA_PROFILE_DIR = str(BASE_DIR / ".wa_profile")
LOG_DIR = BASE_DIR / "logs"

DATABASE_URL = f"sqlite:///{DB_PATH.as_posix()}"

DEFAULT_DAILY_GOAL = 20
HTTP_TIMEOUT_SECONDS = 15.0
HTTP_MAX_RETRIES = 3
HTTP_BACKOFF_BASE = 0.8
RATE_LIMIT_INTERVAL_SEC = 1.0
