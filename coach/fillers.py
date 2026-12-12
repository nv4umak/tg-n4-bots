"""Filler words, repetitions, pace and pauses from a Whisper transcript with word timestamps.

Whisper normally removes "um/uh". We keep them by giving Whisper a prompt that is
full of fillers (see transcribe.FILLER_PROMPTS), which makes it transcribe verbatim.
"""

from __future__ import annotations

import re
from collections import Counter

# Hesitation sounds are always fillers.
SOUNDS = {
    "en": r"\b(?:u+h+m*|u+m+|e+r+m+|e+r+|a+h+|e+h+|h+m+|m{2,}|mhm)\b",
    "ru": r"(?<!\w)(?:э+м*|е+м+|м{2,}|а-а+|ммм+|эээ+)(?!\w)",
}

# Soft fillers are sometimes real words, so they're counted separately.
SOFT = {
    "en": ["you know", "i mean", "sort of", "kind of", "basically", "actually",
           "literally", "like", "so yeah", "okay so"],
    "ru": ["как бы", "типа", "короче", "это самое", "в общем", "так сказать",
           "собственно", "на самом деле", "значит", "ну", "вот", "как его",
           "слушай", "в принципе", "получается"],
}

SENTENCE_END = re.compile(r"[.!?…]$")


def _norm(text: str) -> str:
    return text.lower().replace("ё", "е")


def _phrase_re(phrase: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(_norm(phrase)) + r"(?!\w)")


def _is_boundary(word: dict, seg_ends: list[float]) -> bool:
    # Groq word timestamps may come without punctuation, so segment ends count too.
    return bool(SENTENCE_END.search(word["word"].strip())) or any(
        abs(word["end"] - e) < 0.15 for e in seg_ends
    )


def analyze_fillers(text: str, words: list[dict], lang: str, segments: list[dict] | None = None) -> dict:
    lang = lang if lang in SOUNDS else "en"
    t = _norm(text)

    sounds = Counter(m.group(0) for m in re.finditer(SOUNDS[lang], t))
    soft = Counter()
    for phrase in SOFT[lang]:
        n = len(_phrase_re(phrase).findall(t))
        if n:
            soft[phrase] = n

    tokens = re.findall(r"\w+(?:-\w+)*", t)
    repetitions = sum(
        1 for a, b in zip(tokens, tokens[1:])
        if a == b and not re.fullmatch(SOUNDS[lang], a)
    )

    # Pace and pauses from word timestamps.
    wpm = None
    mid_pauses: list[float] = []
    boundary_pauses: list[float] = []
    seg_ends = [float(s["end"]) for s in segments or [] if SENTENCE_END.search(str(s.get("text", "")).strip())]
    if words:
        span = max(words[-1]["end"] - words[0]["start"], 1.0)
        wpm = round(len(words) / span * 60)
        for prev, cur in zip(words, words[1:]):
            gap = cur["start"] - prev["end"]
            if gap >= 1.0:
                if _is_boundary(prev, seg_ends):
                    boundary_pauses.append(gap)  # pause after a sentence: usually good
                else:
                    mid_pauses.append(gap)       # pause mid-sentence: usually hesitation
        minutes = span / 60
    else:
        minutes = max(len(tokens) / 130, 0.1)

    n_sounds = sum(sounds.values())
    n_soft = sum(soft.values())
    return {
        "words": len(tokens),
        "words_per_min": wpm,
        "hesitation_sounds": n_sounds,
        "hesitation_per_min": round(n_sounds / minutes, 1),
        "soft_fillers": n_soft,
        "soft_fillers_per_min": round(n_soft / minutes, 1),
        "fillers_per_min": round((n_sounds + n_soft) / minutes, 1),
        "top_fillers": dict((sounds + soft).most_common(6)),
        "repetitions": repetitions,
        "mid_sentence_pauses": len(mid_pauses),
        "sentence_pauses": len(boundary_pauses),
        "longest_pause_s": round(max(mid_pauses + boundary_pauses, default=0.0), 1),
    }


def annotate_transcript(text: str, words: list[dict], min_gap: float = 1.5) -> str:
    """Transcript with [pause 2.1s] markers, so the LLM can see where you stalled."""
    if not words:
        return text
    out = [words[0]["word"].strip()]
    for prev, cur in zip(words, words[1:]):
        gap = cur["start"] - prev["end"]
        if gap >= min_gap:
            out.append(f"[pause {gap:.1f}s]")
        out.append(cur["word"].strip())
    return " ".join(out)
