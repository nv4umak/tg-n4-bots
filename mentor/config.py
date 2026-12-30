import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

ROOT = Path(__file__).resolve().parent.parent
DOMAINS_DIR = ROOT / "domains"

GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "whisper-large-v3")
WHISPER_PROBE_MODEL = os.getenv("WHISPER_PROBE_MODEL", "whisper-large-v3-turbo")

# Comma-separated Telegram user ids allowed to use the bots (empty = anyone).
ALLOWED_USER_IDS = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

DB_PATH = Path(os.getenv("DB_PATH", "data/mentor.db"))

# How many past chat messages the mentor sees on each turn (the long-term memory is separate).
HISTORY_MESSAGES = int(os.getenv("HISTORY_MESSAGES", "12"))

# Telegram's Bot API can't download files over 20 MB.
MAX_FILE_BYTES = 20 * 1024 * 1024


def bot_token(domain: str) -> str:
    """BOT_TOKEN_<DOMAIN>, e.g. BOT_TOKEN_PUBLIC_SPEAKING. Plain BOT_TOKEN still works for public_speaking."""
    token = os.getenv(f"BOT_TOKEN_{domain.upper()}", "")
    if not token and domain == "public_speaking":
        token = os.getenv("BOT_TOKEN", "")
    return token
