"""Settings read from environment variables (see .env.example).

For local runs we also read the `.env` file in the repo root. Real environment
variables win, so on Render the dashboard values are used.
"""
import os
from pathlib import Path


def _without_comment(value: str) -> str:
    """Cut a trailing `# comment` off a value from the .env file.

    A `#` starts a comment only at the very start of the value or after a
    space or tab. A `#` in the middle of a word stays, because a URL or a
    password may contain one (`https://site/#top`, `pa#ss`).
    A value in quotes is left exactly as it is.
    """
    value = value.strip()
    if value.startswith(('"', "'")):
        return value
    for position, character in enumerate(value):
        if character == "#" and (position == 0 or value[position - 1] in " \t"):
            return value[:position].strip()
    return value


def _parse_env_line(line: str) -> tuple[str, str] | None:
    """One line of the .env file as (name, value); None for a blank line or a comment."""
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    name, value = line.split("=", 1)
    return name.strip(), _without_comment(value)


def _load_env_file() -> None:
    env_file = Path(__file__).resolve().parents[2] / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        parsed = _parse_env_line(line)
        if parsed is not None:
            name, value = parsed
            os.environ.setdefault(name, value)     # a real environment variable wins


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
# Optional. When set, every webhook call must carry it (see api/webhook.py).
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "").strip()


def split_origins(value: str) -> list[str]:
    """FRONTEND_ORIGIN as a list of sites. Several are separated by commas.

    Spaces and a trailing slash are removed: a browser sends its origin without
    them, and the match must be exact.
    """
    origins = [origin.strip().rstrip("/") for origin in value.split(",")]
    return [origin for origin in origins if origin]


FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "")
# Where the customer's chat page lives; used to build the link in an invite.
# The fallback is the address of `npm run dev`.
# FRONTEND_ORIGIN may list several sites: the first one is used.
CHAT_BASE_URL = (split_origins(FRONTEND_ORIGIN) or ["http://localhost:5173"])[0]

# Cost model for "cost per rescued shipment" (G1). Web chat has no per-message fee;
# on WhatsApp this would be the conversation fee.
CHANNEL_COST_PER_CONVERSATION_INR = float(os.getenv("CHANNEL_COST_PER_CONVERSATION_INR", "0"))
LLM_COST_PER_CALL_INR = float(os.getenv("LLM_COST_PER_CALL_INR", "0.01"))
