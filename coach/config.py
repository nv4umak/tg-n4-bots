import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "whisper-large-v3")
WHISPER_PROBE_MODEL = os.getenv("WHISPER_PROBE_MODEL", "whisper-large-v3-turbo")

# "auto" = feedback in the language of the speech; or force "en" / "ru".
FEEDBACK_LANG = os.getenv("FEEDBACK_LANG", "auto")

# A focus counts as solved after this many sessions in a row judged "solved".
SOLVE_STREAK = int(os.getenv("SOLVE_STREAK", "2"))

# Comma-separated Telegram user ids allowed to use the bot (empty = anyone).
ALLOWED_USER_IDS = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

DB_PATH = Path(os.getenv("DB_PATH", "data/coach.db"))

# Telegram's Bot API can't download files over 20 MB.
MAX_FILE_BYTES = 20 * 1024 * 1024
