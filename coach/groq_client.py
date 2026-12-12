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


def _error_code(e: BadRequestError) -> str | None:
    body = e.body if isinstance(e.body, dict) else {}
    return (body.get("error") or {}).get("code")


async def complete_json(system: str, user: str, schema: dict, name: str, temperature: float = 0.3) -> dict:
    """One chat call that returns JSON matching the schema."""
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]
    strict = {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}}

    async def ask(response_format: dict, **extra) -> dict:
        resp = await client().chat.completions.create(
            model=config.GROQ_MODEL,
            messages=messages,
            temperature=temperature,
            max_completion_tokens=8000,
            response_format=response_format,
            **extra,
        )
        return json.loads(resp.choices[0].message.content)

    # Even in strict mode Groq sometimes rejects the model's own JSON (about 1 in 3 for the big
    # weekly focus schema). Retrying helps, and low reasoning effort almost never fails.
    for extra in ({}, {}, {"reasoning_effort": "low"}, {"reasoning_effort": "low"}):
        try:
            return await ask(strict, **extra)
        except BadRequestError as e:
            if _error_code(e) != "json_validate_failed":
                log.warning("Strict JSON schema rejected (%s), falling back to json_object", e)
                break
            log.warning("%s: Groq rejected the model's JSON, retrying", name)

    # The model may not support strict schemas: use JSON mode with the schema in the prompt.
    messages[0]["content"] += "\n\nReturn ONLY JSON matching this schema:\n" + json.dumps(schema)
    return await ask({"type": "json_object"})


async def evaluate(user_prompt: str) -> dict:
    return await complete_json(SYSTEM_PROMPT, user_prompt, EVAL_SCHEMA, "speech_evaluation")
