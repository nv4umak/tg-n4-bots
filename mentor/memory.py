"""Long-term memory of the user's development, per user and per domain (SQLite).

Five categories, as in the Mentor System spec:
  profile      goals, experience, background, preferences, constraints
  assessments  competency profile: append-only, the latest row per competency is current
  plan         learning plan: long-term objective, milestones, current priority, planned exercises
  attempts     every submission (original and revisions), with the feedback it got
  reflections  lessons, insights, recurring mistakes, changes in thinking, observations
Plus the working state: the active learning loop and recent chat messages.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from . import config

PROFILE_FIELDS = ("goals", "experience", "background", "preferences", "constraints")
REFLECTION_KINDS = ("lesson", "insight", "recurring_mistake", "change_in_thinking", "observation")
LOOP_STAGES = ("none", "challenge", "feedback", "revision", "reflection", "done")

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile (
    user_id INTEGER NOT NULL, domain TEXT NOT NULL, field TEXT NOT NULL,
    value TEXT NOT NULL, updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, domain, field)
);
CREATE TABLE IF NOT EXISTS assessments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, domain TEXT NOT NULL, competency TEXT NOT NULL,
    level INTEGER NOT NULL, evidence TEXT NOT NULL, strengths TEXT, gaps TEXT, next_step TEXT,
    attempt_id INTEGER, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS plan (
    user_id INTEGER NOT NULL, domain TEXT NOT NULL,
    long_term TEXT, milestones TEXT, current_priority TEXT, planned_exercises TEXT, updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, domain)
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, domain TEXT NOT NULL, created_at TEXT NOT NULL,
    competency TEXT, kind TEXT NOT NULL, task TEXT, submission TEXT NOT NULL,
    revision_of INTEGER REFERENCES attempts(id), independent INTEGER NOT NULL DEFAULT 1,
    feedback TEXT, metrics TEXT, details TEXT
);
CREATE TABLE IF NOT EXISTS reflections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, domain TEXT NOT NULL, created_at TEXT NOT NULL,
    kind TEXT NOT NULL, competency TEXT, text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS loop (
    user_id INTEGER NOT NULL, domain TEXT NOT NULL,
    stage TEXT NOT NULL, competency TEXT, task TEXT, hints_given INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, domain)
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL, domain TEXT NOT NULL, created_at TEXT NOT NULL,
    role TEXT NOT NULL, mode TEXT, content TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_assess ON assessments(user_id, domain, competency, id);
CREATE INDEX IF NOT EXISTS ix_attempts ON attempts(user_id, domain, id);
CREATE INDEX IF NOT EXISTS ix_reflections ON reflections(user_id, domain, id);
CREATE INDEX IF NOT EXISTS ix_messages ON messages(user_id, domain, id);
"""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def days_since(iso: str) -> int:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(iso)).days


class Memory:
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

    def _run(self, sql: str, *args) -> int:
        cur = self.conn.execute(sql, args)
        self.conn.commit()
        return cur.lastrowid

    # --- profile ---
    def profile(self, uid: int, domain: str) -> dict[str, str]:
        return {r["field"]: r["value"] for r in self._all(
            "SELECT field, value FROM profile WHERE user_id=? AND domain=?", uid, domain)}

    def set_profile(self, uid: int, domain: str, field: str, value: str) -> None:
        self._run(
            "INSERT INTO profile VALUES (?,?,?,?,?) ON CONFLICT(user_id, domain, field) "
            "DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            uid, domain, field, value, now())

    # --- competency profile ---
    def add_assessment(self, uid: int, domain: str, a: dict, attempt_id: int | None) -> None:
        self._run(
            "INSERT INTO assessments (user_id, domain, competency, level, evidence, strengths, gaps, next_step, "
            "attempt_id, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            uid, domain, a["competency_id"], a["level"], a["evidence"], a["strengths"], a["gaps"],
            a["next_step"], attempt_id, now())

    def competencies(self, uid: int, domain: str) -> dict[str, dict]:
        """Current assessment per competency."""
        rows = self._all(
            "SELECT * FROM assessments WHERE id IN (SELECT MAX(id) FROM assessments "
            "WHERE user_id=? AND domain=? GROUP BY competency)", uid, domain)
        return {r["competency"]: r for r in rows}

    def assessment_history(self, uid: int, domain: str) -> list[dict]:
        return self._all(
            "SELECT * FROM assessments WHERE user_id=? AND domain=? ORDER BY id", uid, domain)

    # --- plan ---
    def plan(self, uid: int, domain: str) -> dict | None:
        return self._one("SELECT * FROM plan WHERE user_id=? AND domain=?", uid, domain)

    def set_plan(self, uid: int, domain: str, p: dict) -> None:
        self._run(
            "INSERT OR REPLACE INTO plan VALUES (?,?,?,?,?,?,?)",
            uid, domain, p["long_term"], p["milestones"], p["current_priority"], p["planned_exercises"], now())

    # --- attempts ---
    def add_attempt(self, uid: int, domain: str, *, competency: str, kind: str, task: str, submission: str,
                    revision_of: int | None, independent: bool, feedback: str,
                    metrics: dict | None = None, details: str = "") -> int:
        return self._run(
            "INSERT INTO attempts (user_id, domain, created_at, competency, kind, task, submission, revision_of, "
            "independent, feedback, metrics, details) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            uid, domain, now(), competency, kind, task, submission, revision_of, int(independent), feedback,
            json.dumps(metrics or {}, ensure_ascii=False), details)

    def attempts(self, uid: int, domain: str, limit: int = 50) -> list[dict]:
        rows = self._all(
            "SELECT * FROM attempts WHERE user_id=? AND domain=? ORDER BY id DESC LIMIT ?", uid, domain, limit)
        for r in rows:
            r["metrics"] = json.loads(r["metrics"] or "{}")
        return rows[::-1]

    def attempt(self, attempt_id: int, uid: int) -> dict | None:
        return self._one("SELECT * FROM attempts WHERE id=? AND user_id=?", attempt_id, uid)

    def last_attempt(self, uid: int, domain: str, competency: str) -> dict | None:
        return self._one(
            "SELECT * FROM attempts WHERE user_id=? AND domain=? AND competency=? ORDER BY id DESC LIMIT 1",
            uid, domain, competency)

    # --- reflections ---
    def add_reflection(self, uid: int, domain: str, kind: str, competency: str, text: str) -> None:
        self._run(
            "INSERT INTO reflections (user_id, domain, created_at, kind, competency, text) VALUES (?,?,?,?,?,?)",
            uid, domain, now(), kind, competency, text)

    def reflections(self, uid: int, domain: str, limit: int = 50) -> list[dict]:
        return self._all(
            "SELECT * FROM reflections WHERE user_id=? AND domain=? ORDER BY id DESC LIMIT ?",
            uid, domain, limit)[::-1]

    # --- learning loop ---
    def loop(self, uid: int, domain: str) -> dict:
        return self._one("SELECT * FROM loop WHERE user_id=? AND domain=?", uid, domain) or {
            "stage": "none", "competency": "", "task": "", "hints_given": 0}

    def set_loop(self, uid: int, domain: str, stage: str, competency: str, task: str, hints: int) -> None:
        self._run("INSERT OR REPLACE INTO loop VALUES (?,?,?,?,?,?,?)",
                  uid, domain, stage, competency, task, hints, now())

    # --- chat history ---
    def add_message(self, uid: int, domain: str, role: str, content: str, mode: str | None = None) -> None:
        self._run(
            "INSERT INTO messages (user_id, domain, created_at, role, mode, content) VALUES (?,?,?,?,?,?)",
            uid, domain, now(), role, mode, content)

    def messages(self, uid: int, domain: str, limit: int) -> list[dict]:
        return self._all(
            "SELECT role, content, mode, created_at FROM messages WHERE user_id=? AND domain=? "
            "ORDER BY id DESC LIMIT ?", uid, domain, limit)[::-1]

    def is_new(self, uid: int, domain: str) -> bool:
        return not self._one("SELECT 1 FROM messages WHERE user_id=? AND domain=? LIMIT 1", uid, domain)

    def forget(self, uid: int, domain: str) -> None:
        for table in ("profile", "assessments", "plan", "attempts", "reflections", "loop", "messages"):
            self.conn.execute(f"DELETE FROM {table} WHERE user_id=? AND domain=?", (uid, domain))
        self.conn.commit()
