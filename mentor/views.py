"""Telegram HTML: the mentor's replies and the /profile, /plan, /progress screens."""

from __future__ import annotations

import re
from html import escape as e

from . import analyst
from .domain import DomainPack
from .memory import PROFILE_FIELDS, Memory, days_since

LEVELS = {1: "Awareness", 2: "Understanding", 3: "Guided application", 4: "Independent", 5: "Mastery"}
TG_LIMIT = 4000


def md_to_html(text: str) -> str:
    """The light Markdown the mentor writes (**bold**, `code`, - lists) -> safe Telegram HTML."""
    out = e(text.strip())
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out, flags=re.S)
    out = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", out)
    out = re.sub(r"^(\s*)[-*] ", r"\1• ", out, flags=re.M)
    out = re.sub(r"^#+\s*(.+)$", r"<b>\1</b>", out, flags=re.M)
    return out


def split(text: str, limit: int = TG_LIMIT) -> list[str]:
    parts, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) + 1 > limit and cur:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n{para}" if cur else para
    return [*parts, cur] if cur else parts


def bar(level: int) -> str:
    return "▰" * level + "▱" * (5 - level)


def profile(mem: Memory, uid: int, pack: DomainPack) -> str:
    p = mem.profile(uid, pack.key)
    comps = mem.competencies(uid, pack.key)
    out = [f"{pack.emoji} <b>Your profile · {e(pack.name)}</b>", ""]
    out += [f"<b>{f.capitalize()}:</b> {e(p[f])}" for f in PROFILE_FIELDS if f in p] or [
        "<i>I don't know your goals yet. Just tell me what you want to get better at.</i>"]

    out += ["", "<b>Competencies</b> (evidence-based, 1-5)"]
    for cid, c in pack.competencies.items():
        a = comps.get(cid)
        if not a:
            out.append(f"▱▱▱▱▱ {e(c.name)} · <i>not assessed</i>")
            continue
        out.append(f"{bar(a['level'])} <b>{e(c.name)}</b> · {LEVELS[a['level']]} · {a['created_at'][:10]}")
        out.append(f"   ✅ {e(a['strengths'])}" if a["strengths"] else "")
        out.append(f"   🎯 {e(a['gaps'])}" if a["gaps"] else "")
    return "\n".join(x for x in out if x != "")


def plan(mem: Memory, uid: int, pack: DomainPack) -> str:
    p = mem.plan(uid, pack.key)
    if not p:
        return "🗺 No learning plan yet. Tell me your goal and I'll build one after a short diagnosis."
    loop = mem.loop(uid, pack.key)
    out = [
        f"🗺 <b>Learning plan · {e(pack.name)}</b>",
        "",
        f"🏁 <b>Goal:</b> {e(p['long_term'])}",
        f"🪜 <b>Milestones:</b> {e(p['milestones'])}",
        f"🎯 <b>Current priority:</b> {e(pack.competency_name(p['current_priority']))}",
        f"🏋️ <b>Planned exercises:</b> {e(p['planned_exercises'])}",
    ]
    if loop["task"] and loop["stage"] not in ("none", "done"):
        out += ["", f"⏳ <b>Task in progress</b> ({loop['stage']}): {e(loop['task'])}"]
    return "\n".join(out)


def progress(mem: Memory, uid: int, pack: DomainPack) -> str:
    attempts = mem.attempts(uid, pack.key, 500)
    history = mem.assessment_history(uid, pack.key)
    if not attempts and not history:
        return "📈 Nothing to measure yet. Progress is counted from your work, so let's do a first task."

    out = [f"📈 <b>Progress · {e(pack.name)}</b>", ""]
    for cid in pack.competencies:
        levels = [a["level"] for a in history if a["competency"] == cid]
        if levels:
            trail = " → ".join(map(str, _dedupe(levels)[-6:]))
            out.append(f"• <b>{e(pack.competency_name(cid))}</b>: {trail}")

    independent = sum(1 for a in attempts if a["independent"])
    revised = sum(1 for a in attempts if a["revision_of"])
    out += ["", f"🧪 Attempts: {len(attempts)} · on your own: {independent} · revisions: {revised}"]
    if attempts:
        out.append(f"🕒 Last attempt: {days_since(attempts[-1]['created_at'])} d ago")

    signals = analyst.signals(mem, uid, pack)
    if signals:
        out += ["", "🔬 <b>Signals</b>"] + [f"• {e(x.split(':', 1)[0].title())}:{e(x.split(':', 1)[1])}"
                                            for x in signals]

    lessons = [r for r in mem.reflections(uid, pack.key, 20) if r["kind"] in ("lesson", "change_in_thinking")]
    if lessons:
        out += ["", "💡 <b>Your lessons</b>"] + [f"• {e(r['text'])}" for r in lessons[-4:]]

    if pack.tools:
        extra = pack.tools.progress_extra(attempts)
        if extra:
            out += ["", *extra]
    return "\n".join(out)


def _dedupe(xs: list[int]) -> list[int]:
    return [x for i, x in enumerate(xs) if i == 0 or x != xs[i - 1]]
