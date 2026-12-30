"""Public speaking tools: a recorded speech -> transcript, voice metrics and specialist findings.

The result is a Submission: the mentor reviews it and picks ONE priority; the full findings sit behind
the Details button.
"""

from __future__ import annotations

import asyncio
import json
import logging
import tempfile
from html import escape as e
from pathlib import Path

from mentor import llm
from mentor.audio import AudioError, prepare
from mentor.domain import DomainPack, Progress, Submission

from .analyzers import CHECKERS, Finding, mmss
from .fillers import analyze_fillers
from .voice import analyze_voice

log = logging.getLogger(__name__)

TRANSCRIPT_ONLY = "transcript"

# A prompt full of fillers makes Whisper keep them instead of cleaning them out.
# It must be in the same language as the audio.
FILLER_PROMPTS = {
    "en": "Umm, so, uh, let me think, like... Hmm. Okay, so I, I mean, you know, erm, basically it was, uh, a project.",
    "ru": "Ээ, ну, как бы, вот... Эм, типа, я, я думаю, короче, это самое, ну, в общем, ммм, проект.",
}

# Metrics the mentor sees for every recording (the rest stay in the Details view).
KEY_METRICS = ("duration_s", "words_per_min", "fillers_per_min", "hesitation_per_min", "soft_fillers_per_min",
               "top_fillers", "repetitions", "mid_sentence_pauses", "sentence_pauses", "longest_pause_s",
               "articulation_rate_syl_s", "pitch_variability_st", "loudness_variability_db")


async def listen(src: Path, progress: Progress, transcript_only: bool = False) -> dict:
    """Audio -> transcript with timestamps, plus voice and filler metrics unless transcript_only."""
    with tempfile.TemporaryDirectory() as tmp:
        await progress("🎧 Converting audio…")
        files = await prepare(src, Path(tmp))
        voice_task = None
        if not transcript_only:
            await progress("📏 Measuring voice: pace, pauses, pitch…")
            voice_task = asyncio.create_task(asyncio.to_thread(analyze_voice, files["wav"]))
        lang = await llm.detect_language(files["probe"])
        await progress(f"📝 Transcribing ({llm.LANG_NAMES.get(lang, lang)}, fillers kept)…")
        tr = await llm.transcribe(files["upload"], lang, FILLER_PROMPTS.get(lang))
        voice = await voice_task if voice_task else {}

    if len(tr["text"].split()) < (1 if transcript_only else 5):
        raise AudioError("I couldn't hear enough speech in this recording.")
    if not tr["segments"]:
        end = tr["words"][-1]["end"] if tr["words"] else voice.get("duration_s", 0.0)
        tr["segments"] = [{"text": tr["text"], "start": 0.0, "end": end}]
    return {
        **tr,
        "lang": lang,
        "lang_name": llm.LANG_NAMES.get(lang, lang),
        "metrics": {} if transcript_only else {**voice, **analyze_fillers(tr["text"], tr["words"], lang, tr["segments"])},
    }


def transcript_lines(rec: dict) -> str:
    return "\n".join(f"[{mmss(seg['start'])}] {seg['text'].strip()}" for seg in rec["segments"])


class Tools:
    def __init__(self, pack: DomainPack):
        self.pack = pack
        self.audio_kinds = {**pack.scenarios, TRANSCRIPT_ONLY: {
            "label": "Transcript only", "emoji": "📄", "aliases": ["transcription"]}}

    async def analyze_audio(self, src: Path, kind: str, progress: Progress) -> Submission:
        only = kind == TRANSCRIPT_ONLY
        rec = await listen(src, progress, transcript_only=only)
        transcript = transcript_lines(rec)
        files = [(f"{src.stem}_transcript.txt", (transcript + "\n").encode())]
        sc = self.audio_kinds[kind]
        if only:
            return Submission(kind=f"audio:{kind}", label=f"{sc['emoji']} {sc['label']}", content=transcript,
                              files=files, review=False)

        await progress("🔬 Specialists are checking: conciseness, structure, language, delivery…")
        results = await asyncio.gather(*(check(rec, sc) for check in CHECKERS), return_exceptions=True)
        findings: list[Finding] = []
        for check, r in zip(CHECKERS, results):
            if isinstance(r, Exception):
                log.error("%s checker failed", check.__name__, exc_info=r)
            else:
                findings.append(r)

        m = rec["metrics"]
        key = {k: m.get(k) for k in KEY_METRICS}
        evidence = "\n".join([
            f"Scenario: {sc['label']}. Speech language: {rec['lang_name']}. Reply in {rec['lang_name']} "
            f"unless the user's profile says otherwise.",
            "Measured voice metrics: " + json.dumps(key, ensure_ascii=False),
            *(f"{f.name} checker ({f.score}/10): {f.brief}" for f in findings),
        ])
        label = f"{sc['emoji']} {sc['label']} · {mmss(m['duration_s'])} · {rec['lang'].upper()}"
        details = f"🔍 <b>Details</b> · {e(label)}\n\n" + "\n\n".join(f.html for f in findings)
        return Submission(kind=f"audio:{kind}", label=label, content=transcript, evidence=evidence,
                          metrics=m, details=details, files=files)

    def progress_extra(self, attempts: list[dict]) -> list[str]:
        """Voice trends across recorded attempts."""
        recs = [a["metrics"] for a in attempts if a["kind"].startswith("audio:") and a["metrics"]]
        if not recs:
            return []

        def trend(key: str, label: str, lower_is_better: bool) -> str | None:
            vals = [r[key] for r in recs if r.get(key) is not None]
            if not vals:
                return None
            arrow = ""
            if len(vals) >= 2 and vals[-1] != vals[0]:
                arrow = " ✅" if (vals[-1] < vals[0]) == lower_is_better else " ⚠️"
            return f"{label}: {' → '.join(str(v) for v in vals[-6:])}{arrow}"

        lines = [trend("fillers_per_min", "Fillers/min", True), trend("mid_sentence_pauses", "Stalls", True),
                 trend("pitch_variability_st", "Pitch variety", False), trend("words_per_min", "WPM", False)]
        return [f"🎙 <b>Voice trends</b> ({len(recs)} recordings)"] + [x for x in lines if x]
