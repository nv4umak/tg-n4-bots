"""listen: audio -> transcript + metrics. coach_focus: evaluation -> focus tracking -> saved session."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Awaitable, Callable

from . import config, groq_client
from .db import DB
from .fillers import analyze_fillers, annotate_transcript
from .prompts import CATEGORIES, build_user_prompt
from .voice import AudioError, analyze_voice, prepare

LANG_FULL = {"en": "English", "ru": "Russian"}
HISTORY_KEYS = ("fillers_per_min", "hesitation_per_min", "words_per_min", "pitch_variability_st",
                "mid_sentence_pauses", "repetitions")

Progress = Callable[[str], Awaitable[None]]


async def listen(src: Path, progress: Progress, transcript_only: bool = False) -> dict:
    """Audio -> transcript with timestamps, plus voice and filler metrics unless transcript_only."""
    with tempfile.TemporaryDirectory() as tmp:
        await progress("🎧 Converting audio…")
        files = await prepare(src, Path(tmp))

        voice_task = None
        if not transcript_only:
            await progress("📏 Measuring voice: pace, pauses, pitch…")
            voice_task = asyncio.create_task(asyncio.to_thread(analyze_voice, files["wav"]))
        lang = await groq_client.detect_language(files["probe"])

        await progress(f"📝 Transcribing ({LANG_FULL.get(lang, lang)}, fillers kept)…")
        tr = await groq_client.transcribe(files["upload"], lang)
        voice = await voice_task if voice_task else {}

    if len(tr["text"].split()) < (1 if transcript_only else 5):
        raise AudioError("I couldn't hear enough speech in this recording.")
    if not tr["segments"]:
        end = tr["words"][-1]["end"] if tr["words"] else voice.get("duration_s", 0.0)
        tr["segments"] = [{"text": tr["text"], "start": 0.0, "end": end}]

    lang_name = LANG_FULL.get(lang, lang)
    return {
        **tr,
        "lang": lang,
        "lang_name": lang_name,
        "feedback_lang": LANG_FULL.get(lang, "English") if config.FEEDBACK_LANG == "auto"
        else LANG_FULL.get(config.FEEDBACK_LANG, config.FEEDBACK_LANG),
        "metrics": {} if transcript_only
        else {**voice, **analyze_fillers(tr["text"], tr["words"], lang, tr["segments"])},
    }


async def coach_focus(db: DB, user_id: int, rec: dict, context: str) -> dict:
    """Weekly focus: evaluate, check the active focuses, save the session."""
    metrics, lang = rec["metrics"], rec["lang"]
    active = {c: db.active_focus(user_id, c) for c in CATEGORIES}
    history = [
        {"date": s["created_at"][:10], "context": s["context"],
         **{k: s["metrics"].get(k) for k in HISTORY_KEYS},
         "scores": [s["score_communication"], s["score_language"], s["score_content"]]}
        for s in db.recent_sessions(user_id, 6)
    ]

    evaluation = await groq_client.evaluate(build_user_prompt(
        context=context,
        speech_lang=rec["lang_name"],
        feedback_lang=rec["feedback_lang"],
        transcript=annotate_transcript(rec["text"], rec["words"]),
        metrics=metrics,
        metric_history=history,
        active_focus=active,
        solved=db.focus_by_status(user_id, "solved"),
        dropped=db.focus_by_status(user_id, "dropped"),
    ))
    for c in CATEGORIES:
        evaluation[c]["score"] = max(1, min(10, int(evaluation[c]["score"])))

    session_id = db.add_session(user_id, context, lang, metrics["duration_s"], rec["text"], metrics, evaluation)
    outcomes = {c: update_focus(db, user_id, c, active[c], evaluation[c], session_id) for c in CATEGORIES}

    regressions = []
    for r in evaluation.get("regressions", []):
        old = db.solved_by_key(user_id, r["key"])
        if old:
            db.add_check(old["id"], session_id, "regressed", r["evidence"])
            regressions.append({**r, "title": old["title"]})

    return {
        "session_id": session_id,
        "context": context,
        "lang": lang,
        "metrics": metrics,
        "evaluation": evaluation,
        "outcomes": outcomes,
        "regressions": regressions,
    }


def update_focus(db: DB, user_id: int, category: str, active: dict | None, result: dict, session_id: int) -> dict:
    """Move the category's focus through its lifecycle. Returns what happened, for the message."""
    check = result["focus_check"]
    rec = result["recommendation"]

    if not active:
        fid = db.create_focus(user_id, category, rec, session_id)
        return {"event": "new", "focus": {**rec, "id": fid}}

    status = check["status"] if check["status"] != "none" else "not_observable"
    db.add_check(active["id"], session_id, status, check["evidence"])

    if status == "solved":
        streak = active["pass_streak"] + 1
        if streak >= config.SOLVE_STREAK:
            db.set_streak(active["id"], streak)
            db.close_focus(active["id"], "solved", session_id)
            if rec["key"] == active["key"]:
                # The model repeated the solved focus: no new one yet, it'll be picked next session.
                return {"event": "solved", "solved": active, "focus": None, "evidence": check["evidence"]}
            fid = db.create_focus(user_id, category, rec, session_id)
            return {"event": "solved", "solved": active, "focus": {**rec, "id": fid}, "evidence": check["evidence"]}
        db.set_streak(active["id"], streak)
        return {"event": "confirm", "focus": active, "evidence": check["evidence"],
                "left": config.SOLVE_STREAK - streak}

    if status in ("improving", "not_yet"):
        db.set_streak(active["id"], 0)
        if rec["key"] == active["key"] and rec["drill"]:
            db.update_focus_drill(active["id"], rec["drill"])
            active = {**active, "drill": rec["drill"]}
    return {"event": status, "focus": active, "evidence": check["evidence"]}
