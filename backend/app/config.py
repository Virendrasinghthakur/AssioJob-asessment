"""Settings read from environment variables (see .env.example)."""
import os


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


DATABASE_URL = os.getenv("DATABASE_URL", "")
TMS_BASE_URL = os.getenv("TMS_BASE_URL", "")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
EVAL_HOOKS_ENABLED = _bool("EVAL_HOOKS_ENABLED")
REMINDER_AFTER_MINUTES = int(os.getenv("REMINDER_AFTER_MINUTES", "30"))
HANDOFF_AFTER_MINUTES = int(os.getenv("HANDOFF_AFTER_MINUTES", "60"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "60"))
OPS_CONTACT = os.getenv("OPS_CONTACT", "")
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "")
