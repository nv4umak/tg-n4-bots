"""SQLite storage for sessions and the focus lifecycle.

focus.status: active -> solved (after SOLVE_STREAK clean sessions in a row) | dropped (swapped by you)
focus_checks: every judgement of a focus in a session (solved / improving / not_yet / not_observable / regressed),
which is what shows whether a mistake is really gone.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    context TEXT NOT NULL,
    language TEXT NOT NULL,
    duration_s REAL,
    transcript TEXT,
    metrics TEXT,              -- JSON: voice + filler metrics
    evaluation TEXT,           -- JSON: full LLM output
    score_communication INTEGER,
    score_language INTEGER,
    score_content INTEGER
);
CREATE TABLE IF NOT EXISTS focus (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    category TEXT NOT NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    why TEXT,
    drill TEXT,
    success_signal TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    pass_streak INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    created_session INTEGER,
    closed_at TEXT,
    closed_session INTEGER
);
CREATE TABLE IF NOT EXISTS focus_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    focus_id INTEGER NOT NULL REFERENCES focus(id),
    session_id INTEGER NOT NULL REFERENCES sessions(id),
    status TEXT NOT NULL,
    evidence TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_sessions_user ON sessions(user_id, created_at);
CREATE INDEX IF NOT EXISTS ix_focus_user ON focus(user_id, category, status);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def days_since(iso: str) -> int:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).days


class DB:
    def __init__(self, path=config.DB_PATH):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def _all(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def _one(self, sql: str, *args) -> dict | None:
        r = self.conn.execute(sql, args).fetchone()
        return dict(r) if r else None

    # sessions
    def add_session(self, user_id, context, language, duration_s, transcript, metrics, evaluation) -> int:
        cur = self.conn.execute(
            """INSERT INTO sessions (user_id, created_at, context, language, duration_s, transcript, metrics,
               evaluation, score_communication, score_language, score_content)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, now(), context, language, duration_s, transcript,
             json.dumps(metrics, ensure_ascii=False), json.dumps(evaluation, ensure_ascii=False),
             evaluation["communication"]["score"], evaluation["language"]["score"], evaluation["content"]["score"]),
        )
        self.conn.commit()
        return cur.lastrowid

    def session(self, session_id: int, user_id: int) -> dict | None:
        s = self._one("SELECT * FROM sessions WHERE id=? AND user_id=?", session_id, user_id)
        if s:
            s["metrics"] = json.loads(s["metrics"])
            s["evaluation"] = json.loads(s["evaluation"])
        return s

    def recent_sessions(self, user_id: int, limit: int = 10) -> list[dict]:
        rows = self._all(
            "SELECT * FROM sessions WHERE user_id=? ORDER BY id DESC LIMIT ?", user_id, limit)
        for r in rows:
            r["metrics"] = json.loads(r["metrics"])
        return list(reversed(rows))

    # focus
    def active_focus(self, user_id: int, category: str) -> dict | None:
        f = self._one(
            "SELECT * FROM focus WHERE user_id=? AND category=? AND status='active' ORDER BY id DESC LIMIT 1",
            user_id, category)
        if f:
            f["days_active"] = days_since(f["created_at"])
            f["checks"] = self._all(
                "SELECT status, evidence, created_at FROM focus_checks WHERE focus_id=? ORDER BY id DESC LIMIT 4",
                f["id"])[::-1]
        return f

    def create_focus(self, user_id, category, rec: dict, session_id) -> int:
        cur = self.conn.execute(
            """INSERT INTO focus (user_id, category, key, title, why, drill, success_signal, created_at, created_session)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (user_id, category, rec["key"], rec["title"], rec["why"], rec["drill"], rec["success_signal"],
             now(), session_id),
        )
        self.conn.commit()
        return cur.lastrowid

    def update_focus_drill(self, focus_id: int, drill: str) -> None:
        self.conn.execute("UPDATE focus SET drill=? WHERE id=?", (drill, focus_id))
        self.conn.commit()

    def set_streak(self, focus_id: int, streak: int) -> None:
        self.conn.execute("UPDATE focus SET pass_streak=? WHERE id=?", (streak, focus_id))
        self.conn.commit()

    def close_focus(self, focus_id: int, status: str, session_id: int | None) -> None:
        self.conn.execute(
            "UPDATE focus SET status=?, closed_at=?, closed_session=? WHERE id=?",
            (status, now(), session_id, focus_id))
        self.conn.commit()

    def add_check(self, focus_id: int, session_id: int, status: str, evidence: str) -> None:
        self.conn.execute(
            "INSERT INTO focus_checks (focus_id, session_id, status, evidence, created_at) VALUES (?,?,?,?,?)",
            (focus_id, session_id, status, evidence, now()))
        self.conn.commit()

    def focus_by_status(self, user_id: int, status: str) -> list[dict]:
        return self._all(
            "SELECT * FROM focus WHERE user_id=? AND status=? ORDER BY id", user_id, status)

    def solved_by_key(self, user_id: int, key: str) -> dict | None:
        return self._one(
            "SELECT * FROM focus WHERE user_id=? AND key=? AND status='solved' ORDER BY id DESC LIMIT 1",
            user_id, key)

    def check_history(self, focus_id: int) -> list[str]:
        return [r["status"] for r in self._all(
            "SELECT status FROM focus_checks WHERE focus_id=? ORDER BY id", focus_id)]

    def regression_count(self, focus_id: int) -> int:
        r = self._one("SELECT COUNT(*) n FROM focus_checks WHERE focus_id=? AND status='regressed'", focus_id)
        return r["n"] if r else 0
