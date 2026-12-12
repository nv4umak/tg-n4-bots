"""Public speaking coach bot for Telegram."""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import time
from html import escape
from pathlib import Path

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

from coach import config, messages
from coach.agents import AGENTS
from coach.db import DB
from coach.pipeline import coach_focus, listen
from coach.prompts import CATEGORIES, CONTEXTS
from coach.voice import AudioError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("coach")

AUDIO_EXT = {".m4a", ".mp3", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac", ".webm", ".mp4"}

# Context that only transcribes: no agents, nothing saved.
TRANSCRIPT = "transcript"
MODES = {**CONTEXTS, TRANSCRIPT: {"label": "Transcript only", "emoji": "📄"}}

# Caption words that pick the context without asking.
CAPTIONS = {"debate": "debate", "speech": "speech", "hr": "hr", "interview": "hr", "class": "class",
            "transcript": TRANSCRIPT, "transcription": TRANSCRIPT}

router = Router()
db = DB()
busy: set[int] = set()


class OnlyAllowed(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if config.ALLOWED_USER_IDS and (not user or user.id not in config.ALLOWED_USER_IDS):
            return None
        return await handler(event, data)


def context_kb():
    kb = InlineKeyboardBuilder()
    for key, c in MODES.items():
        kb.button(text=f"{c['emoji']} {c['label']}", callback_data=f"ctx:{key}")
    kb.adjust(2)
    return kb.as_markup()


def report_kb(session_id: int):
    kb = InlineKeyboardBuilder()
    kb.button(text="🔍 Details", callback_data=f"det:{session_id}")
    kb.button(text="📈 Progress", callback_data="progress")
    return kb.as_markup()


def focus_kb():
    kb = InlineKeyboardBuilder()
    for c in CATEGORIES:
        kb.button(text=f"🔁 Swap {c}", callback_data=f"swap:{c}")
    kb.adjust(1)
    return kb.as_markup()


@router.message(CommandStart())
@router.message(Command("help"))
async def start(m: Message):
    await m.answer(
        "🎙 <b>I'm your public speaking coach.</b>\n\n"
        "1️⃣ Send me a recording (m4a, voice message, mp3…), in Russian or English\n"
        "2️⃣ Pick the context: 📚 English class · ⚔️ BP debate · 🎤 Speech · 💼 HR interview · 📄 Transcript only\n"
        "3️⃣ Get the transcript as a file, then a message from each agent:\n"
        "✂️ Conciseness · 🏗 Structure · 🔤 English tutor · 🎙 Speech coach\n"
        "4️⃣ Get <b>1 focus</b> per category for this week: communication, language, content\n\n"
        "Each new recording checks whether your focus is fixed. "
        f"{config.SOLVE_STREAK} clean recordings in a row = 🏆 solved.\n\n"
        "💡 Tip: add <code>class</code>, <code>debate</code>, <code>speech</code>, <code>hr</code> or <code>transcript</code> as the caption to skip the question.\n\n"
        "/focus · this week's focus\n/progress · what you've solved"
    )


@router.message(Command("focus"))
async def focus_cmd(m: Message):
    await m.answer(messages.focus_overview(db, m.from_user.id), reply_markup=focus_kb())


@router.message(Command("progress"))
async def progress_cmd(m: Message):
    await m.answer(messages.progress(db, m.from_user.id))


def _audio_of(m: Message):
    if m.audio:
        return m.audio, m.audio.file_name or "audio.m4a"
    if m.voice:
        return m.voice, "voice.ogg"
    if m.document:
        name = m.document.file_name or ""
        mime = m.document.mime_type or ""
        if mime.startswith("audio/") or Path(name).suffix.lower() in AUDIO_EXT:
            return m.document, name or "audio.m4a"
    return None, None


@router.message(F.audio | F.voice | F.document)
async def got_audio(m: Message, state: FSMContext, bot: Bot):
    media, name = _audio_of(m)
    if not media:
        await m.answer("That doesn't look like audio. Send an m4a, mp3, ogg or a voice message 🎙")
        return
    if media.file_size and media.file_size > config.MAX_FILE_BYTES:
        await m.answer("😬 Telegram lets bots download files only up to 20 MB. Trim or compress the recording, then send it again.")
        return

    await state.update_data(file_id=media.file_id, file_name=name)
    caption = re.findall(r"[a-z]+", (m.caption or "").lower())
    ctx = next((CAPTIONS[w] for w in caption if w in CAPTIONS), None)
    if ctx:
        status = await m.answer("⏳ Got it…")
        await run_analysis(status, m.from_user.id, ctx, state, bot)
    else:
        await m.answer("Got it 👂 What was this?", reply_markup=context_kb())


@router.callback_query(F.data.startswith("ctx:"))
async def chose_context(cb: CallbackQuery, state: FSMContext, bot: Bot):
    ctx = cb.data.split(":", 1)[1]
    await cb.answer()
    await cb.message.edit_text(f"{MODES[ctx]['emoji']} {MODES[ctx]['label']}. ⏳ Starting…")
    await run_analysis(cb.message, cb.from_user.id, ctx, state, bot)


async def run_analysis(status: Message, user_id: int, ctx: str, state: FSMContext, bot: Bot):
    data = await state.get_data()
    if not data.get("file_id"):
        await status.edit_text("I lost the file 🙈 Please send it again.")
        return
    if user_id in busy:
        await status.edit_text("⏳ I'm still analysing your previous recording. Send this one again in a minute.")
        return
    busy.add(user_id)
    await state.clear()

    last_edit = 0.0

    async def progress(text: str):
        nonlocal last_edit
        if time.monotonic() - last_edit < 1.0:
            await asyncio.sleep(1.0)  # avoid Telegram's edit flood limits
        last_edit = time.monotonic()
        try:
            await status.edit_text(text)
        except TelegramBadRequest:
            pass

    try:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / (Path(data["file_name"]).name or "audio.m4a")
            await progress("⬇️ Downloading…")
            await bot.download(data["file_id"], destination=src, timeout=120)
            rec = await listen(src, progress, transcript_only=ctx == TRANSCRIPT)
        await status.answer_document(BufferedInputFile(
            messages.transcript_file(rec).encode(), filename=f"{src.stem}_transcript.txt"))
        if ctx != TRANSCRIPT:
            await progress("🧠 Agents are thinking…")
            await send_feedback(status, user_id, rec, ctx)
        await progress(f"✅ {MODES[ctx]['emoji']} {MODES[ctx]['label']}")
    except AudioError as ex:
        await status.edit_text(f"😕 {ex}")
    except Exception:
        log.exception("Analysis failed")
        await status.edit_text("💥 Something broke while analysing. Try again, and if it keeps happening, check the bot logs.")
    finally:
        busy.discard(user_id)


async def send_feedback(status: Message, user_id: int, rec: dict, ctx: str):
    """Run all agents at once, send one message each in a fixed order. One failure doesn't stop the rest."""
    async def focus():
        result = await coach_focus(db, user_id, rec, ctx)
        return messages.report(result), report_kb(result["session_id"])

    async def feedback(agent):
        return await agent(rec, ctx), None

    jobs = {name: asyncio.create_task(feedback(agent)) for name, agent in AGENTS.items()}
    jobs["Weekly focus"] = asyncio.create_task(focus())
    for name, job in jobs.items():
        try:
            text, kb = await job
            await status.answer(text, reply_markup=kb)
        except Exception:
            log.exception("%s failed", name)
            await status.answer(f"⚠️ {name} failed this time. Check the bot logs.")


@router.callback_query(F.data.startswith("det:"))
async def show_details(cb: CallbackQuery):
    s = db.session(int(cb.data.split(":", 1)[1]), cb.from_user.id)
    await cb.answer()
    if s:
        await cb.message.answer(messages.details(s))


@router.callback_query(F.data == "progress")
async def show_progress(cb: CallbackQuery):
    await cb.answer()
    await cb.message.answer(messages.progress(db, cb.from_user.id))


@router.callback_query(F.data.startswith("swap:"))
async def swap_focus(cb: CallbackQuery):
    cat = cb.data.split(":", 1)[1]
    f = db.active_focus(cb.from_user.id, cat)
    if not f:
        await cb.answer("No active focus there")
        return
    db.close_focus(f["id"], "dropped", None)
    await cb.answer("Swapped")
    await cb.message.answer(f"🔁 Dropped <b>{escape(f['title'])}</b>. Your next recording picks a new {cat} focus.")


async def main():
    if not config.BOT_TOKEN or not config.GROQ_API_KEY:
        raise SystemExit("Set BOT_TOKEN and GROQ_API_KEY in .env")
    bot = Bot(config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.message.outer_middleware(OnlyAllowed())
    dp.callback_query.outer_middleware(OnlyAllowed())
    dp.include_router(router)
    log.info("Coach bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
