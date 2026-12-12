"""Telegram HTML messages. ADHD-friendly: short, a win first, one focus per category."""

from __future__ import annotations

from html import escape as e

from . import config
from .db import DB, days_since
from .prompts import CATEGORIES, CONTEXTS

CAT_META = {
    "communication": ("🗣", "Communication"),
    "language": ("🔤", "Language"),
    "content": ("💡", "Content"),
}
CHECK_ICON = {"solved": "🟢", "improving": "🟡", "not_yet": "🔴", "not_observable": "⚪", "regressed": "↩️"}


def _mmss(sec: float) -> str:
    return f"{int(sec) // 60}:{int(sec) % 60:02d}"


def _bar(score: int) -> str:
    return "●" * score + "○" * (10 - score)


def _status_line(o: dict) -> str:
    ev = o["event"]
    if ev == "new":
        return "🆕 <b>New focus for this week</b>"
    if ev == "improving":
        return "🟡 <b>Improving</b>, keep going"
    if ev == "not_yet":
        return "🔴 <b>Not fixed yet</b>"
    if ev == "not_observable":
        return "⚪ Couldn't check it in this recording"
    if ev == "confirm":
        n = o["left"]
        return f"🟢 <b>Looks fixed!</b> {n} more clean recording{'s' if n > 1 else ''} to lock it in"
    if ev == "solved":
        return f"🏆 <b>SOLVED:</b> {e(o['solved']['title'])}"
    return ""


def transcript_file(rec: dict) -> str:
    lines = [f"[{_mmss(s['start'])}] {s['text'].strip()}" for s in rec["segments"]]
    return "\n".join(lines) + "\n"


def report(r: dict) -> str:
    ev, m = r["evaluation"], r["metrics"]
    ctx = CONTEXTS[r["context"]]
    out = [
        f"🎯 <b>Weekly focus</b> · {ctx['label']} · {_mmss(m['duration_s'])} · {r['lang'].upper()}",
        f"<i>{e(ev['headline'])}</i>",
    ]
    for c in CATEGORIES:
        icon, name = CAT_META[c]
        res, o = ev[c], r["outcomes"][c]
        out += ["", f"{icon} <b>{name}</b>  {res['score']}/10", f"✅ {e(res['win'])}", _status_line(o)]
        f = o.get("focus")
        if f:
            out.append(f"🎯 <b>{e(f['title'])}</b>")
            out.append(f"🏋️ {e(f['drill'])}")
        elif o["event"] == "solved":
            out.append("🎯 A new focus will be picked in your next recording")

    for reg in r["regressions"]:
        out += ["", f"↩️ <b>Came back:</b> {e(reg['title'])}. {e(reg['evidence'])}"]

    out += ["", _metrics_line(m)]
    return "\n".join(out)


def _metrics_line(m: dict) -> str:
    parts = []
    if m.get("words_per_min"):
        parts.append(f"{m['words_per_min']} wpm")
    parts.append(f"fillers {m['fillers_per_min']}/min")
    if m.get("pitch_variability_st") is not None:
        parts.append(f"pitch var {m['pitch_variability_st']} st")
    parts.append(f"{m['mid_sentence_pauses']} stalls")
    return "📊 " + " · ".join(parts)


def details(s: dict) -> str:
    ev, m = s["evaluation"], s["metrics"]
    out = [f"🔍 <b>Details</b> · session #{s['id']}"]
    for c in CATEGORIES:
        icon, name = CAT_META[c]
        res = ev[c]
        out += ["", f"{icon} <b>{name}</b>"]
        fc = res["focus_check"]
        if fc["status"] != "none":
            out.append(f"{CHECK_ICON.get(fc['status'], '•')} Focus check: {e(fc['evidence'])}")
        rec = res["recommendation"]
        out.append(f"<b>Why:</b> {e(rec['why'])}")
        out.append(f"<b>Done when:</b> {e(rec['success_signal'])}")
        for ex in res["examples"][:2]:
            out.append(f"❌ <i>{e(ex['said'])}</i>\n✅ {e(ex['better'])}")

    top = ", ".join(f"{e(k)} ×{v}" for k, v in m.get("top_fillers", {}).items()) or "none 🎉"
    out += [
        "",
        "📊 <b>Voice</b>",
        f"<i>{e(ev['metrics_comment'])}</i>",
        f"Pace: {m.get('words_per_min') or '-'} wpm · {m['articulation_rate_syl_s']} syl/s articulation",
        f"Fillers: {m['fillers_per_min']}/min (sounds {m['hesitation_per_min']}, words {m['soft_fillers_per_min']})",
        f"Top: {top}",
        f"Repeated words: {m['repetitions']}",
        f"Pauses: {m['sentence_pauses']} after sentences ✅ · {m['mid_sentence_pauses']} mid-sentence stalls · "
        f"longest {m['longest_pause_s']}s",
        f"Pitch: {m.get('pitch_variability_st') or '-'} st variability · {m.get('pitch_range_st') or '-'} st range"
        f" · {m.get('f0_median_hz') or '-'} Hz median",
        f"Loudness variability: {m.get('loudness_variability_db') or '-'} dB",
    ]
    return "\n".join(out)


def focus_overview(db: DB, user_id: int) -> str:
    out = ["🎯 <b>This week's focus</b>"]
    for c in CATEGORIES:
        icon, name = CAT_META[c]
        f = db.active_focus(user_id, c)
        out.append("")
        if not f:
            out.append(f"{icon} <b>{name}</b>: picked after your next recording")
            continue
        trail = "".join(CHECK_ICON.get(s, "•") for s in db.check_history(f["id"])) or "no checks yet"
        out += [
            f"{icon} <b>{name}: {e(f['title'])}</b>",
            f"🏋️ {e(f['drill'])}",
            f"🏁 Done when: {e(f['success_signal'])}",
            f"📅 Day {f['days_active'] + 1} · {trail} · clean streak {f['pass_streak']}/{config.SOLVE_STREAK}",
        ]
    return "\n".join(out)


def progress(db: DB, user_id: int) -> str:
    sessions = db.recent_sessions(user_id, 10)
    if not sessions:
        return "No recordings yet. Send me an audio file to start 🎙"
    out = [f"📈 <b>Progress</b> · last {len(sessions)} recordings", ""]

    for c in CATEGORIES:
        icon, name = CAT_META[c]
        scores = [s[f"score_{c}"] for s in sessions]
        out.append(f"{icon} <b>{name}</b>  {' → '.join(map(str, scores[-6:]))}")

    def trend(key: str, label: str, lower_is_better: bool) -> str | None:
        vals = [s["metrics"].get(key) for s in sessions if s["metrics"].get(key) is not None]
        if not vals:
            return None
        arrow = ""
        if len(vals) >= 2 and vals[-1] != vals[0]:
            better = (vals[-1] < vals[0]) == lower_is_better
            arrow = " ✅" if better else " ⚠️"
        return f"{label}: {' → '.join(str(v) for v in vals[-6:])}{arrow}"

    out += ["", "📊 <b>Voice trends</b>"]
    for line in (
        trend("fillers_per_min", "Fillers/min", True),
        trend("mid_sentence_pauses", "Stalls", True),
        trend("pitch_variability_st", "Pitch variety", False),
        trend("words_per_min", "WPM", False),
    ):
        if line:
            out.append(line)

    solved = db.focus_by_status(user_id, "solved")
    out += ["", f"🏆 <b>Solved: {len(solved)}</b>"]
    for f in solved[-8:]:
        regs = db.regression_count(f["id"])
        days = max(days_since(f["created_at"]) - days_since(f["closed_at"]), 0) + 1
        note = f" · ↩️ came back ×{regs}" if regs else ""
        out.append(f"• {CAT_META[f['category']][0]} {e(f['title'])} ({days} d){note}")

    by_ctx: dict[str, list[float]] = {}
    for s in sessions:
        by_ctx.setdefault(s["context"], []).append(
            (s["score_communication"] + s["score_language"] + s["score_content"]) / 3)
    out += ["", "🗂 <b>By context</b> (avg score)"]
    for k, v in by_ctx.items():
        out.append(f"{CONTEXTS[k]['emoji']} {CONTEXTS[k]['label']}: {sum(v) / len(v):.1f} ({len(v)}×)")
    return "\n".join(out)
