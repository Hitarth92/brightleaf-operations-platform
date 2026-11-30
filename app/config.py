import os
from pathlib import Path
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _path(name: str, default: str) -> Path:
    p = Path(os.environ.get(name, default))
    return p if p.is_absolute() else (ROOT / p).resolve()


DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://brightleaf@127.0.0.1:5432/brightleaf")
HUB_OUTBOX = _path("HUB_OUTBOX", "./runtime/hub/outbox")
HUB_INBOX = _path("HUB_INBOX", "./runtime/hub/inbox")
MASTER_DIR = _path("MASTER_DIR", "../data_package/master")
BUSINESS_ACCOUNTS_CSV = _path("BUSINESS_ACCOUNTS_CSV", "../data_package/business_accounts.csv")
MIGRATIONS_DIR = ROOT / "migrations"
AI_PROVIDER = os.environ.get("AI_PROVIDER", "mock")
POLL_SECONDS = float(os.environ.get("POLL_SECONDS", "2"))

INVOICES_DIR = _path("INVOICES_DIR", "../data_package/invoices")
UPLOAD_DIR = _path("UPLOAD_DIR", "./runtime/uploads")

# Login with roles. Off by default so the demo and the tests run without credentials; set AUTH_ENABLED=true to require login.
AUTH_ENABLED = os.environ.get("AUTH_ENABLED", "false").lower() in ("1", "true", "yes")
SESSION_HOURS = int(os.environ.get("SESSION_HOURS", "12"))
