"""Productivity, routines, adaptive reminders, and distraction detection for ARIES."""

from __future__ import annotations

import datetime as dt
import json
import time
from typing import Any, Dict, List, Optional

from aries.config import ActivityCategory
from aries.database import Database


# Categories that count as aligned for each routine focus type
_ROUTINE_ALLOWED_CATEGORIES: Dict[str, set[str]] = {
    ActivityCategory.STUDYING: {
        ActivityCategory.STUDYING, ActivityCategory.WRITING, ActivityCategory.CODING, ActivityCategory.SYSTEM
    },
    ActivityCategory.CODING: {
        ActivityCategory.CODING, ActivityCategory.STUDYING, ActivityCategory.BROWSING, ActivityCategory.SYSTEM
    },
    ActivityCategory.EDITING: {
        ActivityCategory.EDITING, ActivityCategory.BROWSING, ActivityCategory.SYSTEM
    },
    ActivityCategory.WRITING: {
        ActivityCategory.WRITING, ActivityCategory.STUDYING, ActivityCategory.BROWSING, ActivityCategory.SYSTEM
    },
}

_ALWAYS_DISTRACTING_IN_FOCUS = {
    ActivityCategory.ENTERTAINMENT,
    ActivityCategory.GAMING,
    ActivityCategory.MESSAGING,
}


def is_activity_distraction(routine_category: str, current_category: str) -> bool:
    """Return True if current_category conflicts with the scheduled routine."""
    if current_category == ActivityCategory.SYSTEM:
        return False
    if routine_category not in _ROUTINE_ALLOWED_CATEGORIES:
        return False
    if current_category in _ALWAYS_DISTRACTING_IN_FOCUS:
        return True
    allowed = _ROUTINE_ALLOWED_CATEGORIES[routine_category]
    return current_category not in allowed


class ProductivityEngine:
    """Tracks tasks, routines, adaptive escalating reminders, and authorized activity logs."""

    def __init__(self, db: Database) -> None:
        self.db = db

    # ── Tasks ────────────────────────────────────────────────────────────────

    def add_task(
        self,
        title: str,
        category: str = ActivityCategory.STUDYING,
        priority: int = 2,
        due_at: str = "",
        estimated_minutes: int = 30,
        notes: str = "",
    ) -> int:
        clean = title.strip()
        if not clean:
            raise ValueError("Task title cannot be empty.")
        return self.db.execute(
            """
            INSERT INTO tasks (title, category, priority, due_at, status, estimated_minutes, notes, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?, ?, ?)
            """,
            (
                clean,
                category,
                max(1, min(3, int(priority))),
                due_at.strip(),
                max(5, int(estimated_minutes)),
                notes.strip(),
                time.time(),
            ),
        )

    def list_tasks(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        if status and status != "all":
            return self.db.fetch_all(
                "SELECT * FROM tasks WHERE status = ? ORDER BY priority DESC, created_at ASC",
                (status,),
            )
        return self.db.fetch_all(
            "SELECT * FROM tasks ORDER BY (status = 'done'), priority DESC, created_at ASC"
        )

    def set_task_status(self, task_id: int, status: str) -> bool:
        if status not in ("pending", "in_progress", "done"):
            return False
        existing = self.db.fetch_one("SELECT id FROM tasks WHERE id = ?", (task_id,))
        if not existing:
            return False
        completed_at = time.time() if status == "done" else None
        self.db.execute(
            "UPDATE tasks SET status = ?, completed_at = ? WHERE id = ?",
            (status, completed_at, task_id),
        )
        return True

    def delete_task(self, task_id: int) -> None:
        self.db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))

    # ── Routines / Daily Schedule ────────────────────────────────────────────

    def add_routine(
        self,
        title: str,
        category: str,
        start_time: str,
        end_time: str,
        days_mask: str = "0,1,2,3,4,5,6",
        strictness: int = 3,
    ) -> int:
        clean = title.strip()
        if not clean:
            raise ValueError("Routine title cannot be empty.")
        return self.db.execute(
            """
            INSERT INTO routines (title, category, days_mask, start_time, end_time, strictness, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (
                clean,
                category,
                days_mask.strip() or "0,1,2,3,4,5,6",
                start_time.strip(),
                end_time.strip(),
                max(1, min(5, int(strictness))),
                time.time(),
            ),
        )

    def list_routines(self) -> List[Dict[str, Any]]:
        return self.db.fetch_all("SELECT * FROM routines ORDER BY start_time ASC")

    def toggle_routine(self, routine_id: int, enabled: bool) -> None:
        self.db.execute(
            "UPDATE routines SET enabled = ? WHERE id = ?",
            (1 if enabled else 0, routine_id),
        )

    def delete_routine(self, routine_id: int) -> None:
        self.db.execute("DELETE FROM routines WHERE id = ?", (routine_id,))

    def get_active_routine(self, now: Optional[dt.datetime] = None) -> Optional[Dict[str, Any]]:
        current = now or dt.datetime.now()
        weekday = str(current.weekday())  # 0=Mon .. 6=Sun
        hhmm = current.strftime("%H:%M")

        for r in self.list_routines():
            if not r.get("enabled"):
                continue
            days = {d.strip() for d in str(r.get("days_mask", "")).split(",") if d.strip()}
            if weekday not in days:
                continue
            start = str(r["start_time"])
            end = str(r["end_time"])
            if start <= end:
                if start <= hhmm <= end:
                    return r
            else:
                # Overnight routine (e.g. 22:00 - 02:00)
                if hhmm >= start or hhmm <= end:
                    return r
        return None

    # ── Reminders ────────────────────────────────────────────────────────────

    def add_reminder(
        self,
        title: str,
        remind_at: float,
        message: str = "",
        repeat_daily: bool = False,
    ) -> int:
        clean = title.strip()
        if not clean:
            raise ValueError("Reminder title cannot be empty.")
        return self.db.execute(
            """
            INSERT INTO reminders (title, message, remind_at, repeat_daily, status, escalation_count, created_at)
            VALUES (?, ?, ?, ?, 'pending', 0, ?)
            """,
            (clean, message.strip(), float(remind_at), 1 if repeat_daily else 0, time.time()),
        )

    def list_reminders(self, include_done: bool = False) -> List[Dict[str, Any]]:
        if include_done:
            return self.db.fetch_all("SELECT * FROM reminders ORDER BY remind_at ASC")
        return self.db.fetch_all(
            "SELECT * FROM reminders WHERE status != 'done' ORDER BY remind_at ASC"
        )

    def get_due_reminders(self, now_ts: Optional[float] = None, repeat_cooldown: float = 180.0) -> List[Dict[str, Any]]:
        now = now_ts if now_ts is not None else time.time()
        rows = self.db.fetch_all(
            """
            SELECT * FROM reminders
            WHERE status = 'pending' AND remind_at <= ?
            ORDER BY remind_at ASC
            """,
            (now,),
        )
        due: List[Dict[str, Any]] = []
        for r in rows:
            last = r.get("last_triggered_at")
            if last is None or (now - float(last)) >= repeat_cooldown:
                due.append(r)
        return due

    def mark_reminder_triggered(self, reminder_id: int) -> int:
        existing = self.db.fetch_one("SELECT escalation_count FROM reminders WHERE id = ?", (reminder_id,))
        if not existing:
            return 0
        new_count = int(existing["escalation_count"]) + 1
        self.db.execute(
            "UPDATE reminders SET escalation_count = ?, last_triggered_at = ? WHERE id = ?",
            (new_count, time.time(), reminder_id),
        )
        return new_count

    def complete_reminder(self, reminder_id: int) -> None:
        row = self.db.fetch_one("SELECT * FROM reminders WHERE id = ?", (reminder_id,))
        if not row:
            return
        if row.get("repeat_daily"):
            next_time = float(row["remind_at"]) + 86400.0
            while next_time <= time.time():
                next_time += 86400.0
            self.db.execute(
                "UPDATE reminders SET remind_at = ?, escalation_count = 0, last_triggered_at = NULL WHERE id = ?",
                (next_time, reminder_id),
            )
        else:
            self.db.execute(
                "UPDATE reminders SET status = 'done', last_triggered_at = ? WHERE id = ?",
                (time.time(), reminder_id),
            )

    def delete_reminder(self, reminder_id: int) -> None:
        self.db.execute("DELETE FROM reminders WHERE id = ?", (reminder_id,))

    # ── Activity Logging (Authorized Monitoring Only) ────────────────────────

    def log_activity(
        self,
        app_name: str,
        window_title: str,
        category: str,
        duration_seconds: float,
        is_distraction: bool,
    ) -> None:
        if duration_seconds <= 0:
            return
        self.db.execute(
            """
            INSERT INTO activity_log (app_name, window_title, category, duration_seconds, is_distraction, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (app_name, window_title[:160], category, float(duration_seconds), 1 if is_distraction else 0, time.time()),
        )

    def get_today_summary(self) -> Dict[str, Any]:
        start_of_day = dt.datetime.combine(dt.date.today(), dt.time.min).timestamp()
        rows = self.db.fetch_all(
            "SELECT category, duration_seconds, is_distraction FROM activity_log WHERE recorded_at >= ?",
            (start_of_day,),
        )
        by_category: Dict[str, float] = {}
        total_seconds = 0.0
        distraction_seconds = 0.0
        for r in rows:
            cat = r["category"]
            dur = float(r["duration_seconds"])
            by_category[cat] = by_category.get(cat, 0.0) + dur
            total_seconds += dur
            if r["is_distraction"]:
                distraction_seconds += dur

        all_tasks = self.list_tasks("all")
        done_today = sum(
            1
            for t in all_tasks
            if t["status"] == "done" and (t.get("completed_at") or 0) >= start_of_day
        )
        pending = sum(1 for t in all_tasks if t["status"] != "done")

        return {
            "total_minutes": round(total_seconds / 60.0, 1),
            "distraction_minutes": round(distraction_seconds / 60.0, 1),
            "by_category_minutes": {k: round(v / 60.0, 1) for k, v in sorted(by_category.items(), key=lambda kv: -kv[1])},
            "tasks_pending": pending,
            "tasks_done_today": done_today,
            "active_routine": self.get_active_routine(),
        }

    def clear_activity_log(self) -> None:
        self.db.execute("DELETE FROM activity_log")

    def format_for_prompt(self) -> str:
        summary = self.get_today_summary()
        lines: List[str] = []
        active_focus = self.get_active_focus_session()
        if active_focus:
            mins = int(active_focus["elapsed_seconds"] // 60)
            lines.append(
                f"Active focus session RIGHT NOW: '{active_focus['goal']}' "
                f"({mins}/{active_focus['target_minutes']} min, strictness={active_focus['strictness']})"
            )
        routine = summary["active_routine"]
        if routine:
            lines.append(
                f"Active scheduled routine RIGHT NOW: {routine['title']} "
                f"({routine['category']}, {routine['start_time']}–{routine['end_time']})"
            )
        elif not active_focus:
            lines.append("No scheduled routine active right now.")

        pending = [t for t in self.list_tasks("pending")][:6]
        if pending:
            lines.append("Pending tasks:")
            for t in pending:
                prio = {3: "HIGH", 2: "MED", 1: "LOW"}.get(t["priority"], "MED")
                lines.append(f"  - [{prio}] {t['title']} ({t['category']})")
        else:
            lines.append("No pending tasks.")

        if summary["total_minutes"] > 0:
            lines.append(
                f"Today's monitored time: {summary['total_minutes']} min total, "
                f"{summary['distraction_minutes']} min distracted."
            )
        return "\n".join(lines)

    # ── Focus Watchdog Sessions ──────────────────────────────────────────────

    def infer_goal_category(self, goal: str) -> str:
        g = (goal or "").lower()
        if any(k in g for k in ("code", "coding", "program", "python", "js", "java", "bug", "app", "project", "git", "dsa", "leetcode")):
            return ActivityCategory.CODING
        if any(k in g for k in ("edit", "video", "design", "figma", "photoshop", "canva", "render")):
            return ActivityCategory.EDITING
        if any(k in g for k in ("write", "essay", "report", "notes", "blog", "paper", "doc")):
            return ActivityCategory.WRITING
        return ActivityCategory.STUDYING

    def check_goal_alignment(
        self, goal: str, goal_category: str, app_name: str, window_title: str, current_category: str
    ) -> tuple[bool, str]:
        """Return (is_distracted, reason) based strictly on actual window evidence."""
        if current_category == ActivityCategory.SYSTEM:
            return False, "System/ARIES window"

        # If window title directly matches meaningful words from the user's goal, treat as aligned!
        goal_words = {w for w in goal.lower().replace("-", " ").split() if len(w) >= 3 and w not in {
            "the", "and", "for", "with", "this", "that", "work", "working", "finish", "study", "session", "focus"
        }}
        title_l = (window_title or "").lower()
        app_l = (app_name or "").lower()
        if goal_words and any(w in title_l or w in app_l for w in goal_words):
            return False, f"Aligned with goal ('{goal[:32]}')"

        if is_activity_distraction(goal_category, current_category):
            return True, f"{app_name} ({window_title[:55]}) looks off-goal ({current_category})"
        return False, f"Aligned ({current_category})"

    def start_focus_session(
        self, goal: str, target_minutes: int = 25, strictness: str = "balanced"
    ) -> Dict[str, Any]:
        clean = goal.strip()
        if not clean:
            raise ValueError("Focus goal cannot be empty.")
        if strictness not in ("relaxed", "balanced", "strict"):
            strictness = "balanced"
        # Close any previously running session cleanly
        self.db.execute(
            "UPDATE focus_sessions SET status = 'stopped', ended_at = ? WHERE status IN ('active', 'paused')",
            (time.time(),),
        )
        cat = self.infer_goal_category(clean)
        sid = self.db.execute(
            """
            INSERT INTO focus_sessions (goal, category, strictness, target_minutes, status, started_at)
            VALUES (?, ?, ?, ?, 'active', ?)
            """,
            (clean, cat, strictness, max(5, min(240, int(target_minutes))), time.time()),
        )
        return self.db.fetch_one("SELECT * FROM focus_sessions WHERE id = ?", (sid,)) or {}

    def get_active_focus_session(self) -> Optional[Dict[str, Any]]:
        return self.db.fetch_one(
            "SELECT * FROM focus_sessions WHERE status IN ('active', 'break', 'paused') ORDER BY id DESC LIMIT 1"
        )

    def update_focus_progress(
        self,
        session_id: int,
        add_elapsed: float = 0.0,
        add_break: float = 0.0,
        add_away: float = 0.0,
        add_unobserved: float = 0.0,
        add_distraction: float = 0.0,
        add_nudge: bool = False,
    ) -> None:
        self.db.execute(
            """
            UPDATE focus_sessions
            SET elapsed_seconds = elapsed_seconds + ?,
                break_seconds = break_seconds + ?,
                away_seconds = away_seconds + ?,
                unobserved_seconds = unobserved_seconds + ?,
                distraction_seconds = distraction_seconds + ?,
                nudges_sent = nudges_sent + ?
            WHERE id = ?
            """,
            (
                max(0.0, float(add_elapsed)),
                max(0.0, float(add_break)),
                max(0.0, float(add_away)),
                max(0.0, float(add_unobserved)),
                max(0.0, float(add_distraction)),
                1 if add_nudge else 0,
                session_id,
            ),
        )

    def record_session_event(
        self,
        session_id: Optional[int],
        event_type: str,
        level: int,
        confidence: float,
        evidence: Dict[str, Any],
        user_feedback: str = "",
    ) -> int:
        return self.db.execute(
            """
            INSERT INTO session_events (session_id, event_type, level, confidence, evidence_json, user_feedback, recorded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (session_id, event_type, int(level), float(confidence), json.dumps(evidence), user_feedback, time.time()),
        )

    def set_event_feedback(self, event_id: int, feedback: str) -> None:
        self.db.execute(
            "UPDATE session_events SET user_feedback = ? WHERE id = ?",
            (feedback.strip(), int(event_id)),
        )

    def get_last_nudge_event(self, session_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        if session_id is not None:
            return self.db.fetch_one(
                "SELECT * FROM session_events WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (session_id,),
            )
        return self.db.fetch_one("SELECT * FROM session_events ORDER BY id DESC LIMIT 1")

    def format_honest_summary(self, session: Dict[str, Any]) -> str:
        """PDF Section 9: report factual durations — never invent a fake focus %."""
        planned = int(session.get("target_minutes", 0))
        elapsed = int(float(session.get("elapsed_seconds", 0)) // 60)
        brk = int(float(session.get("break_seconds", 0)) // 60)
        away = int(float(session.get("away_seconds", 0)) // 60)
        unobs = int(float(session.get("unobserved_seconds", 0)) // 60)
        nudges = int(session.get("nudges_sent", 0))
        return (
            f"Session '{session['goal']}': {elapsed}/{planned}m elapsed · "
            f"{brk}m break · {away}m away · {unobs}m unobserved · {nudges} nudges."
        )

    def set_focus_status(self, session_id: int, status: str) -> None:
        if status not in ("active", "break", "paused", "completed", "stopped", "abandoned"):
            return
        ended = time.time() if status in ("completed", "stopped", "abandoned") else None
        self.db.execute(
            "UPDATE focus_sessions SET status = ?, ended_at = ? WHERE id = ?",
            (status, ended, session_id),
        )

    def list_focus_sessions(self, limit: int = 20) -> List[Dict[str, Any]]:
        return self.db.fetch_all(
            "SELECT * FROM focus_sessions ORDER BY started_at DESC LIMIT ?", (limit,)
        )
