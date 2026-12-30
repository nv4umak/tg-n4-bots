"""One Telegram bot per Domain Pack, all with the same core behaviour."""

from __future__ import annotations

import asyncio
import logging
import re
import tempfile
import time
from pathlib import Path

from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import BotCommand, BufferedInputFile, CallbackQuery, Message
from aiogram.utils.chat_action import ChatActionSender
from aiogram.utils.keyboard import InlineKeyboardBuilder

from . import audio, config, views
from .domain import DomainPack, Submission
from .engine import MODES, Mentor, Reply
from .memory import Memory

log = logging.getLogger(__name__)

TALK = "talk"   # audio choice: "this is just a message to the mentor"


class OnlyAllowed(BaseMiddleware):
    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if config.ALLOWED_USER_IDS and (not user or user.id not in config.ALLOWED_USER_IDS):
            return None
        return await handler(event, data)


COMMANDS = [
    ("profile", "Your goals and competency levels"),
    ("plan", "Your learning plan"),
    ("progress", "What changed, with evidence"),
    ("practice", "Give me a task"),
    ("learn", "Explain something"),
    ("review", "Review my work"),
    ("diagnose", "Assess where I am"),
    ("reflect", "Look back at my progress"),
    ("explore", "Talk about goals and directions"),
    ("forget", "Delete everything you know about me here"),
]


def _audio_of(m: Message):
    if m.audio:
        return m.audio, m.audio.file_name or "audio.m4a"
    if m.voice:
        return m.voice, "voice.ogg"
    if m.document:
        name = m.document.file_name or ""
        if (m.document.mime_type or "").startswith("audio/") or Path(name).suffix.lower() in audio.AUDIO_EXT:
            return m.document, name or "audio.m4a"
    return None, None


def build_router(pack: DomainPack, mem: Memory) -> Router:
    router = Router(name=pack.key)
    mentor = Mentor(pack, mem)
    tools = pack.tools
    kinds = getattr(tools, "audio_kinds", {}) if tools else {}
    busy: set[int] = set()

    # --- sending ---

    async def send(target: Message, html: str, reply_markup=None):
        parts = views.split(html)
        for i, part in enumerate(parts):
            kb = reply_markup if i == len(parts) - 1 else None
            try:
                await target.answer(part, reply_markup=kb)
            except TelegramBadRequest:
                await target.answer(re.sub(r"<[^>]+>", "", part), reply_markup=kb, parse_mode=None)

    async def talk(target: Message, uid: int, text: str, *, submission: Submission | None = None,
                   mode: str | None = None) -> None:
        """Run one mentor turn and send the reply. One turn at a time per user."""
        if uid in busy:
            await target.answer("⏳ I'm still thinking about your previous message. One moment.")
            return
        busy.add(uid)
        try:
            async with ChatActionSender.typing(bot=target.bot, chat_id=target.chat.id):
                reply: Reply = await mentor.turn(uid, text, submission=submission, forced_mode=mode)
            kb = None
            if submission and submission.details and reply.attempt_id:
                kb = InlineKeyboardBuilder()
                kb.button(text="🔍 Details", callback_data=f"det:{reply.attempt_id}")
                kb.button(text="📈 Progress", callback_data="progress")
                kb = kb.as_markup()
            await send(target, views.md_to_html(reply.text), kb)
        except Exception:
            log.exception("Mentor turn failed")
            await target.answer("💥 Something broke on my side. Try again, and check the bot logs if it repeats.")
        finally:
            busy.discard(uid)

    async def talk_and_extras(target: Message, uid: int, text: str) -> None:
        """A mentor turn, plus any photos the domain makes from the same text (e.g. a workout chart)."""
        on_text = getattr(tools, "on_text", None)
        extras = asyncio.create_task(on_text(uid, text)) if on_text and uid not in busy else None
        await talk(target, uid, text)
        if not extras:
            return
        try:
            await send_photos(target, await extras)
        except Exception:
            log.exception("Domain on_text failed")

    async def send_photos(target: Message, photos) -> None:
        for fname, png, caption in photos:
            await target.answer_photo(BufferedInputFile(png, filename=fname), caption=views.e(caption) or None)

    for name in getattr(tools, "commands", {}):
        def make_tool_cmd(name: str):
            async def handler(m: Message, command: CommandObject):
                try:
                    text, photos = await tools.command(name, m.from_user.id, command.args or "")
                    if text:
                        await m.answer(views.e(text))
                    await send_photos(m, photos)
                except Exception:
                    log.exception("/%s failed", name)
                    await m.answer("💥 Something broke on my side. Try again, and check the bot logs if it repeats.")
            return handler
        router.message(Command(name))(make_tool_cmd(name))

    # --- commands ---

    @router.message(CommandStart())
    @router.message(Command("help"))
    async def start(m: Message):
        await m.answer(
            f"{pack.emoji} <b>{pack.name} mentor</b>\n\n{pack.greeting.strip()}\n\n"
            "I won't just hand you answers: we'll practise, I'll review honestly, "
            "and I'll track what you can actually do, with evidence.\n\n"
            "/profile · /plan · /progress\n/practice · /learn · /review · /diagnose · /reflect"
        )
        if mem.is_new(m.from_user.id, pack.key):
            await talk(m, m.from_user.id, "[The user just started the bot. Ask about their goal.]", mode="EXPLORE")

    for mode in MODES:
        def make(mode: str):
            async def handler(m: Message, command: CommandObject):
                text = command.args or f"[The user asked for {mode} mode.]"
                await talk(m, m.from_user.id, text, mode=mode)
            return handler
        router.message(Command(mode.lower()))(make(mode))

    @router.message(Command("profile"))
    async def profile_cmd(m: Message):
        await send(m, views.profile(mem, m.from_user.id, pack))

    @router.message(Command("plan"))
    async def plan_cmd(m: Message):
        await send(m, views.plan(mem, m.from_user.id, pack))

    @router.message(Command("progress"))
    async def progress_cmd(m: Message):
        await send(m, views.progress(mem, m.from_user.id, pack))

    @router.callback_query(F.data == "progress")
    async def progress_cb(cb: CallbackQuery):
        await cb.answer()
        await send(cb.message, views.progress(mem, cb.from_user.id, pack))

    @router.message(Command("forget"))
    async def forget_cmd(m: Message):
        kb = InlineKeyboardBuilder()
        kb.button(text="🗑 Yes, delete everything", callback_data="forget:yes")
        kb.button(text="Cancel", callback_data="forget:no")
        await m.answer(f"Delete your whole {pack.name} history: profile, levels, attempts, plan? "
                       "This can't be undone.", reply_markup=kb.as_markup())

    @router.callback_query(F.data.startswith("forget:"))
    async def forget_cb(cb: CallbackQuery):
        await cb.answer()
        if cb.data == "forget:yes":
            mem.forget(cb.from_user.id, pack.key)
            await cb.message.edit_text("🗑 Done. We start from scratch: /start")
        else:
            await cb.message.edit_text("Kept everything 👍")

    @router.callback_query(F.data.startswith("det:"))
    async def details_cb(cb: CallbackQuery):
        await cb.answer()
        a = mem.attempt(int(cb.data.split(":", 1)[1]), cb.from_user.id)
        if a and a["details"]:
            await send(cb.message, a["details"])

    # --- audio ---

    def kinds_kb():
        kb = InlineKeyboardBuilder()
        kb.button(text="💬 Message to mentor", callback_data=f"kind:{TALK}")
        for k, v in kinds.items():
            kb.button(text=f"{v['emoji']} {v['label']}", callback_data=f"kind:{k}")
        kb.adjust(1, 2)
        return kb.as_markup()

    @router.message(F.audio | F.voice | F.document)
    async def got_audio(m: Message, state: FSMContext):
        media, name = _audio_of(m)
        if not media:
            await m.answer("I can read text and listen to audio. Send your work as a message or a recording 🎙")
            return
        if media.file_size and media.file_size > config.MAX_FILE_BYTES:
            await m.answer("😬 Telegram lets bots download files only up to 20 MB. Trim or compress it, then resend.")
            return
        await state.update_data(file_id=media.file_id, file_name=name, caption=m.caption or "")
        if not kinds:
            await handle_audio(m, m.from_user.id, TALK, state)
            return
        words = re.findall(r"[a-z]+", (m.caption or "").lower())
        kind = next((k for w in words for k, v in kinds.items() if w == k or w in v.get("aliases", [])), None)
        if kind:
            await handle_audio(m, m.from_user.id, kind, state)
        else:
            await m.answer("Got it 👂 What is this?", reply_markup=kinds_kb())

    @router.callback_query(F.data.startswith("kind:"))
    async def chose_kind(cb: CallbackQuery, state: FSMContext):
        kind = cb.data.split(":", 1)[1]
        await cb.answer()
        label = "💬 Message to mentor" if kind == TALK else f"{kinds[kind]['emoji']} {kinds[kind]['label']}"
        await cb.message.edit_text(label)
        await handle_audio(cb.message, cb.from_user.id, kind, state)

    async def handle_audio(chat: Message, uid: int, kind: str, state: FSMContext):
        data = await state.get_data()
        await state.clear()
        if not data.get("file_id"):
            await chat.answer("I lost the file 🙈 Please send it again.")
            return
        status = await chat.answer("⬇️ Downloading…")
        last = 0.0

        async def progress(text: str):
            nonlocal last
            if time.monotonic() - last < 1.0:
                await asyncio.sleep(1.0)  # Telegram's edit flood limits
            last = time.monotonic()
            try:
                await status.edit_text(text)
            except TelegramBadRequest:
                pass

        try:
            with tempfile.TemporaryDirectory() as tmp:
                src = Path(tmp) / (Path(data["file_name"]).name or "audio.m4a")
                await chat.bot.download(data["file_id"], destination=src, timeout=120)
                if kind == TALK:
                    await progress("📝 Transcribing…")
                    text = await audio.to_text(src)
                    await status.edit_text(f"🗣 <i>{views.e(text[:3500])}</i>")
                    await talk_and_extras(chat, uid, text)
                    return
                sub = await tools.analyze_audio(src, kind, progress)
        except audio.AudioError as ex:
            await status.edit_text(f"😕 {views.e(str(ex))}")
            return
        except Exception:
            log.exception("Audio analysis failed")
            await status.edit_text("💥 Something broke while analysing. Try again, and check the bot logs if it repeats.")
            return

        for fname, content in sub.files:
            await chat.answer_document(BufferedInputFile(content, filename=fname))
        if not sub.review:
            await progress(f"✅ {sub.label}")
            return
        await progress(f"🧠 Reviewing · {sub.label}")
        await talk(chat, uid, data.get("caption", ""), submission=sub)

    # --- plain text: the main conversation ---

    @router.message(F.text & ~F.text.startswith("/"))
    async def text_msg(m: Message):
        await talk_and_extras(m, m.from_user.id, m.text)

    return router


async def run(packs: list[DomainPack]) -> None:
    mem = Memory()
    runners = []
    for pack in packs:
        token = config.bot_token(pack.key)
        if not token:
            log.warning("No BOT_TOKEN_%s in .env: skipping %s", pack.key.upper(), pack.name)
            continue
        bot = Bot(token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        extra = list(getattr(pack.tools, "commands", {}).items())
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in COMMANDS + extra])
        dp = Dispatcher()
        dp.message.outer_middleware(OnlyAllowed())
        dp.callback_query.outer_middleware(OnlyAllowed())
        dp.include_router(build_router(pack, mem))
        log.info("%s %s mentor started", pack.emoji, pack.name)
        runners.append(dp.start_polling(bot, handle_signals=False))
    if not runners:
        raise SystemExit("No bot tokens found. Set BOT_TOKEN_<DOMAIN> in .env (e.g. BOT_TOKEN_PUBLIC_SPEAKING).")
    await asyncio.gather(*runners)
