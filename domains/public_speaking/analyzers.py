"""Specialist checkers for a recorded speech. Each reads the transcript on its own.

They don't talk to the user. Each returns a Finding: an HTML block for the Details button and a short
plain-text brief that the mentor uses as evidence. The LLM only judges; everything countable (seconds saved,
wpm, fillers) is computed here from timestamps.
"""

from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from html import escape as e

from mentor.llm import array, complete_json, obj, s

log = logging.getLogger(__name__)

STRICT = """You are a strict specialist checker. No praise, no encouragement, no hedging, no intro or summary.
Judge only what is in the transcript. Every note is a short fragment, not a paragraph.

Score is an integer 1-10: 10 = flawless and rare, 8 = strong, 6 = acceptable, 4 = weak, 2 = poor.
Most amateur speakers get 3-6. If you hesitate between two scores, give the lower one.

The transcript comes from speech recognition, one numbered line per segment with its start time.
Don't blame the speaker for likely recognition errors (odd names, homophones, punctuation).
Write notes in the FEEDBACK LANGUAGE. Keep quotes and rewrites in the SPEECH LANGUAGE.
"""

SCORE = {"type": "integer", "description": "1-10"}


@dataclass
class Finding:
    name: str
    score: int
    html: str     # for the Details view
    brief: str    # for the mentor


def mmss(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def _clip(text: str, limit: int = 220) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _h(text: str, limit: int = 220) -> str:
    return e(_clip(text, limit))


def _title(icon: str, name: str, score: int) -> str:
    return f"<b>{score}/10</b> · {icon} <b>{name}</b>"


def _score(x) -> int:
    return max(1, min(10, int(x)))


async def _ask(rec: dict, scenario: dict, name: str, task: str, schema: dict) -> dict:
    lines = "\n".join(
        f"[{i}] ({mmss(seg['start'])}) {seg['text'].strip()}" for i, seg in enumerate(rec["segments"], 1))
    user = (
        f"CONTEXT: {scenario['label']}\nRUBRIC: {scenario['rubric']}\n"
        f"SPEECH LANGUAGE: {rec['lang_name']}\n"
        f"FEEDBACK LANGUAGE: {rec['lang_name']}\n\n"
        f"TRANSCRIPT:\n{lines}"
    )
    messages = [{"role": "system", "content": STRICT + "\n" + task}, {"role": "user", "content": user}]
    return await complete_json(messages, schema, name, temperature=0.2)


# --- Conciseness -----------------------------------------------------------

CONCISENESS_TASK = """You are the conciseness checker. Find the 1-3 parts where the speaker could save the MOST TIME:
rambling, repeated points, over-long setup, irrelevant detail. Ignore small wording cuts.
For each part:
- from_line, to_line: the line numbers it covers (inclusive). Parts must not overlap.
- shorter: what to say instead of ALL of those lines, keeping every idea that matters.
  Empty string if the whole part should be deleted.
- why: up to 10 words.
Score = how little time is wasted."""

CONCISENESS_SCHEMA = obj({
    "score": SCORE,
    "cuts": array(obj({
        "from_line": {"type": "integer"},
        "to_line": {"type": "integer"},
        "shorter": s(),
        "why": s("up to 10 words"),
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
                             "said": " ".join(seg["text"].strip() for seg in part)})
    kept: list[dict] = []
    for c in sorted(measured, key=lambda c: -c["saved"]):
        if len(kept) < 3 and all(c["b"] < k["a"] or c["a"] > k["b"] for k in kept):
            kept.append(c)
    return kept


async def conciseness(rec: dict, scenario: dict) -> Finding:
    r = await _ask(rec, scenario, "conciseness", CONCISENESS_TASK, CONCISENESS_SCHEMA)
    cuts = measure_cuts(r["cuts"], rec["segments"], rec["metrics"].get("words_per_min") or 130)
    score = _score(r["score"])
    out = [_title("✂️", "Conciseness", score)]
    if not cuts:
        return Finding("Conciseness", score, "\n".join(out + ["• No big cuts found"]), "no big cuts found")
    total = sum(round(c["saved"]) for c in cuts)
    out.append(f"Could save ~{f'{total}s' if total < 60 else mmss(total)} of {mmss(rec['metrics']['duration_s'])}")
    brief = [f"could save ~{total}s of {round(rec['metrics']['duration_s'])}s"]
    for c in cuts:
        out += [
            "",
            f"• <b>−{round(c['saved'])}s</b> at {mmss(c['start'])}–{mmss(c['end'])}: {_h(c['why'], 120)}",
            f"❌ <i>{_h(c['said'], 160)}</i>",
            f"✅ {_h(c['shorter'], 400)}" if c["shorter"].strip() else "✅ Cut it completely",
        ]
        brief.append(f"{mmss(c['start'])}-{mmss(c['end'])} (-{round(c['saved'])}s, {c['why']}): "
                     f"\"{_clip(c['said'], 120)}\" -> \"{_clip(c['shorter'], 120) or 'cut'}\"")
    return Finding("Conciseness", score, "\n".join(out), "; ".join(brief))


# --- Structure -------------------------------------------------------------

FRAMEWORKS = {
    "BP argument": "Claim -> Mechanism (why it's true) -> Evidence (example) -> Impact (why it matters) -> "
                   "Weighing (why it beats the other side)",
    "Minto Pyramid": "Answer first -> Key arguments (2-3, grouped, no overlap) -> Support (facts under each argument)",
    "SCQA": "Situation -> Complication -> Question -> Answer",
    "PREP": "Point -> Reason -> Example -> Point (restated)",
    "STAR": "Headline -> Situation -> Task -> Action (what YOU did and why) -> Result (with numbers) -> Lesson",
}
PART_ICON = {"ok": "✅", "weak": "⚠️", "missing": "❌"}


async def structure(rec: dict, scenario: dict) -> Finding:
    names = [n for n in scenario.get("frameworks", FRAMEWORKS) if n in FRAMEWORKS] or list(FRAMEWORKS)
    task = (
        "You are the speech structure checker. Check the speech against ONE framework, the best fit from:\n"
        + "\n".join(f"- {n}: {FRAMEWORKS[n]}" for n in names)
        + "\n\nparts: every part of that framework, in order, using its name only.\n"
        "- status: ok (clear and in the right place), weak (vague, buried or out of order), missing.\n"
        "- note: up to 12 words, specific to this speech.\n"
        "If there are several arguments or answers, judge them together and name the one that fails.\n"
        "fix: the single change that helps most, up to 25 words, with the actual words to say.\n"
        "Score can't be above 6 if any part is missing."
    )
    schema = obj({
        "score": SCORE,
        "framework": {"type": "string", "enum": names},
        "parts": array(obj({
            "name": s(),
            "status": {"type": "string", "enum": list(PART_ICON)},
            "note": s("up to 12 words"),
        })),
        "fix": s("up to 25 words"),
    })
    r = await _ask(rec, scenario, "structure", task, schema)
    score = _score(r["score"])
    if any(p["status"] == "missing" for p in r["parts"]):
        score = min(score, 6)
    out = [_title("🏗", "Structure", score), f"Framework: {e(r['framework'])}", ""]
    out += [f"• {PART_ICON[p['status']]} <b>{_h(p['name'], 40)}</b>: {_h(p['note'], 150)}" for p in r["parts"][:7]]
    brief = f"framework {r['framework']}: " + ", ".join(
        f"{p['name']}={p['status']} ({p['note']})" for p in r["parts"][:7]) + f". suggested fix: {r['fix']}"
    return Finding("Structure", score, "\n".join(out + ["", f"🎯 {_h(r['fix'], 300)}"]), brief)


# --- Language --------------------------------------------------------------

LANGUAGE_TASK = """You are the language checker for the SPEECH LANGUAGE.
- mistakes: up to 5 real errors (grammar, tense, articles, prepositions, wrong word), worst first.
  rule: up to 8 words.
- unnatural: up to 5 phrases that are correct but that a native speaker wouldn't say
  (calques, clumsy or bookish wording), worst first.
- said: an exact, continuous quote from ONE line, 2-12 words. better: the same phrase, fixed.
Never list the same phrase twice. Ignore fillers, repeated words and punctuation: another checker covers them.
Empty lists are fine if there is nothing real to report.
Score = accuracy and naturalness of the language, not the ideas."""

LANGUAGE_SCHEMA = obj({
    "score": SCORE,
    "mistakes": array(obj({"said": s(), "better": s(), "rule": s("up to 8 words")})),
    "unnatural": array(obj({"said": s(), "better": s()})),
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
            log.info("Dropped language item: %r -> %r", i["said"], i["better"])
    return kept[:5]


async def language(rec: dict, scenario: dict) -> Finding:
    r = await _ask(rec, scenario, "language", LANGUAGE_TASK, LANGUAGE_SCHEMA)
    mistakes = real_quotes(r["mistakes"], rec["text"])
    unnatural = real_quotes(r["unnatural"], rec["text"])
    score = _score(r["score"])
    out = [_title("🔤", f"{rec['lang_name']} language", score), "", "<b>Mistakes</b>"]
    out += [f"• <s>{_h(i['said'])}</s> → <b>{_h(i['better'])}</b> ({_h(i['rule'], 80)})"
            for i in mistakes] or ["• None found"]
    out += ["", "<b>Unnatural phrases</b>"]
    out += [f"• <i>{_h(i['said'])}</i> → <b>{_h(i['better'])}</b>" for i in unnatural] or ["• None found"]
    brief = ("mistakes: " + ("; ".join(f"\"{i['said']}\" -> \"{i['better']}\" ({i['rule']})" for i in mistakes)
                             or "none")
             + ". unnatural: " + ("; ".join(f"\"{i['said']}\" -> \"{i['better']}\"" for i in unnatural) or "none"))
    return Finding("Language", score, "\n".join(out), brief)


# --- Delivery (measured, no LLM) ---------------------------------------------

PACE = {"en": (120, 160), "ru": (100, 140)}


def delivery_score(wpm: float | None, fillers_per_min: float, lang: str) -> int:
    """Start at 10. Lose up to 6 for fillers and up to 4 for pace outside the comfortable range."""
    low, high = PACE.get(lang, PACE["en"])
    off = max(low - wpm, wpm - high, 0) if wpm else 0
    return max(1, 10 - min(6, math.ceil(fillers_per_min * 0.6)) - min(4, math.ceil(off / 10)))


async def delivery(rec: dict, scenario: dict) -> Finding:
    """Pure measurement, so the same recording always gets the same score."""
    m = rec["metrics"]
    wpm, fpm = m["words_per_min"], m["fillers_per_min"]
    low, high = PACE.get(rec["lang"], PACE["en"])
    score = delivery_score(wpm, fpm, rec["lang"])
    out = [_title("🎙", "Delivery", score), ""]
    if wpm:
        pace = "too slow" if wpm < low else "too fast" if wpm > high else "good"
        out.append(f"• <b>{wpm} wpm</b>: {pace} (target {low}–{high})")
    level = "good" if fpm < 3 else "noticeable" if fpm <= 6 else "distracting"
    out.append(f"• <b>{fpm} fillers/min</b>: {level} (target under 3)")
    top = list(m["top_fillers"].items())[:3]
    out.append("• Top fillers: " + (", ".join(f"<b>{e(w)}</b> ×{n}" for w, n in top) or "none"))
    out.append(f"• Pauses: {m['sentence_pauses']} after sentences · {m['mid_sentence_pauses']} mid-sentence stalls "
               f"· longest {m['longest_pause_s']}s")
    if m.get("pitch_variability_st") is not None:
        out.append(f"• Pitch variability: {m['pitch_variability_st']} st (under 2 sounds monotone)")
    return Finding("Delivery", score, "\n".join(out), "see measured metrics")


CHECKERS = (conciseness, structure, language, delivery)
