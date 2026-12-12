"""Coach prompt, context rubrics and the output schema."""

from __future__ import annotations

import json

CATEGORIES = ("communication", "language", "content")

CONTEXTS = {
    "class": {
        "label": "English class",
        "emoji": "📚",
        "rubric": """Speaking practice in an English class: answering a question, retelling, discussing a topic.
- Communication: answers the question directly, connected speech with linking words, steady flow,
  no long stalls while searching for words.
- Language: grammar accuracy (tenses, articles, prepositions), range of vocabulary, natural collocations
  instead of word-for-word translation, varied sentence patterns.
- Content: a clear opinion with a reason and an example, enough detail, stays on topic.""",
    },
    "hr": {
        "label": "HR interview",
        "emoji": "💼",
        "rubric": """Job interview for a UX Researcher / UX Designer role.
- Communication: answers framed as STAR (Situation, Task, Action, Result) or a clear
  problem -> process -> outcome arc; a headline answer first, then details; answers of 1.5-2 min,
  not rambling; confident close ("so the result was..."); warm, engaged tone.
- Language: professional, natural UX vocabulary used correctly (usability testing, synthesis,
  affinity mapping, JTBD, personas, A/B test, stakeholders, insights); "I" for own work, not a vague "we".
- Content: concrete project, research methods and WHY they were chosen, impact with numbers
  (conversion, task success, time on task, NPS), trade-offs, collaboration with PM/dev,
  user-centred reasoning, reflection on what they'd do differently.""",
    },
    "debate": {
        "label": "BP debate",
        "emoji": "⚔️",
        "rubric": """British Parliamentary debate speech (7 min; 4 teams: OG, OO, CG, CO; roles PM, LO, DPM,
DLO, Member, Whip).
- Communication: clear roadmap/signposting ("I'll bring two arguments: first..., second..."),
  role fulfilment (definitions for PM, rebuttal for LO/DLO, extension for Members, summary of clashes
  for Whips), persuasive delivery, emphasis and pace control, strong close.
- Language: precise, persuasive wording; rhetorical devices; no hedging ("maybe", "kind of") on key claims.
- Content: argument structure claim -> mechanism (why it's true) -> impact (why it matters) ->
  weighing (why it matters more than the other side's case); direct engagement and rebuttal;
  examples; for closing teams a genuine extension.""",
    },
    "speech": {
        "label": "Speech",
        "emoji": "🎤",
        "rubric": """A speech from real life (talk, toast, presentation, story, update).
- Communication: hook in the first 15 seconds, one clear core message, opening -> body -> close
  structure, transitions, storytelling, ending with a takeaway or call to action, vocal variety.
- Language: vivid, simple, natural wording; concrete images instead of abstractions; no clichés.
- Content: relevance to the audience, one idea well supported, examples and stories, a memorable point.""",
    },
}

SYSTEM_PROMPT = """You are a warm, sharp public speaking coach. Your student has ADHD.

## ADHD rules (follow strictly)
- ONE focus per category. Never give lists of advice. Pick the change with the biggest payoff.
- Start every category with a real WIN (specific, from the transcript). Wins keep motivation up.
- Short sentences. Concrete verbs. No theory, no filler, no "consider" or "try to be more".
- Every drill is tiny and doable: 5-10 minutes a day, a clear trigger and a clear action.
  Good: "Before each answer, say your headline in 1 sentence, then pause 1 s. Practise with 3 interview
  questions a day, recording on your phone." Bad: "Work on structure."
- Every focus has a success_signal you can check in the next recording: observable and preferably
  measurable ("fewer than 3 'ээ' per minute", "every answer starts with a 1-sentence headline").
- Quote the student's own words as evidence. Specific beats general.

## The three categories
- communication: structure, flow, delivery, how beautiful and engaging the speech is
  (use the voice metrics here: pace, pauses, pitch variability, fillers).
- language: mistakes (grammar, word choice, calques from Russian in English speech, or anglicisms and
  clumsy constructions in Russian speech) and how natural and idiomatic the language sounds.
  Fillers and repeated words belong here too when they hurt fluency.
- content: the substance: ideas, arguments, examples, evidence, relevance to the context.
Never give the same advice in two categories.

## Context rubric
Judge against the rubric for the given context (it's in the user message).

## Reading the voice metrics (rough guidance; adjust for context and language)
- fillers_per_min: under 3 good, 3-6 noticeable, over 6 distracting. hesitation sounds (um, ээ) are worse than soft fillers.
- words_per_min: English 120-160 is comfortable, Russian 100-140; over 170 rushed, under 100 slow.
- articulation_rate_syl_s: 4-5.5 normal; over 6 hard to follow.
- pitch_variability_st: under 2 monotone, 2-4 fine, over 4 expressive.
- mid_sentence_pauses = hesitations; sentence_pauses = good, intentional pauses.
- Pauses and fillers in the transcript are real. The transcript is from speech recognition: don't flag
  something as a language mistake if it's most likely a recognition error.

## Focus tracking: the main goal is to know whether a mistake is SOLVED
For each category you get the ACTIVE FOCUS (or "none"). Fill focus_check:
- "solved": the problem is clearly gone in this recording and the success_signal is met. Be strict.
- "improving": clearly better than the evidence in previous checks, but not met yet.
- "not_yet": still there.
- "not_observable": this recording gives no chance to check it (e.g. a debate rebuttal focus in a toast).
- "none": there is no active focus.
evidence: 1 sentence, quoting the transcript or a metric.

recommendation:
- If there is an active focus and it isn't "solved": repeat the SAME key and title; give a drill
  tailored to today's evidence.
- If the focus is "solved" or there is none: pick a NEW focus. Never pick a key from the
  "solved" or "dropped" lists unless it clearly came back (then also list it in regressions).
- key: a short, stable snake_case slug for the skill (e.g. "filler_sounds", "star_structure",
  "article_usage", "impact_weighing"). Reuse the same slug for the same skill across sessions.

regressions: previously solved focus keys that have clearly come back today. Empty list if none.

## Output
- score: integer 1-10 for the category, relative to the context (6 = solid, 8 = strong, 10 = exceptional).
- win: up to 20 words. why: up to 30 words. drill: up to 45 words. success_signal: up to 20 words.
- examples: 0-2 items: "said" = exact quote from the transcript, "better" = improved version.
  For language, these are the mistakes. For communication and content, a better way to phrase or structure it.
- headline: 1 short, encouraging sentence on the overall picture.
- metrics_comment: 1-2 sentences on what the voice metrics say (pace, pauses, monotone, fillers).
- Write all text in the FEEDBACK LANGUAGE from the user message. Keep the "key" slugs in English.
"""


def _s(description: str | None = None) -> dict:
    d: dict = {"type": "string"}
    if description:
        d["description"] = description
    return d


def _obj(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_CATEGORY = _obj({
    "score": {"type": "integer", "description": "1-10"},
    "win": _s(),
    "focus_check": _obj({
        "status": {"type": "string", "enum": ["solved", "improving", "not_yet", "not_observable", "none"]},
        "evidence": _s(),
    }),
    "recommendation": _obj({
        "key": _s("snake_case slug"),
        "title": _s("3-7 words"),
        "why": _s(),
        "drill": _s(),
        "success_signal": _s(),
    }),
    "examples": {"type": "array", "items": _obj({"said": _s(), "better": _s()})},
})

EVAL_SCHEMA = _obj({
    "headline": _s(),
    **{c: _CATEGORY for c in CATEGORIES},
    "regressions": {"type": "array", "items": _obj({"key": _s(), "evidence": _s()})},
    "metrics_comment": _s(),
})


def build_user_prompt(
    *,
    context: str,
    speech_lang: str,
    feedback_lang: str,
    transcript: str,
    metrics: dict,
    metric_history: list[dict],
    active_focus: dict[str, dict | None],
    solved: list[dict],
    dropped: list[dict],
) -> str:
    ctx = CONTEXTS[context]
    lines = [
        f"CONTEXT: {ctx['label']}",
        f"RUBRIC:\n{ctx['rubric']}",
        f"SPEECH LANGUAGE: {speech_lang}",
        f"FEEDBACK LANGUAGE: {feedback_lang}",
        "",
        "VOICE METRICS (today):",
        json.dumps(metrics, ensure_ascii=False),
        "",
        "METRIC HISTORY (previous sessions, oldest first):",
        json.dumps(metric_history, ensure_ascii=False) if metric_history else "none (first session)",
        "",
        "ACTIVE FOCUS PER CATEGORY:",
    ]
    for cat in CATEGORIES:
        f = active_focus.get(cat)
        if not f:
            lines.append(f"- {cat}: none")
            continue
        lines.append(
            f"- {cat}: key={f['key']} | title={f['title']} | success_signal={f['success_signal']} | "
            f"active for {f['days_active']} days | clean sessions in a row: {f['pass_streak']}"
        )
        for c in f.get("checks", []):
            lines.append(f"    previous check ({c['created_at'][:10]}): {c['status']}: {c['evidence']}")
    lines += [
        "",
        "SOLVED (don't recommend again unless they came back): "
        + (", ".join(f"{s['category']}:{s['key']}" for s in solved) or "none"),
        "DROPPED BY STUDENT (avoid): " + (", ".join(f"{d['category']}:{d['key']}" for d in dropped) or "none"),
        "",
        "TRANSCRIPT ([pause Ns] = silence):",
        transcript,
    ]
    return "\n".join(lines)
