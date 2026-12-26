"""Settings read from environment variables (see .env.example).

For local runs we also read the `.env` file in the repo root. Real environment
variables win, so on Render the dashboard values are used.
"""
import os
from pathlib import Path


def _load_env_file() -> None:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        os.environ.setdefault(name.strip(), value.strip())


def _bool(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


_load_env_file()

DATABASE_URL = os.getenv("DATABASE_URL", "")
TMS_BASE_URL = os.getenv("TMS_BASE_URL", "https://d2fx6o52qv8n2b.cloudfront.net")
TMS_API_KEY = os.getenv("TMS_API_KEY", "")
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
LLM_MODEL = os.getenv("LLM_MODEL", "")
EVAL_HOOKS_ENABLED = _bool("EVAL_HOOKS_ENABLED")
REMINDER_AFTER_MINUTES = int(os.getenv("REMINDER_AFTER_MINUTES", "30"))
HANDOFF_AFTER_MINUTES = int(os.getenv("HANDOFF_AFTER_MINUTES", "60"))
POLL_INTERVAL_SECONDS = int(os.getenv("POLL_INTERVAL_SECONDS", "300"))
OPS_CONTACT = os.getenv("OPS_CONTACT", "") or "the Dellivery support desk"
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "")
# Where the customer's chat page lives; used to build the link in an invite.
# The fallback is the address of `npm run dev`.
# FRONTEND_ORIGIN may list several sites (see cors_settings in main.py): the first one is used.
CHAT_BASE_URL = FRONTEND_ORIGIN.split(",")[0].strip().rstrip("/") or "http://localhost:5173"

# Cost model for "cost per rescued shipment" (G1). Web chat has no per-message fee;
# on WhatsApp this would be the conversation fee.
CHANNEL_COST_PER_CONVERSATION_INR = float(os.getenv("CHANNEL_COST_PER_CONVERSATION_INR", "0"))
LLM_COST_PER_CALL_INR = float(os.getenv("LLM_COST_PER_CALL_INR", "0.01"))
