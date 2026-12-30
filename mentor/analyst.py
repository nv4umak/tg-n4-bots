"""Performance Analyst: patterns across many attempts, computed from memory (no LLM).

The signals go into the mentor's state each turn and into /progress.
"""

from __future__ import annotations

from collections import Counter

from .domain import DomainPack
from .memory import Memory, days_since

PLATEAU_ATTEMPTS = 4      # attempts at the same level before we call it a plateau
DEPENDENCE_WINDOW = 6     # recent attempts checked for reliance on hints


def plateaus(mem: Memory, uid: int, pack: DomainPack) -> list[dict]:
    """Competencies with several attempts since the level last went up."""
    history = mem.assessment_history(uid, pack.key)
    attempts = mem.attempts(uid, pack.key, 500)
    out = []
    for cid in {a["competency"] for a in history}:
        rows = [a for a in history if a["competency"] == cid]
        level = rows[-1]["level"]
        since = rows[-1]["created_at"]
        for a in reversed(rows):           # first time the current level was reached
            if a["level"] != level:
                break
            since = a["created_at"]
        n = sum(1 for t in attempts if t["competency"] == cid and t["created_at"] >= since)
        if level < 5 and n >= PLATEAU_ATTEMPTS:
            out.append({"competency": cid, "level": level, "attempts": n, "days": days_since(since)})
    return out


def signals(mem: Memory, uid: int, pack: DomainPack) -> list[str]:
    out = []
    for p in plateaus(mem, uid, pack):
        out.append(f"PLATEAU: {p['competency']} stuck at level {p['level']} for {p['attempts']} attempts "
                   f"({p['days']} days). Diagnose the cause before assigning more of the same.")

    recurring = Counter(r["competency"] or "general" for r in mem.reflections(uid, pack.key, 200)
                        if r["kind"] == "recurring_mistake")
    for cid, n in recurring.most_common(3):
        if n >= 2:
            out.append(f"RECURRING MISTAKE: logged {n} times in {cid}. Consider revisiting its foundations.")

    attempts = mem.attempts(uid, pack.key, DEPENDENCE_WINDOW)
    if len(attempts) >= 4:
        helped = sum(1 for a in attempts if not a["independent"])
        if helped / len(attempts) >= 0.5:
            out.append(f"HINT DEPENDENCE: {helped} of the last {len(attempts)} attempts needed hints. "
                       "Reduce assistance; let them struggle a bit longer.")
        if not any(a["revision_of"] for a in attempts):
            out.append("NO REVISIONS: none of the recent attempts was revised. Close the loop: ask for a revision.")
        gap = days_since(attempts[-1]["created_at"])
        if gap >= 7:
            out.append(f"INACTIVE: last attempt {gap} days ago. Start with a short warm-up, not a hard task.")

    current = mem.competencies(uid, pack.key)
    for cid, a in current.items():
        c = pack.competencies.get(cid)
        if not c:
            continue
        weak = [d for d in c.depends_on if current.get(d, {}).get("level", 0) < 3 and d in current]
        if weak and a["level"] < 3:
            out.append(f"FOUNDATION GAP: {cid} depends on {', '.join(weak)}, which is still below level 3.")
    return out
