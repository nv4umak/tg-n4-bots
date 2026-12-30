"""The mentor: one agent, six modes, one LLM call per turn.

Each turn: Mentor Core + Domain Pack (system) -> recent chat -> MENTOR STATE + the user's input.
The model answers with the reply and the memory updates; the code applies those updates with
evidence guardrails (a level never moves without evidence, more than one step, or past what the
attempts support).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import analyst, config, llm
from .domain import DomainPack, Submission
from .llm import array, enum, obj, s
from .memory import LOOP_STAGES, PROFILE_FIELDS, REFLECTION_KINDS, Memory

log = logging.getLogger(__name__)

MODES = {
    "EXPLORE": "🧭", "DIAGNOSE": "🩺", "LEARN": "📖", "PRACTICE": "🏋️", "REVIEW": "🔍", "REFLECT": "🪞",
}
CORE_PROMPT = (Path(__file__).parent / "core.md").read_text()

# Modes in which talking alone can count as evidence (the user explains or demonstrates on the spot).
ASSESSING_MODES = {"DIAGNOSE", "REVIEW"}

OUTPUT_RULES = """
# OUTPUT
Return JSON only.
- mode: the interaction mode of this reply.
- reply: your message to the user (Telegram style, see "Reply style"). At most ONE question.
  If the user's work or plan has a critical gap by the DOMAIN PACK's standards, name it in this reply, even in
  EXPLORE (one or two sentences, with the reason), then ask your one question.
- loop: the learning loop state AFTER this reply. stage "none" if no task is running.
  loop.task is the assignment YOU gave, in one or two sentences, never the user's work. Keep the same task text
  while the task is in progress (including its revision). hints_given = total help given on THIS task so far.
- profile: every fact about the user revealed or changed in this message (goals; background such as age or body
  data; experience such as their current routine or level; preferences; constraints such as time limits or
  things they don't want to change). Give the full new value for each field, merged with what's already stored.
- assessments: only with real evidence from this turn (see "Competency assessment"). Usually [].
- attempt: record=true only if the user's message IS work for a task (first try or revision).
- reflections: usually []. One entry per real lesson, insight, recurring mistake or change in thinking.
- plan: update=false unless goals or priorities changed (then give the whole plan).
Use competency ids from the competency map exactly; "" when none applies.
"""


@dataclass
class Reply:
    text: str
    mode: str
    attempt_id: int | None = None


def output_schema(pack: DomainPack) -> dict:
    cid = enum(["", *pack.competencies])
    return obj({
        "mode": enum(MODES),
        "reply": s(),
        "loop": obj({
            "stage": enum(LOOP_STAGES),
            "competency_id": cid,
            "task": s("the current task, verbatim; empty if none"),
            "hints_given": {"type": "integer"},
        }),
        "profile": array(obj({"field": enum(PROFILE_FIELDS), "value": s()})),
        "assessments": array(obj({
            "competency_id": cid,
            "level": {"type": "integer", "description": "1-5"},
            "evidence": s("what you observed in their work"),
            "strengths": s(),
            "gaps": s(),
            "next_step": s(),
        })),
        "attempt": obj({
            "record": {"type": "boolean"},
            "competency_id": cid,
            "task": s(),
            "is_revision": {"type": "boolean"},
            "independent": {"type": "boolean"},
        }),
        "reflections": array(obj({"kind": enum(REFLECTION_KINDS), "competency_id": cid, "text": s()})),
        "plan": obj({
            "update": {"type": "boolean"},
            "long_term": s(),
            "milestones": s(),
            "current_priority": cid,
            "planned_exercises": s(),
        }),
    })


def _short(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


class Mentor:
    def __init__(self, pack: DomainPack, mem: Memory):
        self.pack = pack
        self.mem = mem
        self.system = CORE_PROMPT + "\n\n" + pack.prompt() + "\n" + OUTPUT_RULES
        self.schema = output_schema(pack)

    # --- state shown to the model ---

    def state(self, uid: int, forced_mode: str | None) -> str:
        d, pack = self.pack.key, self.pack
        profile = self.mem.profile(uid, d)
        plan = self.mem.plan(uid, d)
        comps = self.mem.competencies(uid, d)
        loop = self.mem.loop(uid, d)
        attempts = self.mem.attempts(uid, d, 6)
        reflections = self.mem.reflections(uid, d, 8)

        out = [f"# MENTOR STATE (today {date.today().isoformat()})",
               f"FORCED MODE: {forced_mode or 'none (choose)'}", "", "USER PROFILE:"]
        out += [f"- {f}: {profile[f]}" for f in PROFILE_FIELDS if f in profile] or ["- empty (new user)"]

        out += ["", "LEARNING PLAN:"]
        if plan:
            out += [f"- long-term: {plan['long_term']}", f"- milestones: {plan['milestones']}",
                    f"- current priority: {plan['current_priority']}",
                    f"- planned exercises: {plan['planned_exercises']}"]
        else:
            out.append("- none yet")

        out += ["", "COMPETENCY PROFILE (current level / 5, evidence-based):"]
        for cid in pack.competencies:
            a = comps.get(cid)
            out.append(f"- {cid}: " + (
                f"L{a['level']} ({a['created_at'][:10]}). evidence: {_short(a['evidence'], 160)} | "
                f"gaps: {_short(a['gaps'], 120)}" if a else "not assessed"))

        out += ["", "ACTIVE LEARNING LOOP:"]
        if loop["stage"] in ("none", "done") or not loop["task"]:
            out.append(f"- stage: {loop['stage']}, no task running")
        else:
            out.append(f"- stage: {loop['stage']} | competency: {loop['competency'] or '-'} | "
                       f"hints given: {loop['hints_given']}")
            out.append(f"- task: {loop['task']}")

        out += ["", "RECENT ATTEMPTS (oldest first):"]
        out += [
            f"- #{a['id']} {a['created_at'][:10]} [{a['competency'] or '-'}] {a['kind']}"
            f"{' revision of #' + str(a['revision_of']) if a['revision_of'] else ''}"
            f"{'' if a['independent'] else ' (with hints)'}. task: {_short(a['task'] or '-', 100)}. "
            f"feedback given: {_short(a['feedback'] or '-', 160)}"
            for a in attempts
        ] or ["- none"]

        out += ["", "REFLECTIONS (recent):"]
        out += [f"- {r['created_at'][:10]} {r['kind']} [{r['competency'] or '-'}]: {_short(r['text'], 160)}"
                for r in reflections] or ["- none"]

        out += ["", "PERFORMANCE SIGNALS:"]
        out += [f"- {x}" for x in analyst.signals(self.mem, uid, pack)] or ["- nothing notable"]
        return "\n".join(out)

    # --- one turn ---

    async def turn(self, uid: int, text: str, *, submission: Submission | None = None,
                   forced_mode: str | None = None) -> Reply:
        d = self.pack.key
        if submission:
            forced_mode = forced_mode or "REVIEW"
            user_input = (
                f"SUBMISSION: {submission.label}\n"
                f"{'User note: ' + text + chr(10) if text else ''}"
                f"\nWHAT THE USER PRODUCED:\n{submission.content}\n"
                f"\nMEASURED FACTS AND SPECIALIST FINDINGS (for you; the user can open them via a Details button, "
                f"so don't repeat them all, pick the one priority):\n{submission.evidence}"
            )
        else:
            user_input = f"USER MESSAGE:\n{text}"

        history = self.mem.messages(uid, d, config.HISTORY_MESSAGES)
        messages = [{"role": "system", "content": self.system}]
        messages += [{"role": m["role"], "content": m["content"]} for m in history]
        messages.append({"role": "user", "content": self.state(uid, forced_mode) + "\n\n---\n" + user_input})

        out = await llm.complete_json(messages, self.schema, f"mentor_{d}", temperature=0.4)
        log.info("%s turn uid=%s mode=%s loop=%s", d, uid, out.get("mode"), out.get("loop"))

        attempt_id = self.apply(uid, out, text, submission)
        stored_input = f"[{submission.label}]\n{_short(submission.content, 1500)}" if submission else text
        self.mem.add_message(uid, d, "user", stored_input)
        self.mem.add_message(uid, d, "assistant", out["reply"], out["mode"])
        return Reply(out["reply"], out["mode"], attempt_id)

    # --- memory updates, with guardrails ---

    def apply(self, uid: int, out: dict, text: str, submission: Submission | None) -> int | None:
        d, comps = self.pack.key, self.pack.competencies
        prev_loop = self.mem.loop(uid, d)

        for p in out["profile"]:
            if p["value"].strip():
                self.mem.set_profile(uid, d, p["field"], p["value"].strip())

        plan = out["plan"]
        if plan["update"] and plan["long_term"].strip():
            self.mem.set_plan(uid, d, plan)

        # Attempt: the user's actual words are stored, never the model's summary of them.
        attempt_id = None
        a = out["attempt"]
        if a["record"] or submission:
            cid = next((c for c in (a["competency_id"], prev_loop["competency"], out["loop"]["competency_id"])
                        if c in comps), "")
            prev = self.mem.last_attempt(uid, d, cid) if cid and a["is_revision"] else None
            attempt_id = self.mem.add_attempt(
                uid, d,
                competency=cid,
                kind=submission.kind if submission else "text",
                task=a["task"] or prev_loop["task"] or "",
                submission=submission.content if submission else text,
                revision_of=prev["id"] if prev else None,
                # Hints counted on the running task decide it; free submissions with no task are independent.
                independent=prev_loop["hints_given"] == 0 and (a["independent"] or not prev_loop["task"]),
                feedback=out["reply"],
                metrics=submission.metrics if submission else None,
                details=submission.details if submission else "",
            )

        has_evidence = attempt_id is not None or out["mode"] in ASSESSING_MODES
        current = self.mem.competencies(uid, d)
        for x in out["assessments"]:
            cid = x["competency_id"]
            if cid not in comps or not has_evidence or len(x["evidence"].strip()) < 10:
                log.info("Dropped assessment without evidence: %s", x)
                continue
            level = max(1, min(5, int(x["level"])))
            if cid in current:   # one step at a time
                old = current[cid]["level"]
                level = max(old - 1, min(old + 1, level))
            independent = [t for t in self.mem.attempts(uid, d, 500) if t["competency"] == cid and t["independent"]]
            if level >= 4 and not independent:
                level = 3        # independent application needs an independent attempt
            if level == 5 and len({t["task"] for t in independent}) < 2:
                level = 4        # mastery needs transfer: independent success on different tasks
            self.mem.add_assessment(uid, d, {**x, "level": level}, attempt_id)

        for r in out["reflections"]:
            if r["text"].strip():
                self.mem.add_reflection(uid, d, r["kind"], r["competency_id"], r["text"].strip())

        lp = out["loop"]
        task = lp["task"].strip()
        hints = max(0, int(lp["hints_given"]))
        if task and task == prev_loop["task"]:
            hints = max(hints, prev_loop["hints_given"])   # help given on a task can't be taken back
        self.mem.set_loop(uid, d, lp["stage"], lp["competency_id"], task, hints)
        return attempt_id
