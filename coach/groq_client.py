"""Groq calls: Whisper transcription (verbatim, with fillers) and the coach evaluation."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from groq import AsyncGroq, BadRequestError

from . import config
from .prompts import EVAL_SCHEMA, SYSTEM_PROMPT

log = logging.getLogger(__name__)

_client: AsyncGroq | None = None


def client() -> AsyncGroq:
    global _client
    if _client is None:
        _client = AsyncGroq(api_key=config.GROQ_API_KEY)
    return _client


# A prompt full of fillers makes Whisper keep fillers instead of cleaning them out.
# The prompt must be in the same language as the audio.
FILLER_PROMPTS = {
    "en": "Umm, so, uh, let me think, like... Hmm. Okay, so I, I mean, you know, erm, basically it was, uh, a project.",
    "ru": "Ээ, ну, как бы, вот... Эм, типа, я, я думаю, короче, это самое, ну, в общем, ммм, проект.",
}

LANG_NAMES = {"english": "en", "russian": "ru"}


def _as_dict(obj) -> dict:
    if isinstance(obj, dict):
        return obj
    if hasattr(obj, "model_dump"):
        return obj.model_dump()
    return json.loads(json.dumps(obj, default=lambda o: o.__dict__))


async def detect_language(probe: Path) -> str:
    """Cheap pass on the first 30 s, so the real pass gets a filler prompt in the right language."""
    r = _as_dict(await client().audio.transcriptions.create(
        file=(probe.name, probe.read_bytes()),
        model=config.WHISPER_PROBE_MODEL,
        response_format="verbose_json",
        temperature=0.0,
    ))
    lang = str(r.get("language") or "en").lower()
    return LANG_NAMES.get(lang, lang[:2])


async def transcribe(audio: Path, lang: str) -> dict:
    kwargs = {}
    if lang in FILLER_PROMPTS:
        kwargs["prompt"] = FILLER_PROMPTS[lang]
    r = _as_dict(await client().audio.transcriptions.create(
        file=(audio.name, audio.read_bytes()),
        model=config.WHISPER_MODEL,
        response_format="verbose_json",
        timestamp_granularities=["word", "segment"],
        language=lang,
        temperature=0.0,
        **kwargs,
    ))
    return {
        "text": (r.get("text") or "").strip(),
        "words": [
            {"word": w["word"], "start": float(w["start"]), "end": float(w["end"])}
            for w in r.get("words") or []
        ],
        "segments": [
            {"text": s.get("text", ""), "start": float(s["start"]), "end": float(s["end"])}
            for s in r.get("segments") or []
        ],
    }


async def evaluate(user_prompt: str) -> dict:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]
    try:
        resp = await client().chat.completions.create(
            model=config.GROQ_MODEL,
            messages=messages,
            temperature=0.3,
            max_completion_tokens=8000,
            response_format={
                "type": "json_schema",
                "json_schema": {"name": "speech_evaluation", "strict": True, "schema": EVAL_SCHEMA},
            },
        )
    except BadRequestError as e:
        # The model may not support strict schemas: fall back to JSON mode with the schema in the prompt.
        log.warning("Strict JSON schema rejected (%s), falling back to json_object", e)
        messages[0]["content"] += "\n\nReturn ONLY JSON matching this schema:\n" + json.dumps(EVAL_SCHEMA)
        resp = await client().chat.completions.create(
            model=config.GROQ_MODEL,
            messages=messages,
            temperature=0.3,
            max_completion_tokens=8000,
            response_format={"type": "json_object"},
        )
    return json.loads(resp.choices[0].message.content)
