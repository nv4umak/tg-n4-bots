"""Groq calls: JSON chat completions and Whisper transcription. Shared by the core and every domain."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from groq import AsyncGroq, BadRequestError

from . import config

log = logging.getLogger(__name__)

_client: AsyncGroq | None = None

LANG_CODES = {"english": "en", "russian": "ru"}
LANG_NAMES = {"en": "English", "ru": "Russian"}


def client() -> AsyncGroq:
    global _client
    if _client is None:
        _client = AsyncGroq(api_key=config.GROQ_API_KEY)
    return _client


# --- JSON schema helpers ----------------------------------------------------

def s(description: str | None = None) -> dict:
    d: dict = {"type": "string"}
    if description:
        d["description"] = description
    return d


def obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def array(item: dict) -> dict:
    return {"type": "array", "items": item}


def enum(values) -> dict:
    return {"type": "string", "enum": list(values)}


# --- Chat -------------------------------------------------------------------

def _error_code(e: BadRequestError) -> str | None:
    body = e.body if isinstance(e.body, dict) else {}
    return (body.get("error") or {}).get("code")


async def complete_json(messages: list[dict], schema: dict, name: str, temperature: float = 0.3) -> dict:
    """One chat call that returns JSON matching the schema. messages[0] must be the system message."""
    messages = [dict(m) for m in messages]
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

    # Even in strict mode Groq sometimes rejects the model's own JSON for big schemas.
    # Retrying helps, and low reasoning effort almost never fails.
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


# --- Whisper ----------------------------------------------------------------

def _as_dict(o) -> dict:
    if isinstance(o, dict):
        return o
    if hasattr(o, "model_dump"):
        return o.model_dump()
    return json.loads(json.dumps(o, default=lambda x: x.__dict__))


async def detect_language(probe: Path) -> str:
    """Cheap pass on a short clip, so the real pass can get a prompt in the right language."""
    r = _as_dict(await client().audio.transcriptions.create(
        file=(probe.name, probe.read_bytes()),
        model=config.WHISPER_PROBE_MODEL,
        response_format="verbose_json",
        temperature=0.0,
    ))
    lang = str(r.get("language") or "en").lower()
    return LANG_CODES.get(lang, lang[:2])


async def transcribe(audio: Path, lang: str | None = None, prompt: str | None = None) -> dict:
    """Transcript with word and segment timestamps. lang=None lets Whisper detect it."""
    kwargs = {}
    if lang:
        kwargs["language"] = lang
    if prompt:
        kwargs["prompt"] = prompt
    r = _as_dict(await client().audio.transcriptions.create(
        file=(audio.name, audio.read_bytes()),
        model=config.WHISPER_MODEL,
        response_format="verbose_json",
        timestamp_granularities=["word", "segment"],
        temperature=0.0,
        **kwargs,
    ))
    detected = str(r.get("language") or lang or "en").lower()
    return {
        "lang": lang or LANG_CODES.get(detected, detected[:2]),
        "text": (r.get("text") or "").strip(),
        "words": [
            {"word": w["word"], "start": float(w["start"]), "end": float(w["end"])}
            for w in r.get("words") or []
        ],
        "segments": [
            {"text": seg.get("text", ""), "start": float(seg["start"]), "end": float(seg["end"])}
            for seg in r.get("segments") or []
        ],
    }
