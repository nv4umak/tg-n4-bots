"""Fitness tools: workout logs and body weight, stored with dates and sent back as charts.

When a text message logs a workout and/or the user's body weight, it is saved and the matching chart
comes back as a photo after the mentor's usual reply. /weight shows (or logs) body weight directly.
"""

from __future__ import annotations

import asyncio
import io
import logging
import sqlite3
from datetime import date, datetime, timedelta

from mentor import config, llm
from mentor.domain import DomainPack

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS workout_sets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, day TEXT NOT NULL, exercise TEXT NOT NULL,
    set_no INTEGER NOT NULL, weight_kg REAL NOT NULL, reps INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_workout_sets ON workout_sets(user_id, day);
CREATE TABLE IF NOT EXISTS body_weight (
    user_id INTEGER NOT NULL, day TEXT NOT NULL, weight_kg REAL NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);
"""

EXTRACT_PROMPT = """You read one Telegram message sent to a strength-training mentor. It may report two things.

1. Body weight: the user's own current weight ("I weigh 82.4", "weight 82,4 kg", "вес 82.4").
   body_weight_kg = that number in kg (convert lb x0.4536); 0 if the message doesn't report it.
   A goal weight, someone else's weight or a weight lifted is NOT body weight.

2. A training session the user actually did (exercises with weights and/or reps): is_workout=true.
   Plans, questions, or general talk are NOT logs: is_workout=false and an empty exercises list.

For a log, list every exercise with its sets in order. Rules:
- "3x10x40" or "40kg 3x10" means 3 sets of 10 reps at 40 kg: write 3 separate sets.
- Convert lb to kg (x0.4536). Bodyweight exercises with no added weight: weight_kg = 0.
- Use a short English exercise name in sentence case, e.g. "Leg press", "Lat pulldown".
  If it matches one of the user's known exercises, use that exact name: {known}
- date: the date of the session or weigh-in as YYYY-MM-DD only if the message states it
  ("yesterday", "on Monday", "28.12"; today is {today}); otherwise "".
"""

SCHEMA_OUT = {
    "type": "object",
    "properties": {
        "body_weight_kg": {"type": "number"},
        "is_workout": {"type": "boolean"},
        "date": {"type": "string"},
        "exercises": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "sets": {"type": "array", "items": {
                    "type": "object",
                    "properties": {"weight_kg": {"type": "number"}, "reps": {"type": "integer"}},
                    "required": ["weight_kg", "reps"], "additionalProperties": False,
                }},
            },
            "required": ["name", "sets"], "additionalProperties": False,
        }},
    },
    "required": ["body_weight_kg", "is_workout", "date", "exercises"], "additionalProperties": False,
}

# Chart look: validated categorical palette (light mode), recessive grid, text in text inks.
TXT, TXT2, GRID = "#191919", "#666666", "#e6e6e6"
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17"]
MAX_LINES = len(SERIES)
WEEKS = 12
SESSIONS_GOAL = 3
BODY_WEIGHT_RANGE = (25, 350)   # kg; anything outside is a misread, not a weigh-in

Photo = tuple[str, bytes, str]   # filename, png, caption


def _day(text: str | None) -> date:
    try:
        d = date.fromisoformat(text or "")
        return d if d <= date.today() else date.today()
    except ValueError:
        return date.today()


def _fmt(d: date) -> str:
    return d.strftime("%d %b")


class Tools:
    audio_kinds: dict = {}   # recordings go straight to the mentor as messages
    commands = {"weight": "Body weight chart · /weight 82.4 to log"}

    def __init__(self, pack: DomainPack):
        self.pack = pack
        config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(config.DB_PATH, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def progress_extra(self, attempts: list[dict]) -> list[str]:
        return []

    # --- the hook telegram.py calls for every text message ---

    async def on_text(self, uid: int, text: str) -> list[Photo]:
        """Workout log -> stored sets + workout chart; body weight -> stored + weight chart."""
        if not any(ch.isdigit() for ch in text):
            return []
        known = [r["exercise"] for r in self.conn.execute(
            "SELECT DISTINCT exercise FROM workout_sets WHERE user_id=?", (uid,))]
        prompt = EXTRACT_PROMPT.format(known=", ".join(known) or "none yet", today=date.today().isoformat())
        out = await llm.complete_json([{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                                      SCHEMA_OUT, "fitness_log", temperature=0.0)
        photos = []
        day = _day(out.get("date"))
        if out.get("is_workout") and (n := self._save(uid, out, day)):
            png = await asyncio.to_thread(self.chart, uid)
            if png:
                photos.append(("progress.png", png, f"🏋️ Saved {n} sets for {_fmt(day)}"))
        if photos_w := await self._log_weight(uid, out.get("body_weight_kg") or 0, day):
            photos += photos_w
        return photos

    async def command(self, name: str, uid: int, args: str) -> tuple[str, list[Photo]]:
        """/weight: the chart; /weight 82.4: log today's weight, then the chart."""
        if args.strip():
            try:
                kg = float(args.strip().replace(",", ".").lower().removesuffix("kg").strip())
            except ValueError:
                return "Send it like this: /weight 82.4", []
            photos = await self._log_weight(uid, kg, date.today())
            return ("", photos) if photos else (f"🤔 {kg:g} kg doesn't look like a body weight.", [])
        png = await asyncio.to_thread(self.weight_chart, uid)
        if not png:
            return "⚖️ No weigh-ins yet. Send /weight 82.4 or just write “weight 82.4”.", []
        return "", [("weight.png", png, self._weight_caption(uid))]

    # --- storage ---

    async def _log_weight(self, uid: int, kg: float, day: date) -> list[Photo]:
        lo, hi = BODY_WEIGHT_RANGE
        if not lo <= kg <= hi:
            return []
        kg = round(kg, 1)
        self.conn.execute("INSERT INTO body_weight (user_id, day, weight_kg, created_at) VALUES (?,?,?,?) "
                          "ON CONFLICT(user_id, day) DO UPDATE SET weight_kg=excluded.weight_kg, "
                          "created_at=excluded.created_at", (uid, day.isoformat(), kg, datetime.now().isoformat()))
        self.conn.commit()
        png = await asyncio.to_thread(self.weight_chart, uid)
        return [("weight.png", png, f"⚖️ Saved {kg:g} kg for {_fmt(day)}\n" + self._weight_caption(uid))]

    def weights(self, uid: int) -> list[tuple[date, float]]:
        return [(date.fromisoformat(r["day"]), r["weight_kg"]) for r in self.conn.execute(
            "SELECT day, weight_kg FROM body_weight WHERE user_id=? ORDER BY day", (uid,))]

    def _weight_caption(self, uid: int) -> str:
        w = self.weights(uid)
        if len(w) < 2:
            return "First weigh-in: send new ones any time and I'll draw the trend."
        (d0, first), (dl, last) = w[0], w[-1]
        parts = [f"{last - first:+.1f} kg since {_fmt(d0)}"]
        week = [kg for d, kg in w if dl - d >= timedelta(days=7)]
        if week:
            parts.append(f"{last - week[-1]:+.1f} kg vs a week before")
        return " · ".join(parts)

    def _save(self, uid: int, out: dict, day: date) -> int:
        day = day.isoformat()
        rows = [
            (uid, day, ex["name"].strip(), i, float(st["weight_kg"]), int(st["reps"]), datetime.now().isoformat())
            for ex in out.get("exercises", []) if ex.get("name", "").strip()
            for i, st in enumerate(ex.get("sets", []), 1) if st.get("reps", 0) > 0
        ]
        self.conn.executemany("INSERT INTO workout_sets (user_id, day, exercise, set_no, weight_kg, reps, "
                              "created_at) VALUES (?,?,?,?,?,?,?)", rows)
        self.conn.commit()
        return len(rows)

    # --- charts ---

    def weight_chart(self, uid: int) -> bytes | None:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt

        w = self.weights(uid)
        if not w:
            return None
        xs, ys = zip(*w)
        fig, ax = plt.subplots(figsize=(9, 4.8))
        _style(ax)
        ax.plot(xs, ys, color=SERIES[0], lw=2, marker="o", ms=7 if len(w) <= 40 else 0,
                markeredgecolor="white", markeredgewidth=1.5)
        # Label the latest value, plus the lowest and highest when they aren't the latest.
        marks = {len(ys) - 1}
        if len(ys) >= 3:
            marks |= {ys.index(min(ys)), ys.index(max(ys))}
        for i in marks:
            last = i == len(ys) - 1
            ax.annotate(f"{ys[i]:g}", (xs[i], ys[i]), xytext=(9, 0) if last else (0, 9), textcoords="offset points",
                        ha="left" if last else "center", va="center" if last else "bottom", color=TXT,
                        fontsize=10, weight="bold" if last else "normal")
        left = min(xs[0] - timedelta(days=1), xs[-1] - timedelta(days=14))
        span = (xs[-1] - left).days
        ax.set_xlim(left, xs[-1] + timedelta(days=max(1, span * 0.07)))
        pad = max(1.0, (max(ys) - min(ys)) * 0.25)
        ax.set_ylim(min(ys) - pad, max(ys) + pad)   # body weight: zoom to the range, zero isn't meaningful
        ax.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=7))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        ax.set_ylabel("kg", color=TXT2)
        sub = f"{ys[-1]:g} kg on {_fmt(xs[-1])}"
        if len(ys) >= 2:
            sub += f" · {ys[-1] - ys[0]:+.1f} kg since {_fmt(xs[0])}"
        ax.set_title("Body weight", loc="left", color=TXT, fontsize=13, weight="bold", pad=34)
        ax.text(0, 1.04, sub, transform=ax.transAxes, color=TXT2, fontsize=10.5)
        fig.tight_layout()
        return _png(fig)

    def chart(self, uid: int) -> bytes | None:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.dates as mdates
        import matplotlib.pyplot as plt

        rows = self.conn.execute(
            "SELECT day, exercise, MAX(weight_kg) AS top FROM workout_sets WHERE user_id=? "
            "GROUP BY day, exercise ORDER BY day, MIN(id)", (uid,)).fetchall()
        if not rows:
            return None
        series: dict[str, list[tuple[date, float]]] = {}
        for r in rows:
            series.setdefault(r["exercise"], []).append((date.fromisoformat(r["day"]), r["top"]))
        # Bodyweight exercises (no added weight ever) have no weight line to draw.
        series = {k: v for k, v in series.items() if any(w > 0 for _, w in v)}
        # The most-logged exercises get a line; colors follow the exercise, in first-logged order.
        keep = sorted(series, key=lambda k: -len(series[k]))[:MAX_LINES]
        names = [k for k in series if k in keep]
        days = sorted({date.fromisoformat(r["day"]) for r in rows})

        fig, (a1, a2) = plt.subplots(2, 1, figsize=(9, 7.5), gridspec_kw={"height_ratios": [2.2, 1]})
        for ax in (a1, a2):
            _style(ax)

        ends = []
        for color, name in zip(SERIES, names):
            xs, ys = zip(*series[name])
            a1.plot(xs, ys, color=color, lw=2, marker="o", ms=7, markeredgecolor="white", markeredgewidth=1.5)
            ends.append([ys[-1], ys[-1], f"{name}  {ys[-1]:g} kg", xs[-1]])
        if not names:
            a1.text(0.5, 0.5, "No weighted exercises yet", transform=a1.transAxes, ha="center", color=TXT2)
        # Nudge end labels apart so they don't overlap.
        lo, hi = a1.get_ylim()
        gap = (hi - lo) * 0.055
        ends.sort(key=lambda e: e[0])
        for i in range(1, len(ends)):
            ends[i][1] = max(ends[i][1], ends[i - 1][1] + gap)
        # At least a 2-week window, so a first session still gets a sensible date axis.
        left = min(days[0] - timedelta(days=1), days[-1] - timedelta(days=14))
        span = (days[-1] - left).days
        for y, ly, label, x in ends:
            a1.annotate(label, (x, y), xytext=(10, ly), textcoords=("offset points", "data"),
                        va="center", color=TXT, fontsize=10.5, annotation_clip=False)
        a1.set_xlim(left, days[-1] + timedelta(days=span * 0.35 + 1))
        a1.xaxis.set_major_locator(mdates.AutoDateLocator(maxticks=7))
        a1.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
        a1.set_ylabel("kg", color=TXT2)
        a1.set_title("Working weight per session (top set)", loc="left", color=TXT, fontsize=13,
                     weight="bold", pad=12)

        monday = date.today() - timedelta(days=date.today().weekday())
        starts = [monday - timedelta(weeks=WEEKS - 1 - i) for i in range(WEEKS)]
        counts = [sum(1 for d in days if s <= d < s + timedelta(days=7)) for s in starts]
        a2.bar([s.strftime("%d %b") for s in starts], counts, color=SERIES[0], width=0.6)
        a2.axhline(SESSIONS_GOAL, color=TXT2, lw=1, ls=(0, (4, 3)))
        a2.text(WEEKS - 0.55, SESSIONS_GOAL + 0.08, f"goal {SESSIONS_GOAL}/wk", color=TXT2, fontsize=9.5,
                ha="right", va="bottom")
        a2.set_ylim(0, max(max(counts), SESSIONS_GOAL) + 0.6)
        a2.yaxis.set_major_locator(matplotlib.ticker.MaxNLocator(integer=True))
        a2.tick_params(axis="x", labelsize=8.5)
        a2.set_title("Sessions per week", loc="left", color=TXT, fontsize=13, weight="bold", pad=10)

        hidden = len(series) - len(names)
        if hidden:
            fig.text(0.01, 0.005, f"+{hidden} more exercises not shown", color=TXT2, fontsize=9)
        fig.tight_layout(rect=(0, 0.02, 1, 1))
        return _png(fig)


def _style(ax) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.tick_params(colors=TXT2, length=0)
    ax.yaxis.grid(True, color=GRID, lw=1)
    ax.set_axisbelow(True)


def _png(fig) -> bytes:
    import matplotlib.pyplot as plt
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, facecolor="white")
    plt.close(fig)
    return buf.getvalue()
