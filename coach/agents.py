"""Feedback agents. Each takes the transcript on its own and returns one short Telegram message.

The LLM only judges. Everything countable (seconds saved, wpm, fillers) is computed here from timestamps.
"""

from __future__ import annotations

import logging
import math
import re
from html import escape as e

from .groq_client import complete_json
from .prompts import CONTEXTS, _obj, _s

log = logging.getLogger(__name__)

STRICT = """You are strict and blunt. No praise, no encouragement, no hedging, no intro or summary.
Judge only what is in the transcript. Every note is a short fragment, not a paragraph.

Score is an integer 1-10: 10 = flawless and rare, 8 = strong, 6 = acceptable, 4 = weak, 2 = poor.
Most amateur speakers get 3-6. If you hesitate between two scores, give the lower one.

The transcript comes from speech recognition, one numbered line per segment with its start time.
Don't blame the speaker for likely recognition errors (odd names, homophones, punctuation).
Write notes in the FEEDBACK LANGUAGE. Keep quotes and rewrites in the SPEECH LANGUAGE.
"""

_SCORE = {"type": "integer", "description": "1-10"}


def _list(item: dict) -> dict:
    return {"type": "array", "items": item}


def mmss(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def _clip(text: str, limit: int = 220) -> str:
    text = " ".join(str(text).split())
    return e(text if len(text) <= limit else text[:limit - 1].rstrip() + "…")


def _title(icon: str, name: str, score: int) -> str:
    return f"<b>{max(1, min(10, int(score)))}/10</b> · {icon} <b>{name}</b>"


async def _ask(rec: dict, context: str, name: str, task: str, schema: dict) -> dict:
    lines = "\n".join(
        f"[{i}] ({mmss(s['start'])}) {s['text'].strip()}" for i, s in enumerate(rec["segments"], 1))
    user = (
        f"CONTEXT: {CONTEXTS[context]['label']}\n"
        f"SPEECH LANGUAGE: {rec['lang_name']}\n"
        f"FEEDBACK LANGUAGE: {rec['feedback_lang']}\n\n"
        f"TRANSCRIPT:\n{lines}\n\n"
        f"Write every note, reason and fix in {rec['feedback_lang']}."
    )
    return await complete_json(STRICT + "\n" + task, user, schema, name, temperature=0.2)


# --- Conciseness -----------------------------------------------------------

CONCISENESS_TASK = """You are the conciseness agent. Find the 1-3 parts where the speaker could save the MOST TIME:
rambling, repeated points, over-long setup, irrelevant detail. Ignore small wording cuts.
For each part:
- from_line, to_line: the line numbers it covers (inclusive). Parts must not overlap.
- shorter: what to say instead of ALL of those lines, keeping every idea that matters.
  Empty string if the whole part should be deleted.
- why: up to 10 words.
Score = how little time is wasted."""

CONCISENESS_SCHEMA = _obj({
    "score": _SCORE,
    "cuts": _list(_obj({
        "from_line": {"type": "integer"},
        "to_line": {"type": "integer"},
        "shorter": _s(),
        "why": _s("up to 10 words"),
    })),
})


def measure_cuts(cuts: list[dict], segments: list[dict], wpm: float) -> list[dict]:
    """Add real seconds saved, then keep the 3 biggest cuts that don't overlap."""
    measured = []
    for c in cuts:
        a, b = sorted((c["from_line"], c["to_line"]))
        if a < 1 or b > len(segments):
            continue
        part = segments[a - 1:b]
        start, end = part[0]["start"], part[-1]["end"]
        saved = (end - start) - len(c["shorter"].split()) / wpm * 60
        if saved >= 1:
            measured.append({**c, "a": a, "b": b, "start": start, "end": end, "saved": saved,
                             "said": " ".join(s["text"].strip() for s in part)})
    kept: list[dict] = []
    for c in sorted(measured, key=lambda c: -c["saved"]):
        if len(kept) < 3 and all(c["b"] < k["a"] or c["a"] > k["b"] for k in kept):
            kept.append(c)
    return kept


async def conciseness(rec: dict, context: str) -> str:
    r = await _ask(rec, context, "conciseness", CONCISENESS_TASK, CONCISENESS_SCHEMA)
    cuts = measure_cuts(r["cuts"], rec["segments"], rec["metrics"]["words_per_min"] or 130)
    out = [_title("✂️", "Conciseness", r["score"])]
    if not cuts:
        return "\n".join(out + ["", "• No big cuts found"])
    total = sum(round(c["saved"]) for c in cuts)
    out.append(f"Could save ~{f'{total}s' if total < 60 else mmss(total)} of {mmss(rec['metrics']['duration_s'])}")
    for c in cuts:
        out += [
            "",
            f"• <b>−{round(c['saved'])}s</b> at {mmss(c['start'])}–{mmss(c['end'])}: {_clip(c['why'], 120)}",
            f"❌ <i>{_clip(c['said'], 160)}</i>",
            f"✅ {_clip(c['shorter'], 400)}" if c["shorter"].strip() else "✅ Cut it completely",
        ]
    return "\n".join(out)


# --- Structure -------------------------------------------------------------

FRAMEWORKS = {
    "Argument": "Claim -> Mechanism (why it's true) -> Evidence (example) -> Impact (why it matters) -> "
                "Weighing (why it beats the other side)",
    "Minto Pyramid": "Answer first -> Key arguments (2-3, grouped, no overlap) -> Support (facts under each argument)",
    "SCQA": "Situation -> Complication -> Question -> Answer",
    "CSAT": "Context (project, your role) -> Situation (the problem) -> Action (what YOU did and why) -> "
            "Takeaway (result with numbers, lesson)",
}

# Which frameworks make sense in which context. The agent picks the best fit from these.
CONTEXT_FRAMEWORKS = {
    "class": ["Argument", "Minto Pyramid", "SCQA"],
    "debate": ["Argument"],
    "speech": ["SCQA", "Minto Pyramid", "Argument"],
    "hr": ["CSAT"],
}

PART_ICON = {"ok": "✅", "weak": "⚠️", "missing": "❌"}


async def structure(rec: dict, context: str) -> str:
    names = CONTEXT_FRAMEWORKS[context]
    task = (
        "You are the speech structure agent. Check the speech against ONE framework, the best fit from:\n"
        + "\n".join(f"- {n}: {FRAMEWORKS[n]}" for n in names)
        + "\n\nparts: every part of that framework, in order, using its name only.\n"
        "- status: ok (clear and in the right place), weak (vague, buried or out of order), missing.\n"
        "- note: up to 12 words, specific to this speech.\n"
        "If there are several arguments or answers, judge them together and name the one that fails.\n"
        "fix: the single change that helps most, up to 25 words, with the actual words to say.\n"
        "Score can't be above 6 if any part is missing."
    )
    schema = _obj({
        "score": _SCORE,
        "framework": {"type": "string", "enum": names},
        "parts": _list(_obj({
            "name": _s(),
            "status": {"type": "string", "enum": list(PART_ICON)},
            "note": _s("up to 12 words"),
        })),
        "fix": _s("up to 25 words"),
    })
    r = await _ask(rec, context, "structure", task, schema)
    score = min(r["score"], 6) if any(p["status"] == "missing" for p in r["parts"]) else r["score"]
    out = [_title("🏗", "Structure", score), f"Framework: {e(r['framework'])}", ""]
    out += [f"• {PART_ICON[p['status']]} <b>{_clip(p['name'], 40)}</b>: {_clip(p['note'], 150)}"
            for p in r["parts"][:6]]
    return "\n".join(out + ["", f"🎯 {_clip(r['fix'], 300)}"])


# --- English tutor ---------------------------------------------------------

TUTOR_TASK = """You are the language tutor agent for the SPEECH LANGUAGE.
- mistakes: up to 5 real errors (grammar, tense, articles, prepositions, wrong word), worst first.
  rule: up to 8 words.
- unnatural: up to 5 phrases that are correct but that a native speaker wouldn't say
  (calques, clumsy or bookish wording), worst first.
- said: an exact, continuous quote from ONE line, 2-12 words. better: the same phrase, fixed.
Never list the same phrase twice. Ignore fillers, repeated words and punctuation: another agent covers them.
Empty lists are fine if there is nothing real to report.
Score = accuracy and naturalness of the language, not the ideas."""

TUTOR_SCHEMA = _obj({
    "score": _SCORE,
    "mistakes": _list(_obj({"said": _s(), "better": _s(), "rule": _s("up to 8 words")})),
    "unnatural": _list(_obj({"said": _s(), "better": _s()})),
})


def _plain(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.lower().replace("ё", "е")))


def real_quotes(items: list[dict], transcript: str) -> list[dict]:
    """Drop quotes the speaker never said, and 'corrections' that change nothing."""
    t = f" {_plain(transcript)} "
    kept = []
    for i in items:
        said = _plain(i["said"])
        if said and f" {said} " in t and said != _plain(i["better"]):
            kept.append(i)
        else:
            log.info("Dropped tutor item: %r -> %r", i["said"], i["better"])
    return kept[:5]


async def tutor(rec: dict, context: str) -> str:
    r = await _ask(rec, context, "tutor", TUTOR_TASK, TUTOR_SCHEMA)
    mistakes = real_quotes(r["mistakes"], rec["text"])
    unnatural = real_quotes(r["unnatural"], rec["text"])
    name = "English tutor" if rec["lang"] == "en" else f"{rec['lang_name']} tutor"
    out = [_title("🔤", name, r["score"]), "", "<b>Mistakes</b>"]
    out += [f"• <s>{_clip(i['said'])}</s> → <b>{_clip(i['better'])}</b> ({_clip(i['rule'], 80)})"
            for i in mistakes] or ["• None found"]
    out += ["", "<b>Unnatural phrases</b>"]
    out += [f"• <i>{_clip(i['said'])}</i> → <b>{_clip(i['better'])}</b>" for i in unnatural] or ["• None found"]
    return "\n".join(out)


# --- Speech coach ----------------------------------------------------------

PACE = {"en": (120, 160), "ru": (100, 140)}


def delivery_score(wpm: float | None, fillers_per_min: float, lang: str) -> int:
    """Start at 10. Lose up to 6 for fillers and up to 4 for pace outside the comfortable range."""
    low, high = PACE.get(lang, PACE["en"])
    off = max(low - wpm, wpm - high, 0) if wpm else 0
    return max(1, 10 - min(6, math.ceil(fillers_per_min * 0.6)) - min(4, math.ceil(off / 10)))


async def speech_coach(rec: dict, context: str) -> str:
    """Pure measurement, so the same recording always gets the same score. No LLM."""
    m = rec["metrics"]
    wpm, fpm = m["words_per_min"], m["fillers_per_min"]
    low, high = PACE.get(rec["lang"], PACE["en"])
    out = [_title("🎙", "Speech coach", delivery_score(wpm, fpm, rec["lang"])), ""]
    if wpm:
        pace = "too slow" if wpm < low else "too fast" if wpm > high else "good"
        out.append(f"• <b>{wpm} wpm</b>: {pace} (target {low}–{high})")
    level = "good" if fpm < 3 else "noticeable" if fpm <= 6 else "distracting"
    out.append(f"• <b>{fpm} fillers/min</b>: {level} (target under 3)")
    top = list(m["top_fillers"].items())[:3]
    out.append("• Top fillers: " + (", ".join(f"<b>{e(w)}</b> ×{n}" for w, n in top) or "none"))
    return "\n".join(out)


AGENTS = {
    "Conciseness": conciseness,
    "Structure": structure,
    "Language tutor": tutor,
    "Speech coach": speech_coach,
}
