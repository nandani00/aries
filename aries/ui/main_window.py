"""Functional Watchdog Hub UI for ARIES.

Prioritizes utility: Voice, Focus Session, Current Goal, Session Status,
Camera, Screen Access, and separated STT/LLM/TTS latency readout.
The brown-haired hoodie character is a compact visual identity badge.
"""

from __future__ import annotations

import datetime as dt
import time
from typing import Optional

import psutil
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from aries.config import (
    AIConfig,
    ActivityCategory,
    MOOD_COLORS,
    MOOD_LABELS,
    Mood,
    RECOMMENDED_OLLAMA_MODELS,
    VoiceConfig,
)
from aries.controller import AriesController
from aries.memory import MEMORY_CATEGORIES
from aries.screen_awareness import WindowSnapshot
from aries.ui.character_widget import AriesCharacterWidget
from aries.ui.permission_dialog import confirm_permission
from aries.ui.theme import build_stylesheet
from aries.voice import faster_whisper_available, list_input_devices, vosk_available


class MainWindow(QMainWindow):
    """Compact functional personal AI watchdog hub (opens directly on launch)."""

    toggle_camera_requested = Signal()
    toggle_screen_requested = Signal()
    toggle_floating_requested = Signal()
    quit_requested = Signal()

    def __init__(self, controller: AriesController) -> None:
        super().__init__()
        self.ctrl = controller
        self.setWindowTitle("ARIES — Personal AI Watchdog")
        self.resize(540, 680)
        self.setMinimumSize(460, 560)
        self.setStyleSheet(build_stylesheet(self.ctrl.character_cfg.accent_color))

        self._build_ui()
        self._connect_signals()
        self._load_data()
        self._refresh_permission_ui()
        self._refresh_focus_ui()

        self._sys_timer = QTimer(self)
        self._sys_timer.setInterval(4000)
        self._sys_timer.timeout.connect(self._update_metrics)
        self._sys_timer.start()
        self._update_metrics()

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        # ── Compact Identity & Device Header ─────────────────────────────────
        hdr_card = QFrame()
        hdr_card.setObjectName("card")
        hl = QHBoxLayout(hdr_card)
        hl.setContentsMargins(10, 8, 10, 8)
        hl.setSpacing(10)

        self.mini_avatar = AriesCharacterWidget(self.ctrl.character_cfg, interactive=False)
        self.mini_avatar.setFixedSize(64, 64)
        hl.addWidget(self.mini_avatar)

        id_col = QVBoxLayout()
        id_col.setSpacing(2)
        title_row = QHBoxLayout()
        title = QLabel("ARIES")
        title.setStyleSheet("font-size: 16px; font-weight: 800; letter-spacing: 2px; color: #E8ECF8;")
        title_row.addWidget(title)
        self.mood_badge = QLabel("Sleeping")
        self.mood_badge.setObjectName("badgeOff")
        self.mood_badge.setFixedHeight(22)
        self.mood_badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_row.addWidget(self.mood_badge)
        title_row.addStretch()

        self.quit_btn = QPushButton("Stop App")
        self.quit_btn.setToolTip("Stop Aries completely (releases camera, mic, screen & exits)")
        self.quit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.quit_btn.setStyleSheet(
            "QPushButton { background: rgba(232,96,110,0.20); border: 1px solid #E8606E; "
            "color: #FF9BA4; border-radius: 6px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
            "QPushButton:hover { background: #E8606E; color: #FFFFFF; }"
        )
        self.quit_btn.clicked.connect(self.quit_requested.emit)
        title_row.addWidget(self.quit_btn)
        id_col.addLayout(title_row)

        # Device quick controls: Voice | Wake/Mic | Camera | Screen
        dev_row = QHBoxLayout()
        dev_row.setSpacing(5)
        self.cam_btn = QPushButton("Cam: OFF")
        self.cam_btn.setObjectName("toggleBtn")
        self.cam_btn.setCheckable(True)
        self.cam_btn.clicked.connect(self.toggle_camera_requested.emit)
        dev_row.addWidget(self.cam_btn)

        self.mic_btn = QPushButton("Mic: OFF")
        self.mic_btn.setObjectName("micToggle")
        self.mic_btn.setCheckable(True)
        self.mic_btn.clicked.connect(self._on_mic_toggle)
        dev_row.addWidget(self.mic_btn)

        self.screen_btn = QPushButton("Screen: OFF")
        self.screen_btn.setObjectName("toggleBtn")
        self.screen_btn.setCheckable(True)
        self.screen_btn.clicked.connect(self.toggle_screen_requested.emit)
        dev_row.addWidget(self.screen_btn)

        self.voice_btn = QPushButton("Voice: ON")
        self.voice_btn.setObjectName("toggleBtn")
        self.voice_btn.setCheckable(True)
        self.voice_btn.clicked.connect(lambda: self.ctrl.set_voice_enabled(not self.ctrl.perms.voice_enabled))
        dev_row.addWidget(self.voice_btn)
        id_col.addLayout(dev_row)
        hl.addLayout(id_col, 1)

        outer.addWidget(hdr_card)

        # ── Focus Watchdog Status Card (Core Feature!) ───────────────────────
        focus_card = QFrame()
        focus_card.setObjectName("card")
        fl = QVBoxLayout(focus_card)
        fl.setContentsMargins(12, 9, 12, 9)
        fl.setSpacing(6)

        goal_row = QHBoxLayout()
        self.goal_edit = QLineEdit()
        self.goal_edit.setPlaceholderText("Current goal (e.g., Study OS Chapter 4 / Finish API bug)...")
        goal_row.addWidget(self.goal_edit, 1)

        self.focus_mins_spin = QSpinBox()
        self.focus_mins_spin.setRange(5, 180)
        self.focus_mins_spin.setValue(25)
        self.focus_mins_spin.setSuffix("m")
        self.focus_mins_spin.setFixedWidth(64)
        goal_row.addWidget(self.focus_mins_spin)

        self.strict_combo = QComboBox()
        self.strict_combo.addItem("Relaxed", "relaxed")
        self.strict_combo.addItem("Balanced", "balanced")
        self.strict_combo.addItem("Strict", "strict")
        self.strict_combo.setCurrentIndex(1)
        self.strict_combo.setFixedWidth(108)
        goal_row.addWidget(self.strict_combo)
        fl.addLayout(goal_row)

        stat_row = QHBoxLayout()
        self.focus_timer_lbl = QLabel("00:00 / 25:00")
        self.focus_timer_lbl.setStyleSheet("font-size: 16px; font-weight: 800; color: #8FA8E8;")
        stat_row.addWidget(self.focus_timer_lbl)

        self.focus_note_lbl = QLabel("Idle — set a goal and start focus.")
        self.focus_note_lbl.setStyleSheet("font-size: 11px; color: #9BA6C4;")
        self.focus_note_lbl.setWordWrap(True)
        stat_row.addWidget(self.focus_note_lbl, 1)

        self.focus_start_btn = QPushButton("Start Focus")
        self.focus_start_btn.setObjectName("primaryBtn")
        self.focus_start_btn.clicked.connect(self._on_focus_start_or_pause)
        stat_row.addWidget(self.focus_start_btn)

        self.focus_stop_btn = QPushButton("Stop")
        self.focus_stop_btn.setObjectName("dangerBtn")
        self.focus_stop_btn.setEnabled(False)
        self.focus_stop_btn.clicked.connect(lambda: self.ctrl.stop_focus_session(completed=False))
        stat_row.addWidget(self.focus_stop_btn)
        fl.addLayout(stat_row)

        self.focus_progress = QProgressBar()
        self.focus_progress.setRange(0, 100)
        self.focus_progress.setValue(0)
        self.focus_progress.setFixedHeight(7)
        self.focus_progress.setTextVisible(False)
        fl.addWidget(self.focus_progress)

        # PDF Section 9 Watchdog feedback strip
        fb_row = QHBoxLayout()
        fb_row.setSpacing(4)
        for lbl, action in (
            ("I'm studying", lambda: self.ctrl.submit_nudge_feedback("studying")),
            ("Break 5 min", lambda: self.ctrl.declare_break(5)),
            ("Wrong call", lambda: self.ctrl.submit_nudge_feedback("wrong_call")),
            ("Why?", lambda: QMessageBox.information(self, "Watchdog Evidence", self.ctrl.explain_last_nudge())),
        ):
            b = QPushButton(lbl)
            b.setStyleSheet("font-size: 11px; padding: 3px 8px;")
            b.clicked.connect(action)
            fb_row.addWidget(b)
        fb_row.addStretch()
        fl.addLayout(fb_row)
        outer.addWidget(focus_card)

        # Live mic level strip (only visible when mic ON)
        self.mic_bar_frame = QFrame()
        self.mic_bar_frame.setObjectName("card")
        mb = QHBoxLayout(self.mic_bar_frame)
        mb.setContentsMargins(10, 5, 10, 5)
        self.mic_status_lbl = QLabel("Mic OFF")
        self.mic_status_lbl.setStyleSheet("font-size: 11px; color: #67C8F0; font-weight: 700;")
        mb.addWidget(self.mic_status_lbl)
        self.mic_level_bar = QProgressBar()
        self.mic_level_bar.setRange(0, 100)
        self.mic_level_bar.setFixedHeight(7)
        self.mic_level_bar.setTextVisible(False)
        mb.addWidget(self.mic_level_bar, 1)
        self.mic_bar_frame.hide()
        outer.addWidget(self.mic_bar_frame)

        # ── Tabs: Assistant | Sessions & Tasks | Memory | Settings ───────────
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet(
            """
            QTabWidget::pane { border: 1px solid rgba(255,255,255,0.08); border-radius: 10px; background: #0D101B; }
            QTabBar::tab { background: #141826; color: #8D98B8; padding: 6px 14px; border-top-left-radius: 8px; border-top-right-radius: 8px; font-weight: 600; font-size: 12px; }
            QTabBar::tab:selected { background: #1E2438; color: #E8ECF8; }
            """
        )
        self.tabs.addTab(self._build_chat_tab(), "Assistant")
        self.tabs.addTab(self._build_sessions_tab(), "Sessions && Tasks")
        self.tabs.addTab(self._build_memory_tab(), "Memory")
        self.tabs.addTab(self._build_settings_tab(), "Settings")
        outer.addWidget(self.tabs, 1)

        # Footer: Latency breakdown + RAM + AI status
        foot_row = QHBoxLayout()
        self.footer_lbl = QLabel("AI: checking... · STT — · LLM — · TTS —")
        self.footer_lbl.setStyleSheet("font-size: 11px; color: #7C87A6;")
        foot_row.addWidget(self.footer_lbl, 1)
        float_btn = QPushButton("Mini Widget")
        float_btn.setStyleSheet("font-size: 11px; padding: 3px 8px;")
        float_btn.clicked.connect(self.toggle_floating_requested.emit)
        foot_row.addWidget(float_btn)
        outer.addLayout(foot_row)

    def _build_chat_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self.chat_scroll = QScrollArea()
        self.chat_scroll.setWidgetResizable(True)
        self.chat_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chat_scroll.setStyleSheet(
            "QScrollArea { background: #0E111C; border: 1px solid rgba(255,255,255,0.06); border-radius: 10px; }"
        )
        self.chat_container = QWidget()
        self.chat_container.setStyleSheet("background: transparent;")
        self.chat_feed = QVBoxLayout(self.chat_container)
        self.chat_feed.setContentsMargins(10, 10, 10, 10)
        self.chat_feed.setSpacing(8)
        self.chat_feed.addStretch()
        self.chat_scroll.setWidget(self.chat_container)
        layout.addWidget(self.chat_scroll, 1)

        self.thinking_lbl = QLabel("")
        self.thinking_lbl.setStyleSheet("font-size: 11px; color: #8FA8E8; font-weight: 700;")
        layout.addWidget(self.thinking_lbl)

        mrow = QHBoxLayout()
        mrow.setSpacing(5)
        ptt_btn = QPushButton("Listen")
        ptt_btn.setToolTip("Listen for one voice command right now")
        ptt_btn.clicked.connect(self._on_listen_now)
        mrow.addWidget(ptt_btn)

        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setObjectName("dangerBtn")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self.ctrl.stop_speaking)
        mrow.addWidget(self.stop_btn)

        self.chat_input = QLineEdit()
        self.chat_input.setPlaceholderText("Ask or command: 'start my focus session', 'open vs code', 'what is on my screen'...")
        self.chat_input.returnPressed.connect(self._on_send)
        mrow.addWidget(self.chat_input, 1)

        self.send_btn = QPushButton("Send")
        self.send_btn.setObjectName("primaryBtn")
        self.send_btn.clicked.connect(self._on_send)
        mrow.addWidget(self.send_btn)
        layout.addLayout(mrow)
        return tab

    def _build_sessions_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        layout.addWidget(QLabel("Completed & Recent Focus Sessions"))
        self.sessions_table = QTableWidget(0, 5)
        self.sessions_table.setHorizontalHeaderLabels(["Goal", "Elapsed", "Break/Away", "Unobs", "Status"])
        self.sessions_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.sessions_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.sessions_table.setFixedHeight(150)
        layout.addWidget(self.sessions_table)

        layout.addWidget(QLabel("Tasks"))
        ar = QHBoxLayout()
        self.task_input = QLineEdit()
        self.task_input.setPlaceholderText("New task...")
        self.task_input.returnPressed.connect(self._on_add_task)
        ar.addWidget(self.task_input, 1)
        ab = QPushButton("Add")
        ab.setObjectName("primaryBtn")
        ab.clicked.connect(self._on_add_task)
        ar.addWidget(ab)
        layout.addLayout(ar)

        self.tasks_table = QTableWidget(0, 3)
        self.tasks_table.setHorizontalHeaderLabels(["ID", "Task", "Status"])
        self.tasks_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tasks_table.setColumnWidth(0, 40)
        self.tasks_table.setColumnWidth(2, 74)
        self.tasks_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tasks_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.tasks_table, 1)

        tr = QHBoxLayout()
        done_btn = QPushButton("Mark Done")
        done_btn.clicked.connect(self._on_done_task)
        tr.addWidget(done_btn)
        del_btn = QPushButton("Delete")
        del_btn.setObjectName("dangerBtn")
        del_btn.clicked.connect(self._on_del_task)
        tr.addWidget(del_btn)
        tr.addStretch()
        layout.addLayout(tr)
        return tab

    def _build_memory_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        top = QHBoxLayout()
        self.mem_search = QLineEdit()
        self.mem_search.setPlaceholderText("Search memories...")
        self.mem_search.textChanged.connect(self._refresh_memories)
        top.addWidget(self.mem_search, 1)
        add_btn = QPushButton("+ Add")
        add_btn.setObjectName("primaryBtn")
        add_btn.clicked.connect(self._on_add_memory)
        top.addWidget(add_btn)
        layout.addLayout(top)

        self.mem_table = QTableWidget(0, 3)
        self.mem_table.setHorizontalHeaderLabels(["ID", "Type", "Memory"])
        self.mem_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.mem_table.setColumnWidth(0, 40)
        self.mem_table.setColumnWidth(1, 80)
        self.mem_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.mem_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.mem_table, 1)

        btns = QHBoxLayout()
        edit_btn = QPushButton("Edit")
        edit_btn.clicked.connect(self._on_edit_memory)
        btns.addWidget(edit_btn)
        del_btn = QPushButton("Delete")
        del_btn.setObjectName("dangerBtn")
        del_btn.clicked.connect(self._on_delete_memory)
        btns.addWidget(del_btn)
        btns.addStretch()
        clr_btn = QPushButton("Clear Chat")
        clr_btn.clicked.connect(self._on_clear_chat)
        btns.addWidget(clr_btn)
        layout.addLayout(btns)
        return tab

    def _build_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)
        self.user_name_edit = QLineEdit()
        form.addRow("Your Name", self.user_name_edit)

        self.ollama_url_edit = QLineEdit()
        form.addRow("Ollama URL", self.ollama_url_edit)

        mr = QHBoxLayout()
        self.ollama_model_combo = QComboBox()
        self.ollama_model_combo.setEditable(True)
        mr.addWidget(self.ollama_model_combo, 1)
        det = QPushButton("Detect")
        det.clicked.connect(self.ctrl.refresh_ai_status)
        mr.addWidget(det)
        form.addRow("Chat Model", mr)

        self.vision_model_edit = QLineEdit()
        self.vision_model_edit.setPlaceholderText("Optional e.g. moondream (for camera/screen pixels)")
        form.addRow("Vision Model", self.vision_model_edit)

        self.ai_temp_spin = QDoubleSpinBox()
        self.ai_temp_spin.setRange(0.0, 1.4)
        self.ai_temp_spin.setSingleStep(0.05)
        form.addRow("Temperature", self.ai_temp_spin)

        self.voice_combo = QComboBox()
        self.voice_combo.addItem("Auto", "")
        for v in self.ctrl.voice.get_voices():
            self.voice_combo.addItem(v.name, v.name)
        form.addRow("TTS Voice", self.voice_combo)

        self.rate_slider = QSlider(Qt.Orientation.Horizontal)
        self.rate_slider.setRange(120, 240)
        form.addRow("Speech Rate", self.rate_slider)

        self.vol_slider = QSlider(Qt.Orientation.Horizontal)
        self.vol_slider.setRange(0, 100)
        form.addRow("Volume", self.vol_slider)

        self.auto_speak_chk = QCheckBox("Speak replies aloud")
        form.addRow("", self.auto_speak_chk)

        self.stt_combo = QComboBox()
        self.stt_combo.addItem("Faster-Whisper tiny.en (accurate)", "faster_whisper")
        self.stt_combo.addItem("Vosk small (lightest)", "vosk")
        form.addRow("Command STT", self.stt_combo)

        self.wake_chk = QCheckBox('Enable "Hey Aries" wake word')
        form.addRow("", self.wake_chk)

        self.mic_device_combo = QComboBox()
        self.mic_device_combo.addItem("System Default", -1)
        for dev in list_input_devices():
            self.mic_device_combo.addItem(dev.name[:36], dev.index)
        form.addRow("Microphone", self.mic_device_combo)
        layout.addLayout(form)

        info = QLabel(
            f"Vosk wake: {'ready' if vosk_available() else 'missing'} · "
            f"Faster-Whisper: {'ready' if faster_whisper_available() else 'missing'}\n"
            "Chat models: " + ", ".join(m["name"] for m in RECOMMENDED_OLLAMA_MODELS)
        )
        info.setWordWrap(True)
        info.setObjectName("muted")
        layout.addWidget(info)

        br = QHBoxLayout()
        tv = QPushButton("Test Voice")
        tv.clicked.connect(
            lambda: self.ctrl.voice.speak("What's up? What's your goal today?", mood=Mood.LISTENING, force=True)
        )
        br.addWidget(tv)
        rm = QPushButton("Revoke Mic")
        rm.setObjectName("dangerBtn")
        rm.clicked.connect(self.ctrl.revoke_mic_permission)
        br.addWidget(rm)
        rc = QPushButton("Revoke Cam")
        rc.setObjectName("dangerBtn")
        rc.clicked.connect(self.ctrl.revoke_camera_permission)
        br.addWidget(rc)
        br.addStretch()
        sv = QPushButton("Save")
        sv.setObjectName("primaryBtn")
        sv.clicked.connect(self._save_settings)
        br.addWidget(sv)
        layout.addLayout(br)
        layout.addStretch()
        scroll.setWidget(inner)
        return scroll

    # ── Chat Bubbles ─────────────────────────────────────────────────────────

    def _append_bubble(self, role: str, text: str, mood: str = Mood.HAPPY, source: str = "chat") -> None:
        row = QHBoxLayout()
        bubble = QFrame()
        bubble.setMaximumWidth(400)
        bl = QVBoxLayout(bubble)
        bl.setContentsMargins(9, 6, 9, 6)
        bl.setSpacing(2)

        if role == "user":
            meta_txt, color = f"You ({source})", "#7D9ED9"
            bubble.setStyleSheet("QFrame { background: #1A233A; border: 1px solid rgba(125,158,217,0.4); border-radius: 10px; }")
            row.addStretch()
            row.addWidget(bubble)
        elif role == "assistant":
            color = MOOD_COLORS.get(mood, "#8FA8E8")
            meta_txt = f"Aries · {MOOD_LABELS.get(mood, mood)}"
            bubble.setStyleSheet(f"QFrame {{ background: #151927; border: 1px solid {color}; border-radius: 10px; }}")
            row.addWidget(bubble)
            row.addStretch()
        else:
            color = "#E8A25B" if source in ("warn", "event") else ("#E8606E" if source == "error" else "#7E89A8")
            meta_txt = source.upper()
            bubble.setStyleSheet(f"QFrame {{ background: rgba(255,255,255,0.04); border: 1px dashed {color}; border-radius: 8px; }}")
            row.addWidget(bubble)
            row.addStretch()

        m = QLabel(meta_txt)
        m.setStyleSheet(f"color: {color}; font-size: 10px; font-weight: 700; border: none; background: transparent;")
        bl.addWidget(m)
        b = QLabel(text)
        b.setWordWrap(True)
        b.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        b.setStyleSheet("color: #EEF1F8; font-size: 12px; border: none; background: transparent;")
        bl.addWidget(b)

        self.chat_feed.insertLayout(max(0, self.chat_feed.count() - 1), row)
        QTimer.singleShot(25, lambda: self.chat_scroll.verticalScrollBar().setValue(self.chat_scroll.verticalScrollBar().maximum()))

    # ── Signals & Data ───────────────────────────────────────────────────────

    def _connect_signals(self) -> None:
        c = self.ctrl
        c.mood_changed.connect(self._on_mood)
        c.user_message_added.connect(lambda t, m, s: self._append_bubble("user", t, m, s))
        c.reply_ready.connect(lambda t, m, s: self._append_bubble("assistant", t, m, s))
        c.system_notice.connect(lambda t, l: self._append_bubble("system", t, Mood.SLEEPING, l))
        c.thinking_changed.connect(self._on_thinking)
        c.speaking_changed.connect(self._on_speaking)
        c.mic_state_changed.connect(self._on_mic_state)
        c.mic_level_changed.connect(self.mic_level_bar.setValue)
        c.permissions_changed.connect(lambda _p: self._refresh_permission_ui())
        c.focus_state_changed.connect(lambda _d: self._refresh_focus_ui())
        c.timings_changed.connect(lambda _t: self._update_metrics())
        c.ai_status_changed.connect(self._on_ai_status)
        c.memories_changed.connect(self._refresh_memories)
        c.productivity_changed.connect(self._refresh_tasks_and_sessions)

    def _load_data(self) -> None:
        for msg in self.ctrl.memory.get_recent_messages(limit=24):
            self._append_bubble(msg["role"], msg["content"], msg.get("mood") or Mood.HAPPY, msg.get("source") or "chat")

        self.user_name_edit.setText(self.ctrl.get_user_name())
        ai = self.ctrl.ai_cfg
        self.ollama_url_edit.setText(ai.ollama_url)
        self.ollama_model_combo.clear()
        self.ollama_model_combo.addItem(ai.ollama_model)
        self.ollama_model_combo.setCurrentText(ai.ollama_model)
        self.vision_model_edit.setText(ai.vision_model)
        self.ai_temp_spin.setValue(ai.temperature)

        v = self.ctrl.voice_cfg
        self.voice_combo.setCurrentIndex(max(0, self.voice_combo.findData(v.voice_name)))
        self.rate_slider.setValue(v.rate)
        self.vol_slider.setValue(int(v.volume * 100))
        self.auto_speak_chk.setChecked(v.auto_speak_replies)
        self.stt_combo.setCurrentIndex(max(0, self.stt_combo.findData(v.stt_engine)))
        self.wake_chk.setChecked(v.wake_word_enabled)
        self.mic_device_combo.setCurrentIndex(max(0, self.mic_device_combo.findData(v.mic_device_index)))

        self._refresh_memories()
        self._refresh_tasks_and_sessions()

    # ── Handlers ─────────────────────────────────────────────────────────────

    def _on_focus_start_or_pause(self) -> None:
        sess = self.ctrl.productivity.get_active_focus_session()
        if not sess:
            goal = self.goal_edit.text().strip()
            if not goal:
                QMessageBox.information(self, "Focus Goal", "Enter a goal first (e.g., 'Study OS Chapter 4').")
                return
            self.ctrl.start_focus_session(
                goal=goal,
                target_minutes=self.focus_mins_spin.value(),
                strictness=self.strict_combo.currentData() or "balanced",
            )
            return
        self.ctrl.pause_or_resume_focus()

    def _refresh_focus_ui(self) -> None:
        sess = self.ctrl.productivity.get_active_focus_session()
        if not sess:
            self.focus_timer_lbl.setText(f"00:00 / {self.focus_mins_spin.value():02d}:00")
            self.focus_progress.setValue(0)
            self.focus_start_btn.setText("Start Focus")
            self.focus_stop_btn.setEnabled(False)
            self.focus_note_lbl.setText(self.ctrl.watchdog_status_note)
            return

        elapsed = int(sess["elapsed_seconds"])
        target = int(sess["target_minutes"]) * 60
        em, es = divmod(elapsed, 60)
        tm = int(sess["target_minutes"])
        self.focus_timer_lbl.setText(f"{em:02d}:{es:02d} / {tm:02d}:00")
        self.focus_progress.setValue(min(100, int((elapsed / max(1, target)) * 100)))
        self.goal_edit.setText(sess["goal"])
        self.focus_start_btn.setText("Pause" if sess["status"] == "active" else "Resume")
        self.focus_stop_btn.setEnabled(True)
        self.focus_note_lbl.setText(self.ctrl.watchdog_status_note)

    def _on_send(self) -> None:
        text = self.chat_input.text().strip()
        if not text:
            return
        self.chat_input.clear()
        self.ctrl.send_user_message(text, source="chat")

    def _on_mic_toggle(self) -> None:
        if self.ctrl.perms.mic_enabled:
            self.ctrl.set_mic_enabled(False)
            return
        granted = bool(self.ctrl.db.get_setting("mic_permission_granted", False))
        if not granted:
            if not confirm_permission("microphone", self):
                self._refresh_permission_ui()
                return
            self.ctrl.set_mic_enabled(True, permission_granted_now=True, wake_word_mode=self.wake_chk.isChecked())
        else:
            self.ctrl.set_mic_enabled(True, wake_word_mode=self.wake_chk.isChecked())

    def _on_listen_now(self) -> None:
        granted = bool(self.ctrl.db.get_setting("mic_permission_granted", False))
        if not granted:
            if not confirm_permission("microphone", self):
                return
            self.ctrl.listen_command_now(permission_granted_now=True)
        else:
            self.ctrl.listen_command_now()

    def _on_mood(self, mood: str) -> None:
        color = MOOD_COLORS.get(mood, "#8FA8E8")
        self.mood_badge.setText(MOOD_LABELS.get(mood, mood.title()))
        self.mood_badge.setStyleSheet(
            f"background: rgba(255,255,255,0.06); border: 1px solid {color}; color: {color}; "
            "border-radius: 9px; padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        self.mini_avatar.set_mood(mood)

    def _on_thinking(self, busy: bool) -> None:
        self.send_btn.setEnabled(not busy)
        self.thinking_lbl.setText("● Thinking..." if busy else "")
        self.mini_avatar.set_thinking(busy)

    def _on_speaking(self, speaking: bool) -> None:
        self.stop_btn.setEnabled(speaking)
        self.mini_avatar.set_speaking(speaking)

    def _on_mic_state(self, active: bool, msg: str) -> None:
        self.mic_bar_frame.setVisible(active)
        self.mic_status_lbl.setText(msg)
        self._refresh_permission_ui()

    def _refresh_permission_ui(self) -> None:
        p = self.ctrl.perms
        self.cam_btn.setChecked(p.camera_enabled)
        self.cam_btn.setText("Cam: ON" if p.camera_enabled else "Cam: OFF")
        self.screen_btn.setChecked(p.screen_capture_allowed)
        self.screen_btn.setText("Screen: ON" if p.screen_capture_allowed else "Screen: OFF")
        self.voice_btn.setChecked(p.voice_enabled)
        self.voice_btn.setText("Voice: ON" if p.voice_enabled else "Voice: OFF")
        self.mic_btn.setChecked(p.mic_enabled)
        self.mic_btn.setText("Wake: ON" if p.wake_word_active else ("Mic: ON" if p.mic_enabled else "Mic: OFF"))
        self.mic_bar_frame.setVisible(p.mic_enabled)

    def _on_ai_status(self, status) -> None:
        if status.connected and status.available_models:
            cur = self.ollama_model_combo.currentText()
            self.ollama_model_combo.clear()
            for m in status.available_models:
                self.ollama_model_combo.addItem(m)
            want = self.ctrl.ai_cfg.ollama_model
            self.ollama_model_combo.setCurrentText(want if want in status.available_models else (cur if cur in status.available_models else status.active_model))
            if self.ctrl.ai_cfg.vision_model:
                self.vision_model_edit.setText(self.ctrl.ai_cfg.vision_model)
        self._update_metrics()

    def _update_metrics(self) -> None:
        rss_mb = psutil.Process().memory_info().rss / (1024 * 1024)
        ai_txt = (
            self.ctrl.last_ai_status.active_model
            if (self.ctrl.last_ai_status and self.ctrl.last_ai_status.connected)
            else "offline"
        )
        t = self.ctrl.last_timings
        self.footer_lbl.setText(
            f"{ai_txt} · RAM {rss_mb:.0f}MB · STT {t['stt']:.1f}s · LLM {t['llm']:.1f}s · TTS {t['tts']:.1f}s · Ctrl+Alt+Q stop"
        )

    def _refresh_tasks_and_sessions(self) -> None:
        sessions = self.ctrl.productivity.list_focus_sessions(limit=20)
        self.sessions_table.setRowCount(len(sessions))
        for r, s in enumerate(sessions):
            mins = int(s["elapsed_seconds"] // 60)
            brk = int(s.get("break_seconds", 0) // 60)
            away = int(s.get("away_seconds", 0) // 60)
            unobs = int(s.get("unobserved_seconds", 0) // 60)
            self.sessions_table.setItem(r, 0, QTableWidgetItem(s["goal"]))
            self.sessions_table.setItem(r, 1, QTableWidgetItem(f"{mins}/{s['target_minutes']}m"))
            self.sessions_table.setItem(r, 2, QTableWidgetItem(f"{brk}m / {away}m"))
            self.sessions_table.setItem(r, 3, QTableWidgetItem(f"{unobs}m"))
            self.sessions_table.setItem(r, 4, QTableWidgetItem(s["status"]))

        tasks = self.ctrl.productivity.list_tasks("all")
        self.tasks_table.setRowCount(len(tasks))
        for r, t in enumerate(tasks):
            self.tasks_table.setItem(r, 0, QTableWidgetItem(str(t["id"])))
            self.tasks_table.setItem(r, 1, QTableWidgetItem(t["title"]))
            self.tasks_table.setItem(r, 2, QTableWidgetItem(t["status"].title()))

    def _on_add_task(self) -> None:
        t = self.task_input.text().strip()
        if not t:
            return
        self.ctrl.productivity.add_task(t, category=ActivityCategory.STUDYING)
        self.task_input.clear()
        self._refresh_tasks_and_sessions()

    def _on_done_task(self) -> None:
        row = self.tasks_table.currentRow()
        if row < 0:
            return
        self.ctrl.productivity.set_task_status(int(self.tasks_table.item(row, 0).text()), "done")
        self._refresh_tasks_and_sessions()

    def _on_del_task(self) -> None:
        row = self.tasks_table.currentRow()
        if row < 0:
            return
        self.ctrl.productivity.delete_task(int(self.tasks_table.item(row, 0).text()))
        self._refresh_tasks_and_sessions()

    def _refresh_memories(self) -> None:
        rows = self.ctrl.memory.list_memories(search=self.mem_search.text())
        self.mem_table.setRowCount(len(rows))
        for r, m in enumerate(rows):
            self.mem_table.setItem(r, 0, QTableWidgetItem(str(m["id"])))
            self.mem_table.setItem(r, 1, QTableWidgetItem(m["category"]))
            self.mem_table.setItem(r, 2, QTableWidgetItem(m["content"]))

    def _on_add_memory(self) -> None:
        text, ok = QInputDialog.getText(self, "Add Memory", "Remember:")
        if not ok or not text.strip():
            return
        cat, _ = QInputDialog.getItem(self, "Category", "Type:", MEMORY_CATEGORIES, 0, False)
        self.ctrl.memory.add_memory(text.strip(), category=cat or "fact", importance=4)
        self._refresh_memories()

    def _on_edit_memory(self) -> None:
        row = self.mem_table.currentRow()
        if row < 0:
            return
        mid = int(self.mem_table.item(row, 0).text())
        new, ok = QInputDialog.getText(self, "Edit Memory", "Update:", text=self.mem_table.item(row, 2).text())
        if ok and new.strip():
            self.ctrl.memory.update_memory(mid, content=new.strip())
            self._refresh_memories()

    def _on_delete_memory(self) -> None:
        row = self.mem_table.currentRow()
        if row < 0:
            return
        self.ctrl.memory.delete_memory(int(self.mem_table.item(row, 0).text()))
        self._refresh_memories()

    def _on_clear_chat(self) -> None:
        if QMessageBox.question(self, "Clear Chat", "Clear conversation history?") != QMessageBox.StandardButton.Yes:
            return
        self.ctrl.memory.clear_messages()
        while self.chat_feed.count() > 1:
            item = self.chat_feed.takeAt(0)
            if item.layout():
                while item.layout().count():
                    sub = item.layout().takeAt(0)
                    if sub.widget():
                        sub.widget().deleteLater()

    def _save_settings(self) -> None:
        self.ctrl.set_user_name(self.user_name_edit.text())
        self.ctrl.update_voice_config(
            VoiceConfig(
                voice_name=self.voice_combo.currentData() or "",
                rate=self.rate_slider.value(),
                volume=round(self.vol_slider.value() / 100.0, 2),
                stt_engine=self.stt_combo.currentData() or "faster_whisper",
                wake_word_enabled=self.wake_chk.isChecked(),
                listen_continuous=not self.wake_chk.isChecked(),
                auto_speak_replies=self.auto_speak_chk.isChecked(),
                mic_device_index=int(self.mic_device_combo.currentData() if self.mic_device_combo.currentData() is not None else -1),
            )
        )
        self.ctrl.update_ai_config(
            AIConfig(
                provider="ollama",
                ollama_url=self.ollama_url_edit.text().strip() or "http://localhost:11434",
                ollama_model=self.ollama_model_combo.currentText().strip() or "llama3.2:3b",
                vision_model=self.vision_model_edit.text().strip(),
                temperature=float(self.ai_temp_spin.value()),
                max_tokens=260,
            )
        )
        QMessageBox.information(self, "Saved", "Settings saved.")
