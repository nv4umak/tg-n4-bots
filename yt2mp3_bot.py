"""YouTube -> MP3 Telegram bot: send a video link, get the mp3 named after the video."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import FSInputFile, Message
from aiogram.utils.chat_action import ChatActionSender
from dotenv import load_dotenv
from yt_dlp import YoutubeDL
from yt_dlp.postprocessor import FFmpegExtractAudioPP
from yt_dlp.utils import DownloadError, sanitize_filename

load_dotenv()

log = logging.getLogger("yt2mp3")

BOT_TOKEN = os.getenv("BOT_TOKEN_YT2MP3") or os.getenv("bot_token_yt2mp3") or ""
# Comma-separated Telegram user ids allowed to use the bot (empty = anyone).
ALLOWED_USER_IDS = {int(x) for x in os.getenv("ALLOWED_USER_IDS", "").replace(" ", "").split(",") if x}

# Telegram bots can upload files of 50 MB at most; keep a little headroom.
MAX_MP3_BYTES = 48 * 1000 * 1000
MAX_KBPS = 192
MIN_KBPS = 32
MAX_SECONDS = MAX_MP3_BYTES * 8 // (MIN_KBPS * 1000)

YOUTUBE_URL = re.compile(
    r"(?<![\w.-])(?:https?://)?(?:(?:www|m|music)\.)?"
    r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:\S*?&)?v=|shorts/|live/|embed/))"
    r"([\w-]{11})(?![\w-])",
    re.IGNORECASE,
)

router = Router()
slots = asyncio.Semaphore(2)  # conversions running at once


class ConvertError(Exception):
    """A problem worth explaining to the user."""


@dataclass
class Mp3:
    path: Path
    title: str
    duration: int

    @property
    def filename(self) -> str:
        return f"{sanitize_filename(self.title)[:150].strip() or self.path.stem}.mp3"


def video_ids(text: str) -> list[str]:
    """Unique YouTube video ids in the text, in order."""
    return list(dict.fromkeys(YOUTUBE_URL.findall(text)))


def pick_kbps(seconds: float) -> int:
    """Best bitrate that still fits Telegram's upload limit."""
    return max(MIN_KBPS, min(MAX_KBPS, int(MAX_MP3_BYTES * 8 / max(seconds, 1) / 1000)))


def convert(video_id: str, folder: Path) -> Mp3:
    """Download a video's audio and convert it to mp3 (blocking)."""
    opts = {
        "format": "bestaudio/best",
        "outtmpl": str(folder / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "socket_timeout": 30,
        # YouTube needs a JavaScript runtime; yt-dlp uses whichever is installed.
        "js_runtimes": {"deno": {}, "node": {}},
    }
    with YoutubeDL(opts) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
        if info.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
            raise ConvertError("This is a live stream. Send the link again once the recording is ready.")
        seconds = info.get("duration") or 0
        if seconds > MAX_SECONDS:
            raise ConvertError(
                f"This video is too long: Telegram's 50 MB limit fits about {MAX_SECONDS / 3600:.1f} hours."
            )
        ydl.add_post_processor(
            FFmpegExtractAudioPP(ydl, preferredcodec="mp3", preferredquality=pick_kbps(seconds))
        )
        ydl.process_ie_result(info, download=True)

    path = folder / f"{video_id}.mp3"
    if not path.exists():
        raise RuntimeError(f"yt-dlp produced no mp3 for {video_id}")
    return Mp3(path=path, title=info.get("title") or video_id, duration=int(seconds))


def explain(ex: DownloadError) -> str:
    """Turn a yt-dlp error into one readable line."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(ex))
    text = re.sub(r"^ERROR:\s*(\[[^\]]+\]\s*[\w-]+:\s*)?", "", text)
    return text.splitlines()[0][:300] if text.strip() else "YouTube refused the download."


class OnlyAllowed(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if ALLOWED_USER_IDS and (not user or user.id not in ALLOWED_USER_IDS):
            return None
        return await handler(event, data)


@router.message(CommandStart())
@router.message(Command("help"))
async def start(m: Message):
    await m.answer("🎵 Send me a YouTube link and I'll send back the mp3.")


@router.message(F.text | F.caption)
async def got_link(m: Message, bot: Bot):
    ids = video_ids(m.text or m.caption or "")
    if not ids:
        await m.answer("Send me a YouTube video link 🔗")
        return
    for video_id in ids:
        await send_mp3(m, bot, video_id)


async def send_mp3(m: Message, bot: Bot, video_id: str):
    try:
        # The "sending file…" status is the only progress shown, so the chat holds just mp3s.
        async with ChatActionSender.upload_document(chat_id=m.chat.id, bot=bot), slots:
            with tempfile.TemporaryDirectory() as tmp:
                mp3 = await asyncio.to_thread(convert, video_id, Path(tmp))
                await m.answer_audio(
                    FSInputFile(mp3.path, filename=mp3.filename),
                    title=mp3.title,
                    duration=mp3.duration,
                    request_timeout=600,
                )
    except ConvertError as ex:
        await m.reply(f"😕 {ex}")
    except DownloadError as ex:
        log.warning("yt-dlp failed for %s: %s", video_id, ex)
        await m.reply(f"😕 Couldn't get this video: {explain(ex)}")
    except Exception:
        log.exception("Conversion failed for %s", video_id)
        await m.reply("💥 Something broke while converting. Try again, and if it keeps happening, check the bot logs.")


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not BOT_TOKEN:
        raise SystemExit("Set BOT_TOKEN_YT2MP3 in .env")
    if not shutil.which("ffmpeg"):
        raise SystemExit("ffmpeg is missing: brew install ffmpeg")
    dp = Dispatcher()
    dp.message.outer_middleware(OnlyAllowed())
    dp.include_router(router)
    log.info("YT2MP3 bot started")
    await dp.start_polling(Bot(BOT_TOKEN))


if __name__ == "__main__":
    asyncio.run(main())
