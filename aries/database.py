"""SQLite persistence layer for ARIES — 100% local storage."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from aries.config import DB_PATH, DEFAULT_SETTINGS


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'fact',
    content TEXT NOT NULL,
    importance INTEGER NOT NULL DEFAULT 3,
    source TEXT NOT NULL DEFAULT 'user',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    mood TEXT DEFAULT 'happy',
    source TEXT DEFAULT 'chat',
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'studying',
    priority INTEGER NOT NULL DEFAULT 2,
    due_at TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    estimated_minutes INTEGER NOT NULL DEFAULT 30,
    actual_minutes INTEGER NOT NULL DEFAULT 0,
    notes TEXT DEFAULT '',
    created_at REAL NOT NULL,
    completed_at REAL
);

CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'studying',
    days_mask TEXT NOT NULL DEFAULT '0,1,2,3,4,5,6',
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    strictness INTEGER NOT NULL DEFAULT 3,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    message TEXT DEFAULT '',
    remind_at REAL NOT NULL,
    repeat_daily INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',
    escalation_count INTEGER NOT NULL DEFAULT 0,
    last_triggered_at REAL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    app_name TEXT NOT NULL,
    window_title TEXT NOT NULL,
    category TEXT NOT NULL,
    duration_seconds REAL NOT NULL DEFAULT 0,
    is_distraction INTEGER NOT NULL DEFAULT 0,
    recorded_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS permission_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    permission TEXT NOT NULL,
    action TEXT NOT NULL,
    reason TEXT DEFAULT '',
    recorded_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'studying',
    profile TEXT NOT NULL DEFAULT 'computer_study',
    strictness TEXT NOT NULL DEFAULT 'balanced',
    target_minutes INTEGER NOT NULL DEFAULT 25,
    elapsed_seconds REAL NOT NULL DEFAULT 0,
    break_seconds REAL NOT NULL DEFAULT 0,
    away_seconds REAL NOT NULL DEFAULT 0,
    unobserved_seconds REAL NOT NULL DEFAULT 0,
    distraction_seconds REAL NOT NULL DEFAULT 0,
    nudges_sent INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'active',
    started_at REAL NOT NULL,
    ended_at REAL
);

CREATE TABLE IF NOT EXISTS session_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    event_type TEXT NOT NULL,
    level INTEGER NOT NULL DEFAULT 1,
    confidence REAL NOT NULL DEFAULT 0.0,
    evidence_json TEXT NOT NULL DEFAULT '{}',
    user_feedback TEXT DEFAULT '',
    recorded_at REAL NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content,
    content='memories',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content) VALUES('delete', old.id, old.content);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content) VALUES('delete', old.id, old.content);
    INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE INDEX IF NOT EXISTS idx_memories_cat ON memories(category);
CREATE INDEX IF NOT EXISTS idx_messages_time ON messages(created_at);
CREATE INDEX IF NOT EXISTS idx_activity_time ON activity_log(recorded_at);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_focus_status ON focus_sessions(status);
CREATE INDEX IF NOT EXISTS idx_session_events_sid ON session_events(session_id);
"""


class Database:
    """Thread-safe SQLite database wrapper for local ARIES storage."""

    def __init__(self, db_path: Path | str = DB_PATH) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._ensure_defaults()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(SCHEMA_SQL)
            # Safe additive migrations for existing focus_sessions DBs
            cols = {
                r["name"]
                for r in self._conn.execute("PRAGMA table_info(focus_sessions)").fetchall()
            }
            for col, ddl in (
                ("profile", "TEXT NOT NULL DEFAULT 'computer_study'"),
                ("break_seconds", "REAL NOT NULL DEFAULT 0"),
                ("away_seconds", "REAL NOT NULL DEFAULT 0"),
                ("unobserved_seconds", "REAL NOT NULL DEFAULT 0"),
            ):
                if col not in cols:
                    self._conn.execute(f"ALTER TABLE focus_sessions ADD COLUMN {col} {ddl}")
            # Backfill FTS5 index once for pre-existing memories
            fts_count = self._conn.execute("SELECT count(*) FROM memories_fts").fetchone()[0]
            mem_count = self._conn.execute("SELECT count(*) FROM memories").fetchone()[0]
            if mem_count > 0 and fts_count == 0:
                self._conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
            self._conn.commit()

    def _ensure_defaults(self) -> None:
        now = time.time()
        with self._lock:
            for key, value in DEFAULT_SETTINGS.items():
                cur = self._conn.execute("SELECT 1 FROM settings WHERE key = ?", (key,))
                if cur.fetchone() is None:
                    self._conn.execute(
                        "INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                        (key, json.dumps(value), now),
                    )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── Settings ─────────────────────────────────────────────────────────────

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return default
        try:
            return json.loads(row["value"])
        except (TypeError, json.JSONDecodeError):
            return default

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value), time.time()),
            )
            self._conn.commit()

    def get_all_settings(self) -> Dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        result: Dict[str, Any] = {}
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                result[row["key"]] = row["value"]
        return result

    # ── Generic Helpers ──────────────────────────────────────────────────────

    def execute(self, sql: str, params: tuple = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def fetch_all(self, sql: str, params: tuple = ()) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def fetch_one(self, sql: str, params: tuple = ()) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    # ── Permission Audit Log ─────────────────────────────────────────────────

    def log_permission(self, permission: str, action: str, reason: str = "") -> None:
        self.execute(
            "INSERT INTO permission_log (permission, action, reason, recorded_at) VALUES (?, ?, ?, ?)",
            (permission, action, reason, time.time()),
        )

    def get_permission_log(self, limit: int = 100) -> List[Dict[str, Any]]:
        return self.fetch_all(
            "SELECT * FROM permission_log ORDER BY recorded_at DESC LIMIT ?",
            (limit,),
        )
