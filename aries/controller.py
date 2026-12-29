"""Central Qt coordinator for ARIES following the Architecture Specification v1.

Key guarantees:
- Deterministic code owns decisions, timers, permissions, and interruptions.
- Separate Vision child process (assigned to a Win32 Job Object) exists ONLY while camera is ON.
- Turn IDs allow cancelled replies (Emergency Stop Ctrl+Alt+Q or "stop") to be discarded.
- Resource Governor skips heavy Tier 3 vision LLM calls when free RAM < 850 MB.
- Watchdog uses evidence-based 3-level nudges, 5-min cooldowns, feedback suppression,
  and never accuses on stillness or poor frame quality (`cannot_tell`).
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from typing import Any, Dict, Optional

from PySide6.QtCore import QObject, QTimer, Signal

from aries.ai_brain import AIBrain, AIStatus
from aries.config import (
    AIConfig,
    CharacterConfig,
    Mood,
    PersonalityConfig,
    RuntimePermissions,
    STARTUP_GREETINGS,
    VoiceConfig,
    WAKE_RESPONSES,
    WATCHDOG_PROFILES,
)
from aries.database import Database
from aries.memory import MemoryManager
from aries.personality import PersonalityEngine, parse_mood_tag
from aries.platform_win import WindowsJobObject, check_free_ram_mb
from aries.productivity import ProductivityEngine
from aries.screen_awareness import ScreenAwareness, WindowSnapshot, try_safe_desktop_action
from aries.vision_process import (
    VisionProcessManager,
    assess_visual_goal_alignment,
    build_visual_evidence,
)
from aries.voice import VoiceManager


_OPEN_CAM_RE = re.compile(r"\b(?:open|start|activate|enable|turn\s+on|show)\s+(?:the\s+)?(?:camera|webcam)\b", re.I)
_CLOSE_CAM_RE = re.compile(r"\b(?:close|stop|disable|turn\s+off|hide)\s+(?:the\s+)?(?:camera|webcam)\b", re.I)
_OPEN_SCR_RE = re.compile(r"\b(?:open|start|access|enable|turn\s+on|share)\s+(?:my\s+|the\s+)?(?:screen|screen\s+access)\b", re.I)
_CLOSE_SCR_RE = re.compile(r"\b(?:close|stop|disable|turn\s+off)\s+(?:my\s+|the\s+)?(?:screen|screen\s+access)\b", re.I)

_FOCUS_START_RE = re.compile(
    r"\b(?:start|begin)\s+(?:my\s+|a\s+)?focus\s+session(?:\s+for\s+(\d+)\s*(?:min|mins|minutes?))?(?:\s+(?:on|for|about)\s+(.+))?$",
    re.I,
)
_FOCUS_GOAL_SET_RE = re.compile(r"^\s*(?:my\s+goal(?:\s+today)?\s+is|i\s+(?:want|need)\s+to\s+focus\s+on)\s+(.+)$", re.I)
_FOCUS_PAUSE_RE = re.compile(r"\b(?:pause)\s+(?:my\s+|the\s+)?focus(?:\s+session)?\b", re.I)
_FOCUS_RESUME_RE = re.compile(r"\b(?:resume|continue)\s+(?:my\s+|the\s+)?focus(?:\s+session)?\b", re.I)
_FOCUS_STOP_RE = re.compile(r"\b(?:stop|end|finish|complete)\s+(?:my\s+|the\s+)?focus(?:\s+session)?\b", re.I)
_FOCUS_BREAK_RE = re.compile(r"\b(?:take\s+a\s+)?break(?:\s+(?:for\s+)?(\d+)\s*(?:min|mins|minutes?))?\b", re.I)
_FOCUS_STATUS_RE = re.compile(r"\b(?:focus\s+status|how\s+long.*focus|what(?:'s|\s+is)\s+my\s+goal)\b", re.I)
_WHY_RE = re.compile(r"\bwhy\s+did\s+you\s+say\s+that\b", re.I)
_STOP_SPEAK_RE = re.compile(r"^\s*(?:stop|quiet|shut\s+up|cancel)\s*$", re.I)

_CAM_VISION_RE = re.compile(
    r"\b(?:describe\s+what\s+you\s+(?:can\s+)?see|what\s+(?:do|can)\s+you\s+see|in\s+(?:the|my)\s+camera|on\s+my\s+desk|check\s+my\s+desk|look\s+at\s+(?:me|this|my\s+desk)|what\s+am\s+i\s+(?:doing|wearing|holding)|am\s+i\s+(?:studying|focused|distracted)|how\s+many\s+fingers|see\s+me|show\s+you)\b",
    re.I,
)
_SCREEN_VISION_RE = re.compile(
    r"\b(?:what(?:'s|\s+is)\s+on\s+my\s+screen|check\s+(?:whether|if)\s+i(?:'m|\s+am)\s+working\s+on\s+my\s+goal|check\s+my\s+goal|analyze\s+my\s+screen|see\s+my\s+screen)\b",
    re.I,
)

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
_MIN_FREE_RAM_FOR_BG_VISION_MB = 600.0
_BG_VISION_COOLDOWN_SEC = 300.0


class AriesController(QObject):
    """Owns core services, isolated Vision process, Job Object, and Watchdog state."""

    mood_changed = Signal(str)
    user_message_added = Signal(str, str, str)
    reply_ready = Signal(str, str, str)
    system_notice = Signal(str, str)
    thinking_changed = Signal(bool)
    speaking_changed = Signal(bool)
    mic_state_changed = Signal(bool, str)
    mic_level_changed = Signal(int)
    camera_state_changed = Signal(bool, str)
    camera_frame_ready = Signal(object, bool)
    camera_observation_ready = Signal(str)
    camera_permission_needed = Signal(bool)
    screen_permission_needed = Signal(bool)
    active_window_changed = Signal(object)
    focus_state_changed = Signal(object)
    nudge_feedback_available = Signal(object)     # dict with event_id, reason, level
    timings_changed = Signal(dict)
    permissions_changed = Signal(object)
    ai_status_changed = Signal(object)
    memories_changed = Signal()
    productivity_changed = Signal()
    voice_config_changed = Signal(object)

    def __init__(self, db: Optional[Database] = None) -> None:
        super().__init__()
        self.db = db or Database()
        self.memory = MemoryManager(self.db)
        self.memory.prune_old_messages(retention_days=30)
        self.personality = PersonalityEngine()
        self.productivity = ProductivityEngine(self.db)
        self.screen = ScreenAwareness()
        self.job_object = WindowsJobObject()

        self.character_cfg = CharacterConfig.from_dict(self.db.get_setting("character", {}))
        self.personality_cfg = PersonalityConfig.from_dict(self.db.get_setting("personality", {}))
        self.ai_cfg = AIConfig.from_dict(self.db.get_setting("ai", {}))
        self.voice_cfg = VoiceConfig.from_dict(self.db.get_setting("voice", {}))

        # Safety default: mic, wake word, camera, and screen access ALL start OFF.
        self.perms = RuntimePermissions(
            aries_active=True,
            voice_enabled=True,
            mic_enabled=False,
            wake_word_active=False,
            monitoring_enabled=False,
            screen_window_allowed=False,
            screen_capture_allowed=False,
            camera_allowed=bool(self.db.get_setting("camera_permission_granted", False)),
            camera_enabled=False,
        )

        self.current_mood = Mood.SLEEPING
        self.last_ai_status: Optional[AIStatus] = None
        self.last_window: Optional[WindowSnapshot] = None
        self.watchdog_status_note = "Idle — start a focus session to activate watchdog."
        self._awaiting_focus_goal = False
        self._distraction_started_at: Optional[float] = None
        self._last_nudge_at = 0.0
        self._nudge_level = 0
        self._last_nudge_event_id: Optional[int] = None
        self._suppressed_triggers: set[str] = set()
        self._break_ends_at = 0.0
        self._last_focus_tick_at = time.time()
        self._last_tier3_at = 0.0
        self._bg_motion_seen = False
        self._pending_bg_sighting = ""
        self._turn_id = 0
        self._busy = False
        self._busy_lock = threading.Lock()
        self.last_timings = {"stt": 0.0, "llm": 0.0, "tts": 0.0}
        self._tts_requested_at = 0.0

        self.ai = AIBrain(self.ai_cfg)
        self.voice = VoiceManager(
            config=self.voice_cfg,
            gender=self.character_cfg.gender,
            on_speaking_change=self._on_speaking_from_worker,
            on_transcript=self._on_voice_transcript,
            on_wake_detected=self._on_wake_from_worker,
            on_mic_level=lambda lvl: self.mic_level_changed.emit(lvl),
            on_mic_state=self._on_mic_state_from_worker,
        )
        self.voice.prewarm_tts()

        # Isolated Vision child process (killed on Camera OFF & tied to Win32 Job Object)
        self.camera = VisionProcessManager(
            job_object=self.job_object,
            on_frame=lambda rgb, face: self.camera_frame_ready.emit(rgb, face),
            on_presence_event=self._on_camera_presence_event,
            on_state_change=self._on_camera_state_from_worker,
            away_seconds=float(WATCHDOG_PROFILES["balanced"]["away_sec"]),
        )

        self._focus_timer = QTimer(self)
        self._focus_timer.setInterval(1000)
        self._focus_timer.timeout.connect(self._on_focus_tick)
        self._focus_timer.start()

        self._screen_timer = QTimer(self)
        self._screen_timer.setInterval(4000)
        self._screen_timer.timeout.connect(self._on_screen_tick)

        self._reminder_timer = QTimer(self)
        self._reminder_timer.setInterval(15000)
        self._reminder_timer.timeout.connect(self._on_reminder_tick)
        self._reminder_timer.start()

        self.refresh_ai_status()

    # ── Settings & Helpers ───────────────────────────────────────────────────

    def get_user_name(self) -> str:
        return str(self.db.get_setting("user_name", "Boss") or "Boss")

    def set_user_name(self, name: str) -> None:
        self.db.set_setting("user_name", name.strip() or "Boss")

    def update_ai_config(self, cfg: AIConfig) -> None:
        self.ai_cfg = cfg
        self.db.set_setting("ai", cfg.to_dict())
        self.ai.update_config(cfg)
        self.refresh_ai_status()

    def update_voice_config(self, cfg: VoiceConfig) -> None:
        self.voice_cfg = cfg
        self.db.set_setting("voice", cfg.to_dict())
        self.voice.update_config(cfg, gender=self.character_cfg.gender)
        self.voice_config_changed.emit(cfg)

    def set_mood(self, mood: str) -> None:
        if mood in Mood.ALL and mood != self.current_mood:
            self.current_mood = mood
            self.mood_changed.emit(mood)

    def _speak_timed(self, text: str, mood: str = Mood.HAPPY, purge: bool = True) -> None:
        if not self.perms.voice_enabled:
            return
        self._tts_requested_at = time.time()
        self.voice.speak(text, mood=mood, purge=purge)

    def _has_vision_model(self) -> Optional[str]:
        vm = self.ai_cfg.vision_model.strip()
        if not vm:
            return None
        if self.last_ai_status and self.last_ai_status.available_models:
            for m in self.last_ai_status.available_models:
                if m == vm or m.startswith(vm + ":"):
                    return m
            return None
        return vm

    def _cancel_current_turn(self) -> int:
        self._turn_id += 1
        self.voice.stop_speaking()
        return self._turn_id

    # ── Emergency Stop (Ctrl+Alt+Q — independent of LLM) ─────────────────────

    def emergency_stop(self) -> None:
        """Immediately kill Vision process, stop mic/wake, cancel LLM turn & TTS."""
        self._cancel_current_turn()
        self.voice.stop_listening()
        self.camera.stop()
        self._screen_timer.stop()
        self.perms.mic_enabled = False
        self.perms.wake_word_active = False
        self.perms.camera_enabled = False
        self.perms.screen_window_allowed = False
        self.perms.screen_capture_allowed = False
        self.perms.monitoring_enabled = False
        self.last_window = None
        self.set_mood(Mood.SLEEPING)
        self.db.log_permission("emergency_stop", "TRIGGERED", "Ctrl+Alt+Q")
        self.system_notice.emit("EMERGENCY STOP — mic, vision process, screen, and speech halted.", "warn")
        self.permissions_changed.emit(self.perms)

    # ── Power / Voice / Mic / Camera / Screen ────────────────────────────────

    def set_aries_active(self, active: bool) -> None:
        self.perms.aries_active = bool(active)
        if not active:
            self.emergency_stop()
            self._reminder_timer.stop()
        else:
            self._reminder_timer.start()
            self.set_mood(Mood.ANNOYED)
        self.permissions_changed.emit(self.perms)

    def set_voice_enabled(self, enabled: bool) -> None:
        self.perms.voice_enabled = bool(enabled)
        self.voice.set_voice_enabled(enabled)
        self.db.log_permission("voice_output", "ON" if enabled else "OFF")
        self.permissions_changed.emit(self.perms)

    def stop_speaking(self) -> None:
        self._cancel_current_turn()

    def set_mic_enabled(
        self,
        enabled: bool,
        permission_granted_now: bool = False,
        wake_word_mode: Optional[bool] = None,
    ) -> bool:
        if not enabled:
            self.perms.mic_enabled = False
            self.perms.wake_word_active = False
            self.voice.stop_listening()
            self.set_mood(Mood.SLEEPING)
            self.db.log_permission("microphone", "OFF")
            self.permissions_changed.emit(self.perms)
            return True

        if not self.perms.aries_active:
            return False
        if permission_granted_now:
            self.db.set_setting("mic_permission_granted", True)
            self.db.log_permission("microphone", "GRANTED", "Explicit user approval")
        if not self.db.get_setting("mic_permission_granted", False):
            return False

        use_wake = (
            bool(self.voice_cfg.wake_word_enabled)
            if wake_word_mode is None
            else bool(wake_word_mode)
        )
        started = self.voice.start_listening(allowed=True, wake_word_mode=use_wake)
        self.perms.mic_enabled = started
        self.perms.wake_word_active = bool(started and use_wake)
        if started:
            self.set_mood(Mood.SLEEPING if use_wake else Mood.LISTENING)
            self.db.log_permission("microphone", "ON", "Wake mode" if use_wake else "Listen now")
        self.permissions_changed.emit(self.perms)
        return started

    def listen_command_now(self, permission_granted_now: bool = False) -> bool:
        if permission_granted_now:
            self.db.set_setting("mic_permission_granted", True)
            self.db.log_permission("microphone", "GRANTED", "Explicit user approval")
        if self.perms.mic_enabled and self.voice.mic_enabled:
            self.set_mood(Mood.LISTENING)
            self.voice.trigger_command_now()
            return True
        return self.set_mic_enabled(
            True, permission_granted_now=permission_granted_now, wake_word_mode=False
        )

    def revoke_mic_permission(self) -> None:
        self.set_mic_enabled(False)
        self.db.set_setting("mic_permission_granted", False)
        self.db.log_permission("microphone", "REVOKED")
        self.permissions_changed.emit(self.perms)

    def set_camera_enabled(self, enabled: bool, permission_granted_now: bool = False) -> bool:
        if not enabled:
            self.perms.camera_enabled = False
            self.camera.stop()
            self.db.log_permission("camera", "OFF", "Vision process terminated")
            self.permissions_changed.emit(self.perms)
            return True

        if not self.perms.aries_active:
            return False
        if permission_granted_now:
            self.perms.camera_allowed = True
            self.db.set_setting("camera_permission_granted", True)
            self.db.log_permission("camera", "GRANTED", "Explicit user approval")
        if not self.perms.camera_allowed:
            return False

        started = self.camera.start(allowed=True)
        self.perms.camera_enabled = started
        if started:
            self.db.log_permission("camera", "ON", "Isolated Vision process started")
            self.set_mood(Mood.LISTENING)
        self.permissions_changed.emit(self.perms)
        return started

    def revoke_camera_permission(self) -> None:
        self.set_camera_enabled(False)
        self.perms.camera_allowed = False
        self.db.set_setting("camera_permission_granted", False)
        self.db.log_permission("camera", "REVOKED")
        self.permissions_changed.emit(self.perms)

    def set_screen_access_enabled(self, enabled: bool) -> bool:
        if not enabled:
            self.perms.screen_window_allowed = False
            self.perms.screen_capture_allowed = False
            self.perms.monitoring_enabled = False
            self._screen_timer.stop()
            self.last_window = None
            self._distraction_started_at = None
            self.active_window_changed.emit(None)
            self.watchdog_status_note = "Screen access OFF — cannot verify window activity."
            self._emit_focus_state()
            self.db.log_permission("screen_access", "OFF")
            self.permissions_changed.emit(self.perms)
            return True

        if not self.perms.aries_active:
            return False
        self.perms.screen_window_allowed = True
        self.perms.screen_capture_allowed = True
        self.perms.monitoring_enabled = True
        self._screen_timer.start()
        self._on_screen_tick()
        self.db.log_permission("screen_access", "ON")
        self.permissions_changed.emit(self.perms)
        return True

    # ── Focus Watchdog Controls & Feedback (PDF Sections 8 & 9) ──────────────

    def start_focus_session(
        self, goal: str, target_minutes: int = 25, strictness: str = "balanced"
    ) -> Dict:
        session = self.productivity.start_focus_session(goal, target_minutes, strictness)
        self._awaiting_focus_goal = False
        self._distraction_started_at = None
        self._last_nudge_at = 0.0
        self._nudge_level = 0
        self._suppressed_triggers.clear()
        self._break_ends_at = 0.0
        self._last_focus_tick_at = time.time()
        prof = WATCHDOG_PROFILES.get(strictness, WATCHDOG_PROFILES["balanced"])
        self.camera.away_seconds = prof["away_sec"]
        self.watchdog_status_note = (
            "Monitoring quietly (stillness never triggers)."
            if (self.perms.screen_window_allowed or self.perms.camera_enabled)
            else "Timer running — enable Screen or Camera to observe activity."
        )
        self.set_mood(Mood.THINKING)
        self._emit_focus_state()
        self.productivity_changed.emit()
        return session

    def declare_break(self, minutes: int = 5) -> None:
        sess = self.productivity.get_active_focus_session()
        if not sess:
            return
        self.productivity.set_focus_status(sess["id"], "break")
        self._break_ends_at = time.time() + max(1, int(minutes)) * 60.0
        self._distraction_started_at = None
        self.watchdog_status_note = f"Break declared ({minutes}m)."
        self.set_mood(Mood.SLEEPING)
        self._emit_focus_state()
        self.productivity_changed.emit()

    def pause_or_resume_focus(self) -> Optional[Dict]:
        sess = self.productivity.get_active_focus_session()
        if not sess:
            return None
        new_status = "active" if sess["status"] in ("paused", "break") else "paused"
        self.productivity.set_focus_status(sess["id"], new_status)
        if new_status == "active":
            self._break_ends_at = 0.0
        self._last_focus_tick_at = time.time()
        self._distraction_started_at = None
        self.watchdog_status_note = (
            "Focus session active." if new_status == "active" else "Focus session paused."
        )
        self._emit_focus_state()
        self.productivity_changed.emit()
        return self.productivity.get_active_focus_session()

    def stop_focus_session(self, completed: bool = False) -> Optional[Dict]:
        sess = self.productivity.get_active_focus_session()
        if not sess:
            return None
        status = "completed" if completed else "stopped"
        self.productivity.set_focus_status(sess["id"], status)
        updated = self.productivity.db.fetch_one("SELECT * FROM focus_sessions WHERE id = ?", (sess["id"],)) or sess
        self._distraction_started_at = None
        self._break_ends_at = 0.0
        self.watchdog_status_note = self.productivity.format_honest_summary(updated)
        self.set_mood(Mood.HAPPY if completed else Mood.SLEEPING)
        self._emit_focus_state()
        self.productivity_changed.emit()
        return updated

    def submit_nudge_feedback(self, feedback: str) -> None:
        """PDF Section 9: record feedback ('studying', 'wrong_call') & suppress trigger."""
        sess = self.productivity.get_active_focus_session()
        ev = self.productivity.get_last_nudge_event(sess["id"] if sess else None)
        if ev:
            self.productivity.set_event_feedback(ev["id"], feedback)
            try:
                evidence = json.loads(ev.get("evidence_json") or "{}")
                trig = evidence.get("app") or ev.get("event_type", "")
                if trig:
                    self._suppressed_triggers.add(trig.lower())
            except Exception:
                pass
        self._distraction_started_at = None
        self.watchdog_status_note = f"Feedback saved ({feedback}) — trigger suppressed for this session."
        self.set_mood(Mood.HAPPY)
        self._emit_focus_state()

    def explain_last_nudge(self) -> str:
        ev = self.productivity.get_last_nudge_event()
        if not ev:
            return "No watchdog nudges have been recorded yet."
        return f"Event: {ev['event_type']} (level {ev['level']}, conf {ev['confidence']:.2f}) | Evidence: {ev['evidence_json']}"

    def _emit_focus_state(self) -> None:
        sess = self.productivity.get_active_focus_session()
        self.focus_state_changed.emit({"session": sess, "note": self.watchdog_status_note})

    def _fire_watchdog_nudge(
        self, session: Dict, event_type: str, confidence: float, evidence: Dict[str, Any], message: str
    ) -> None:
        trig_key = (evidence.get("app") or event_type).lower()
        if trig_key in self._suppressed_triggers:
            return
        if self._busy:
            return
        profile = WATCHDOG_PROFILES.get(session["strictness"], WATCHDOG_PROFILES["balanced"])
        now = time.time()
        if (now - self._last_nudge_at) < profile["cooldown_sec"]:
            return
        self._last_nudge_at = now
        self._nudge_level = min(3, self._nudge_level + 1)
        level = self._nudge_level

        ev_id = self.productivity.record_session_event(
            session["id"], event_type, level, confidence, evidence
        )
        self._last_nudge_event_id = ev_id
        self.productivity.update_focus_progress(session["id"], add_nudge=True)

        # Level 1 = bubble only; Level 2 = bubble + voice; Level 3 = ask confirm/end
        self.set_mood(Mood.SARCASTIC if level == 1 else (Mood.ANNOYED if level == 2 else Mood.ANGRY))
        full_msg = message if level < 3 else f"{message} Confirm you're still on it or end the session."
        self.system_notice.emit(full_msg, "event")
        self.nudge_feedback_available.emit({"event_id": ev_id, "level": level, "reason": full_msg})
        if level >= 2 and self.perms.voice_enabled:
            self._speak_timed(full_msg, mood=self.current_mood)

    def _on_focus_tick(self) -> None:
        sess = self.productivity.get_active_focus_session()
        if not sess or not self.perms.aries_active:
            self._last_focus_tick_at = time.time()
            return
        now = time.time()
        dt_sec = max(0.0, min(5.0, now - self._last_focus_tick_at))
        self._last_focus_tick_at = now

        if sess["status"] == "break":
            self.productivity.update_focus_progress(sess["id"], add_break=dt_sec)
            prof = WATCHDOG_PROFILES.get(sess["strictness"], WATCHDOG_PROFILES["balanced"])
            if self._break_ends_at and now > (self._break_ends_at + prof["break_overrun_sec"]):
                self._fire_watchdog_nudge(
                    sess, "break_overrun", 1.0,
                    {"overrun_s": int(now - self._break_ends_at)},
                    "Break's over.",
                )
            self._emit_focus_state()
            return

        if sess["status"] != "active":
            return

        # Count unobserved time honestly whenever neither screen nor fresh camera observation is available
        obs = self.camera.get_fresh_observation(max_age_sec=30.0)
        unobserved = 0.0 if (self.perms.screen_window_allowed or (obs and obs["frame_quality"] == "good")) else dt_sec
        self.productivity.update_focus_progress(sess["id"], add_elapsed=dt_sec, add_unobserved=unobserved)

        # Event-driven background scene check (never runs on steady quiet studying or low RAM)
        if obs and obs.get("frame_quality") == "good":
            motion = float(obs.get("motion") or 0.0)
            if motion >= 8.0:
                self._bg_motion_seen = True
            elif self._bg_motion_seen and motion < 4.0:
                self._maybe_trigger_background_vision_check(sess, obs)

        updated = self.productivity.get_active_focus_session()
        if not updated:
            return
        if updated["elapsed_seconds"] >= float(updated["target_minutes"]) * 60.0:
            done = self.stop_focus_session(completed=True)
            msg = f"Focus session done! {self.productivity.format_honest_summary(done or updated)}"
            self.system_notice.emit(msg, "event")
            self._speak_timed("Focus session completed. Good work.", mood=Mood.HAPPY)
            return
        self._emit_focus_state()

    def _on_screen_tick(self) -> None:
        if not (self.perms.aries_active and self.perms.screen_window_allowed):
            return
        snap = self.screen.get_active_window(allowed=True)
        if not snap:
            return
        self.last_window = snap
        self.active_window_changed.emit(snap)

        sess = self.productivity.get_active_focus_session()
        if not sess or sess["status"] != "active":
            self.watchdog_status_note = f"Visible: {snap.app_name} ({snap.category})"
            self._emit_focus_state()
            return

        distracted, reason = self.productivity.check_goal_alignment(
            sess["goal"], sess["category"], snap.app_name, snap.window_title, snap.category
        )
        now = time.time()
        if not distracted:
            self._distraction_started_at = None
            self.watchdog_status_note = f"Quiet — {reason}"
            self._emit_focus_state()
            return

        if snap.app_name.lower() in self._suppressed_triggers:
            self.watchdog_status_note = f"Suppressed ({snap.app_name})"
            self._emit_focus_state()
            return

        if self._distraction_started_at is None:
            self._distraction_started_at = now
        self.productivity.update_focus_progress(sess["id"], add_distraction=4.0)
        profile = WATCHDOG_PROFILES.get(sess["strictness"], WATCHDOG_PROFILES["balanced"])
        distracted_for = now - self._distraction_started_at
        self.watchdog_status_note = f"Off-goal ({int(distracted_for)}s): {snap.app_name}"
        self._emit_focus_state()

        if distracted_for >= profile["grace_sec"]:
            self._fire_watchdog_nudge(
                sess,
                "distracting_window",
                0.9,
                {"app": snap.app_name, "title": snap.window_title[:90], "sustained_s": int(distracted_for)},
                f"Is {snap.app_name} part of '{sess['goal']}'?",
            )

    # ── Fast Local Intent Router (Zero LLM Wait!) ────────────────────────────

    def _reply_local(self, text: str, mood: str = Mood.LISTENING, followup: bool = False) -> bool:
        self.set_mood(mood)
        self.memory.add_message("assistant", text, mood=mood, source="action")
        self.reply_ready.emit(text, mood, "action")
        self._speak_timed(text, mood=mood, purge=True)
        if followup:
            self.voice.request_followup_listen()
        return True

    def _try_local_command(self, text: str) -> bool:
        if _STOP_SPEAK_RE.match(text):
            self._cancel_current_turn()
            return True
        if _WHY_RE.search(text):
            return self._reply_local(self.explain_last_nudge(), Mood.THINKING)

        if self._awaiting_focus_goal:
            sess = self.start_focus_session(text.strip(), target_minutes=25, strictness="balanced")
            return self._reply_local(
                f"Focus started on '{sess['goal']}' for 25 minutes. I'll stay quiet while you work.",
                Mood.THINKING,
            )

        if _OPEN_CAM_RE.search(text):
            if self.perms.camera_enabled:
                return self._reply_local("Camera is already open.", Mood.ANNOYED)
            if self.perms.camera_allowed:
                self.set_camera_enabled(True)
                return self._reply_local("Camera is on.", Mood.LISTENING)
            self.camera_permission_needed.emit(True)
            return self._reply_local("Approve the camera permission prompt first.", Mood.LISTENING)
        if _CLOSE_CAM_RE.search(text):
            self.set_camera_enabled(False)
            return self._reply_local("Vision process terminated and camera released.", Mood.SLEEPING)

        if _OPEN_SCR_RE.search(text):
            if self.perms.screen_capture_allowed:
                return self._reply_local("Screen access is already active.", Mood.ANNOYED)
            self.screen_permission_needed.emit(True)
            return self._reply_local("Approve screen access first.", Mood.LISTENING)
        if _CLOSE_SCR_RE.search(text):
            self.set_screen_access_enabled(False)
            return self._reply_local("Screen access stopped.", Mood.SLEEPING)

        m_start = _FOCUS_START_RE.search(text)
        if m_start:
            mins = int(m_start.group(1)) if m_start.group(1) else 25
            goal = (m_start.group(2) or "").strip()
            if not goal:
                pending = self.productivity.list_tasks("pending")
                if pending:
                    goal = pending[0]["title"]
                else:
                    self._awaiting_focus_goal = True
                    return self._reply_local("What's your goal for this focus session?", Mood.LISTENING, followup=True)
            sess = self.start_focus_session(goal, target_minutes=mins, strictness="balanced")
            return self._reply_local(f"Focus session started: '{sess['goal']}' for {mins}m.", Mood.THINKING)

        m_goal = _FOCUS_GOAL_SET_RE.match(text)
        if m_goal and not self.productivity.get_active_focus_session():
            goal = m_goal.group(1).strip().rstrip(".")
            if len(goal) >= 3:
                sess = self.start_focus_session(goal, target_minutes=25, strictness="balanced")
                return self._reply_local(f"Tracking '{sess['goal']}' for 25 minutes.", Mood.THINKING)

        m_break = _FOCUS_BREAK_RE.search(text)
        if m_break and self.productivity.get_active_focus_session():
            mins = int(m_break.group(1)) if m_break.group(1) else 5
            self.declare_break(mins)
            return self._reply_local(f"Break started for {mins} minutes.", Mood.SLEEPING)

        if _FOCUS_PAUSE_RE.search(text):
            s = self.productivity.get_active_focus_session()
            if s and s["status"] == "active":
                self.pause_or_resume_focus()
                return self._reply_local("Focus paused.", Mood.SLEEPING)
            return self._reply_local("No active session to pause.", Mood.ANNOYED)
        if _FOCUS_RESUME_RE.search(text):
            s = self.productivity.get_active_focus_session()
            if s and s["status"] in ("paused", "break"):
                self.pause_or_resume_focus()
                return self._reply_local("Focus resumed.", Mood.THINKING)
            return self._reply_local("No paused session right now.", Mood.ANNOYED)
        if _FOCUS_STOP_RE.search(text):
            s = self.stop_focus_session(completed=False)
            return self._reply_local(
                self.productivity.format_honest_summary(s) if s else "No session running.",
                Mood.SLEEPING,
            )
        if _FOCUS_STATUS_RE.search(text):
            s = self.productivity.get_active_focus_session()
            return self._reply_local(
                self.productivity.format_honest_summary(s) if s else "No focus session running.",
                Mood.THINKING,
            )

        # Tier 3 Camera Intelligence (Option A): clean frame -> Moondream plain caption -> unload -> Llama 1B goal reasoning
        if _CAM_VISION_RE.search(text):
            if not self.perms.camera_enabled:
                return self._reply_local("Camera is off. Click Cam or say 'open camera'.", Mood.ANNOYED)
            obs = self.camera.get_fresh_observation(max_age_sec=15.0)
            if obs and obs.get("frame_quality") in ("covered_or_dark", "poor_blur"):
                self.camera_observation_ready.emit(f"Cannot tell ({obs['frame_quality']})")
                return self._reply_local(
                    f"I can't tell right now — camera frame looks {obs['frame_quality'].replace('_', ' ')}.",
                    Mood.ANNOYED,
                )
            if not self._has_vision_model():
                present = (obs or {}).get("present", {}).get("value")
                summary = "I can detect a face at your desk." if present else "I don't see a face right now."
                return self._reply_local(f"{summary} Set a vision model in Settings for scene understanding.", Mood.ANNOYED)
            img = self.camera.capture_frame_base64()
            if not img:
                return self._reply_local("Webcam is still warming up — ask again in a second.", Mood.ANNOYED)
            self._last_tier3_at = time.time()
            self._dispatch_camera_intelligence(text, img, obs=obs, is_background=False)
            return True

        # Screen Vision / Goal check: unload chat model before screenshot vision
        if _SCREEN_VISION_RE.search(text):
            if not self.perms.screen_window_allowed:
                return self._reply_local("Screen access is off. Click Screen first.", Mood.ANNOYED)
            self._on_screen_tick()
            snap = self.last_window
            if not snap:
                return self._reply_local("Could not read active window right now.", Mood.ANNOYED)
            if self._has_vision_model():
                img = self.screen.capture_screen_base64(allowed=True)
                if img:
                    self._last_tier3_at = time.time()
                    self._dispatch_llm_turn(text, source="screen", voice_mode=True, image_base64=img, save_user_event=False)
                    return True
            sess = self.productivity.get_active_focus_session()
            if sess and sess["status"] == "active":
                distracted, reason = self.productivity.check_goal_alignment(
                    sess["goal"], sess["category"], snap.app_name, snap.window_title, snap.category
                )
                return self._reply_local(
                    f"{'Off-goal' if distracted else 'Aligned'}: {snap.app_name} — '{snap.window_title[:60]}'.",
                    Mood.ANNOYED if distracted else Mood.HAPPY,
                )
            return self._reply_local(f"Active window: {snap.app_name} — '{snap.window_title[:60]}' ({snap.category}).", Mood.LISTENING)

        action = try_safe_desktop_action(text)
        if action is not None:
            ok, msg = action
            return self._reply_local(msg, Mood.HAPPY if ok else Mood.ANNOYED)

        return False

    # ── AI Interaction (Turn ID + Slow-Request Ack + Streaming TTS) ──────────

    def refresh_ai_status(self) -> None:
        def _worker() -> None:
            status = self.ai.check_status()
            self.last_ai_status = status
            if status.connected and status.provider == "ollama" and status.available_models:
                changed = False
                chat_ok = any(
                    m == self.ai_cfg.ollama_model or m.startswith(self.ai_cfg.ollama_model + ":")
                    for m in status.available_models
                )
                if not chat_ok:
                    text_candidates = [
                        m for m in status.available_models
                        if not any(v in m.lower() for v in ("moondream", "llava"))
                    ]
                    self.ai_cfg.ollama_model = text_candidates[0] if text_candidates else status.available_models[0]
                    changed = True
                if not self.ai_cfg.vision_model.strip():
                    for m in status.available_models:
                        if any(v in m.lower() for v in ("moondream", "llava", "vl")):
                            self.ai_cfg.vision_model = m
                            changed = True
                            break
                if changed:
                    self.db.set_setting("ai", self.ai_cfg.to_dict())
                    self.ai.update_config(self.ai_cfg)
                    status = self.ai.check_status()
                    self.last_ai_status = status
            self.ai_status_changed.emit(status)

        threading.Thread(target=_worker, daemon=True).start()

    def send_user_message(self, text: str, source: str = "chat") -> None:
        clean = text.strip()
        if not clean:
            return
        if not self.perms.aries_active:
            self.system_notice.emit("Aries is paused.", "warn")
            return

        explicit = self.memory.detect_explicit_memory(clean)
        if explicit:
            self.memory.add_memory(explicit, category="fact", importance=4, source="user")
            self.memories_changed.emit()
            self.system_notice.emit(f'Remembered: "{explicit}"', "info")

        self.memory.add_message("user", clean, mood=self.current_mood, source=source)
        self.user_message_added.emit(clean, self.current_mood, source)

        if self._try_local_command(clean):
            return

        self._dispatch_llm_turn(clean, source=source, voice_mode=(source == "voice"), image_base64=None, save_user_event=False)

    def _maybe_trigger_background_vision_check(self, sess: Dict[str, Any], obs: Dict[str, Any]) -> None:
        """Run an optional low-frequency Moondream check ONLY after a settled scene change."""
        if not (self.perms.camera_enabled and self.perms.aries_active and sess.get("status") == "active"):
            return
        if not self._has_vision_model() or self._busy:
            return
        now = time.time()
        if (now - self._last_tier3_at) < _BG_VISION_COOLDOWN_SEC:
            return
        if check_free_ram_mb() < _MIN_FREE_RAM_FOR_BG_VISION_MB:
            return
        img = self.camera.capture_frame_base64()
        if not img:
            return
        self._bg_motion_seen = False
        self._last_tier3_at = now
        self._dispatch_camera_intelligence(
            "Check if the desk scene aligns with the active focus goal.",
            img,
            obs=obs,
            is_background=True,
        )

    def _dispatch_camera_intelligence(
        self,
        user_prompt: str,
        image_base64: str,
        obs: Optional[Dict[str, Any]] = None,
        is_background: bool = False,
    ) -> None:
        """Option A pipeline: Moondream plain caption (unload) -> confirmed-vs-uncertain -> Llama 3.2 1B reasoning."""
        with self._busy_lock:
            if self._busy:
                if not is_background:
                    self.system_notice.emit("Still thinking about the last message — hang on.", "info")
                return
            self._busy = True

        self._turn_id += 1
        my_turn = self._turn_id
        if not is_background:
            self.thinking_changed.emit(True)
            self.set_mood(Mood.THINKING)
        self.camera_observation_ready.emit("Analyzing scene...")
        t_start = time.time()

        def _worker() -> None:
            try:
                # Never pin chat + vision models together on 8 GB RAM laptops
                if self.ai_cfg.ollama_model.strip():
                    self.ai.unload_model(self.ai_cfg.ollama_model)

                cap_resp = self.ai.describe_image_plain(image_base64, num_predict=80)
                if my_turn != self._turn_id:
                    return
                if not cap_resp.ok:
                    self.camera_observation_ready.emit("Vision check failed")
                    if not is_background:
                        self.set_mood(Mood.ANNOYED)
                        self.system_notice.emit(cap_resp.error, "error")
                    return

                screen_desc = (
                    self.screen.describe_for_prompt(self.last_window)
                    if (self.perms.screen_window_allowed and self.last_window)
                    else ""
                )
                evidence = build_visual_evidence(obs, cap_resp.text, screen_desc=screen_desc)
                uncertain = evidence["uncertain_vlm"]
                objs = ", ".join(uncertain["objects"][:4]) or "unclear"
                short_note = f"{uncertain['activity_hint']} · {objs} (tentative)"
                self.camera_observation_ready.emit(short_note)

                sess = self.productivity.get_active_focus_session()
                goal_text = sess["goal"] if sess else "No active focus session"
                goal_cat = sess["category"] if sess else "studying"
                verdict, verdict_reason = (
                    assess_visual_goal_alignment(evidence, goal_cat)
                    if sess else ("uncertain", "no active focus session")
                )
                # Background check stays completely quiet unless deterministic gate flags conflict
                if is_background and verdict != "conflict":
                    self._pending_bg_sighting = ""
                    self.watchdog_status_note = f"Camera check quiet ({verdict}) — {short_note}"
                    self._emit_focus_state()
                    return

                conf = evidence["confirmed"]
                face_str = (
                    "face confirmed at desk" if conf.get("face_detected") is True
                    else ("no face confirmed" if conf.get("face_detected") is False else "face unclear")
                )
                sys_prompt = (
                    "You are Aries, a sharp, honest desktop companion. "
                    "Reply in 1-2 short natural spoken sentences using ONLY the facts below. "
                    "Say 'looks like' for tentative camera objects, and never use brackets or 'Caption:' labels."
                )
                reasoning_prompt = (
                    f"User request: {user_prompt}\n"
                    f"Active goal: {goal_text}\n"
                    f"Confirmed locally: {face_str}; frame={conf.get('frame_quality')}"
                    + (f"; window={conf['active_window']}" if conf.get("active_window") else "")
                    + f"\nTentative single-frame camera caption: {uncertain['caption']}\n"
                    f"Detected objects (tentative): {', '.join(uncertain['objects']) or 'none'}\n"
                    f"Assessment: {verdict} ({verdict_reason})"
                )
                r_resp = self.ai.chat(
                    sys_prompt,
                    [{"role": "user", "content": reasoning_prompt}],
                    num_predict=65,
                    num_ctx=1024,
                )
                if my_turn != self._turn_id:
                    return

                self.last_timings["stt"] = round(self.voice.last_stt_latency_sec, 2)
                self.last_timings["llm"] = round(time.time() - t_start, 2)
                self.timings_changed.emit(dict(self.last_timings))

                if not r_resp.ok:
                    if not is_background:
                        fallback_txt = f"Looks like {uncertain['caption']}"
                        self.memory.add_message("assistant", fallback_txt, mood=Mood.THINKING, source="camera")
                        self.reply_ready.emit(fallback_txt, Mood.THINKING, "camera")
                        self._speak_timed(fallback_txt, mood=Mood.THINKING)
                    return

                mood, reply_text = parse_mood_tag(r_resp.text, fallback=Mood.THINKING)
                # Strip any leaked [MOOD:...] or [Caption: ...] wrapper so TTS speaks naturally
                reply_text = re.sub(r"\[MOOD:[^\]]*\]", "", reply_text, flags=re.I).strip()
                reply_text = re.sub(
                    r"\[\s*caption\s*:\s*([^\]]+?)\s*\]",
                    r"\1",
                    reply_text,
                    flags=re.I,
                ).strip()
                reply_text = re.sub(r"^\s*caption\s*:\s*", "", reply_text, flags=re.I).strip()
                if is_background:
                    # 2-sighting rule prevents single-frame VLM hallucinations from interrupting
                    sig = uncertain["activity_hint"]
                    if sess and verdict == "conflict":
                        if self._pending_bg_sighting == sig:
                            self._pending_bg_sighting = ""
                            self._fire_watchdog_nudge(
                                sess,
                                f"camera_{sig}",
                                0.65,
                                evidence,
                                reply_text or f"Looks like a possible '{sig}' check-in — still on '{sess['goal']}'?",
                            )
                        else:
                            self._pending_bg_sighting = sig
                            self.watchdog_status_note = f"Noted tentative {sig} (waiting for 2nd sighting)."
                            self._emit_focus_state()
                    return

                final_text = reply_text or f"Looks like {uncertain['caption']}"
                self.memory.add_message("assistant", final_text, mood=mood, source="camera")
                self.set_mood(mood)
                self.reply_ready.emit(final_text, mood, "camera")
                if self.perms.voice_enabled and self.voice_cfg.auto_speak_replies:
                    self._speak_timed(final_text, mood=mood, purge=True)
            finally:
                with self._busy_lock:
                    self._busy = False
                if not is_background:
                    self.thinking_changed.emit(False)

        threading.Thread(target=_worker, daemon=True).start()

    def _dispatch_llm_turn(
        self,
        user_prompt: str,
        source: str,
        voice_mode: bool,
        image_base64: Optional[str],
        save_user_event: bool,
        fallback_mood: str = Mood.ANNOYED,
    ) -> None:
        with self._busy_lock:
            if self._busy:
                self.system_notice.emit("Still thinking about the last message — hang on.", "info")
                return
            self._busy = True

        self._turn_id += 1
        my_turn = self._turn_id
        self.thinking_changed.emit(True)
        self.set_mood(Mood.THINKING)
        t_start = time.time()

        def _worker() -> None:
            try:
                # Free the text model before loading the vision model on 8GB RAM laptops
                if image_base64 and self.ai_cfg.ollama_model.strip():
                    self.ai.unload_model(self.ai_cfg.ollama_model)

                mem_block = self.memory.format_for_prompt(query=user_prompt, max_items=6 if voice_mode else 14)
                active_sess = self.productivity.get_active_focus_session()
                prod_block = (
                    (f"Active focus goal: {active_sess['goal']} ({active_sess['status']})" if active_sess else "")
                    if voice_mode
                    else self.productivity.format_for_prompt()
                )
                screen_ctx = (
                    self.screen.describe_for_prompt(self.last_window)
                    if (self.perms.screen_window_allowed and self.last_window)
                    else ""
                )
                cam_ctx = ""
                if source == "camera":
                    sys_prompt = "Describe directly what you see in this image and answer the user's question in 1-2 plain natural sentences."
                elif source == "screen":
                    sys_prompt = "Describe directly what is visible on this screen and answer the user's question in 1-2 plain natural sentences."
                else:
                    sys_prompt = self.personality.build_system_prompt(
                        character=self.character_cfg,
                        personality=self.personality_cfg,
                        user_name=self.get_user_name(),
                        memory_block=mem_block,
                        productivity_block=prod_block,
                        screen_context=screen_ctx,
                        camera_context=cam_ctx,
                        voice_mode=voice_mode,
                    )

                history = (
                    [{"role": "user", "content": user_prompt}]
                    if image_base64
                    else (
                        self.memory.get_messages_for_llm(limit=4) + [{"role": "user", "content": user_prompt}]
                        if save_user_event
                        else self.memory.get_messages_for_llm(limit=4 if voice_mode else 10)
                    )
                )

                raw_buf = ""
                mood_resolved = False
                detected_mood = fallback_mood
                spoken_up_to = 0
                first_spoken = False

                def _on_token(tok: str) -> None:
                    nonlocal raw_buf, mood_resolved, detected_mood, spoken_up_to, first_spoken
                    if my_turn != self._turn_id:
                        return
                    raw_buf += tok
                    if not mood_resolved and ("]" in raw_buf or len(raw_buf) >= 36):
                        detected_mood, _ = parse_mood_tag(raw_buf, fallback=fallback_mood)
                        mood_resolved = True
                        self.set_mood(detected_mood)
                    if not (self.perms.voice_enabled and self.voice_cfg.auto_speak_replies and voice_mode and mood_resolved):
                        return
                    _, clean_so_far = parse_mood_tag(raw_buf, fallback=detected_mood)
                    rem = clean_so_far[spoken_up_to:]
                    parts = _SENTENCE_SPLIT_RE.split(rem)
                    if len(parts) > 1:
                        for complete in parts[:-1]:
                            s = complete.strip()
                            if len(s) >= 3:
                                self._speak_timed(s, mood=detected_mood, purge=(not first_spoken))
                                first_spoken = True
                        spoken_up_to = len(clean_so_far) - len(parts[-1])

                resp = self.ai.chat(
                    sys_prompt,
                    history,
                    image_base64=image_base64,
                    num_predict=95 if voice_mode else None,
                    num_ctx=1024,
                    on_token=_on_token,
                )
                if my_turn != self._turn_id:
                    return  # Discarded because user cancelled / emergency stopped

                self.last_timings["stt"] = round(self.voice.last_stt_latency_sec, 2)
                self.last_timings["llm"] = round(time.time() - t_start, 2)
                self.timings_changed.emit(dict(self.last_timings))

                if not resp.ok:
                    self.set_mood(Mood.ANNOYED)
                    self.system_notice.emit(resp.error, "error")
                    return

                mood, text = parse_mood_tag(resp.text, fallback=detected_mood)
                cleaned_text, new_mems = self.memory.extract_memory_tags(text)
                if new_mems:
                    for cat, content in new_mems:
                        self.memory.add_memory(content, category=cat, importance=3, source="aries")
                    self.memories_changed.emit()

                final_text = cleaned_text.strip()
                if not final_text:
                    # Never save or speak a bare [MOOD:...] tag when 1B emits nothing after it
                    final_text = "Sorry, I blanked out — say that again?"
                self.memory.add_message("assistant", final_text, mood=mood, source=source)
                self.set_mood(mood)
                self.reply_ready.emit(final_text, mood, source)

                if self.perms.voice_enabled and self.voice_cfg.auto_speak_replies:
                    if voice_mode and first_spoken:
                        tail = final_text[spoken_up_to:].strip()
                        if len(tail) >= 2:
                            self._speak_timed(tail, mood=mood, purge=False)
                    else:
                        self._speak_timed(final_text, mood=mood, purge=True)
                # Return quietly to wake-word mode after answering (prevents echo/noise loops)
            finally:
                with self._busy_lock:
                    self._busy = False
                self.thinking_changed.emit(False)

        threading.Thread(target=_worker, daemon=True).start()

    # ── Callbacks ────────────────────────────────────────────────────────────

    def _on_speaking_from_worker(self, speaking: bool) -> None:
        if speaking and self._tts_requested_at > 0:
            self.last_timings["tts"] = round(max(0.0, time.time() - self._tts_requested_at), 2)
            self._tts_requested_at = 0.0
            self.timings_changed.emit(dict(self.last_timings))
        self.speaking_changed.emit(speaking)

    def announce_startup(self) -> None:
        """Speak one brief casual greeting when Aries launches (no goal nagging)."""
        if not self.perms.aries_active:
            return
        greeting = random.choice(STARTUP_GREETINGS)
        self.set_mood(Mood.HAPPY)
        self.system_notice.emit(greeting, "event")
        if self.perms.voice_enabled:
            self._speak_timed(greeting, mood=Mood.HAPPY, purge=True)

    def _on_wake_from_worker(self) -> None:
        if not self.perms.aries_active:
            return
        self._cancel_current_turn()
        self.set_mood(Mood.LISTENING)
        cue = random.choice(WAKE_RESPONSES)
        self.system_notice.emit(cue, "event")
        self._speak_timed(cue, mood=Mood.LISTENING, purge=True)

    def _on_voice_transcript(self, text: str) -> None:
        if not self.perms.aries_active:
            return
        self.last_timings["stt"] = round(self.voice.last_stt_latency_sec, 2)
        self.timings_changed.emit(dict(self.last_timings))
        self.send_user_message(text, source="voice")

    def _on_mic_state_from_worker(self, active: bool, message: str) -> None:
        if not active and self.perms.mic_enabled:
            self.perms.mic_enabled = False
            self.perms.wake_word_active = False
            self.permissions_changed.emit(self.perms)
        elif active and self.voice.listen_mode == "command" and not self._busy:
            self.set_mood(Mood.LISTENING)
        self.mic_state_changed.emit(active, message)

    def _on_camera_state_from_worker(self, active: bool, message: str) -> None:
        if not active and self.perms.camera_enabled:
            self.perms.camera_enabled = False
            self.permissions_changed.emit(self.perms)
        self.camera_state_changed.emit(active, message)

    def _on_camera_presence_event(self, event: str, seconds: float) -> None:
        if not self.perms.camera_enabled:
            return
        sess = self.productivity.get_active_focus_session()
        if not sess or sess["status"] != "active":
            return
        if event == "left_desk":
            self.productivity.update_focus_progress(sess["id"], add_away=seconds)
            self._fire_watchdog_nudge(
                sess,
                "away_no_break",
                0.88,
                {"away_s": int(seconds)},
                "Taking a break? Tell me when you're back.",
            )

    def _on_reminder_tick(self) -> None:
        if not self.perms.aries_active:
            return
        cooldown = float(self.db.get_setting("reminder_cooldown_seconds", 180))
        due = self.productivity.get_due_reminders(repeat_cooldown=cooldown)
        if not due:
            return
        rem = due[0]
        count = self.productivity.mark_reminder_triggered(rem["id"])
        self.productivity_changed.emit()
        mood = Mood.ANGRY if count >= 3 else (Mood.SARCASTIC if count == 2 else Mood.ANNOYED)
        msg = f"Reminder #{count}: {rem['title']}"
        self.set_mood(mood)
        self.system_notice.emit(msg, "event")
        self._speak_timed(msg, mood=mood)

    def shutdown(self) -> None:
        self._focus_timer.stop()
        self._screen_timer.stop()
        self._reminder_timer.stop()
        self.camera.stop()
        self.voice.shutdown()
        self.job_object.close()
        self.db.close()
