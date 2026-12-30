"""Audio input for every bot: ffmpeg conversion and plain transcription of voice messages."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from . import llm

AUDIO_EXT = {".m4a", ".mp3", ".wav", ".ogg", ".oga", ".opus", ".flac", ".aac", ".webm", ".mp4"}


class AudioError(Exception):
    """A problem the user can fix (bad file, no speech). The message is shown to them."""


async def ffmpeg(*args: str) -> None:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    _, err = await proc.communicate()
    if proc.returncode != 0:
        raise AudioError(f"ffmpeg failed: {err.decode(errors='ignore')[-400:]}")


async def prepare(src: Path, workdir: Path) -> dict[str, Path]:
    """Any audio -> 16 kHz mono WAV (for analysis) + small Opus files (for Whisper upload)."""
    wav = workdir / "speech.wav"
    upload = workdir / "speech.ogg"
    probe = workdir / "probe.ogg"
    await ffmpeg("-i", str(src), "-vn", "-ac", "1", "-ar", "16000", str(wav))
    # Opus at 32 kbps is about 0.24 MB/min, so long recordings stay under Groq's upload limit.
    await ffmpeg("-i", str(wav), "-c:a", "libopus", "-b:a", "32k", str(upload))
    await ffmpeg("-i", str(wav), "-t", "30", "-c:a", "libopus", "-b:a", "32k", str(probe))
    return {"wav": wav, "upload": upload, "probe": probe}


async def to_text(src: Path) -> str:
    """A voice message to the mentor -> plain text."""
    with tempfile.TemporaryDirectory() as tmp:
        files = await prepare(src, Path(tmp))
        tr = await llm.transcribe(files["upload"])
    if not tr["text"]:
        raise AudioError("I couldn't hear any speech in this message.")
    return tr["text"]
