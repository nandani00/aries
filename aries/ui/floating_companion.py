"""Compact floating ARIES companion with three retro icons: Camera, Microphone, Screen."""

from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from aries.config import CharacterConfig, MOOD_COLORS, MOOD_LABELS, Mood
from aries.ui.character_widget import AriesCharacterWidget


def _draw_retro_icon(kind: str, color: str) -> QIcon:
    """Draw a crisp 24x24 retro pixel-style icon (no external image bloat)."""
    pix = QPixmap(24, 24)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    c = QColor(color)
    pen = QPen(c, 2)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)

    if kind == "camera":
        # Retro boxy camera body + top bump + lens square
        p.drawRect(3, 7, 18, 12)
        p.drawLine(8, 7, 9, 4)
        p.drawLine(9, 4, 15, 4)
        p.drawLine(15, 4, 16, 7)
        p.setBrush(c)
        p.drawRect(9, 10, 6, 6)
        p.setBrush(QColor("#141724"))
        p.drawRect(11, 12, 2, 2)
    elif kind == "mic":
        # Retro microphone capsule + cradle + stand
        p.setBrush(c)
        p.drawRect(9, 4, 6, 9)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(6, 10, 6, 14)
        p.drawLine(18, 10, 18, 14)
        p.drawLine(6, 14, 18, 14)
        p.drawLine(12, 14, 12, 19)
        p.drawLine(8, 19, 16, 19)
    elif kind == "screen":
        # Retro CRT/monitor screen + stand
        p.drawRect(3, 5, 18, 12)
        p.drawLine(12, 17, 12, 20)
        p.drawLine(8, 20, 16, 20)
        p.setBrush(c)
        p.drawRect(6, 8, 12, 6)

    p.end()
    return QIcon(pix)


class CameraPreviewPopup(QWidget):
    """Compact live webcam preview window (only shown while Camera is ON)."""

    close_camera_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ARIES Camera Preview")
        self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        self.setStyleSheet("background-color: #121521; color: #E8ECF8;")
        self.setFixedSize(288, 246)

        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        v.setSpacing(6)

        self.video_lbl = QLabel("Starting webcam...")
        self.video_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.video_lbl.setFixedSize(272, 196)
        self.video_lbl.setStyleSheet("background: #0A0C14; border: 1px solid #303952; border-radius: 6px; color: #8A94AE;")
        v.addWidget(self.video_lbl)

        row = QHBoxLayout()
        self.status_lbl = QLabel("● LIVE (local)")
        self.status_lbl.setStyleSheet("color: #6ED9A0; font-size: 11px; font-weight: 700;")
        row.addWidget(self.status_lbl)
        row.addStretch()
        off_btn = QPushButton("Turn OFF")
        off_btn.setStyleSheet(
            "QPushButton { background: rgba(232,96,110,0.18); border: 1px solid #E8606E; "
            "color: #FF9BA4; border-radius: 6px; padding: 3px 10px; font-size: 11px; font-weight: 700; }"
        )
        off_btn.clicked.connect(self.close_camera_requested.emit)
        row.addWidget(off_btn)
        v.addLayout(row)

    def update_frame(self, rgb: np.ndarray, face_detected: bool) -> None:
        h, w, ch = rgb.shape
        qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg).scaled(
            self.video_lbl.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.FastTransformation,
        )
        self.video_lbl.setPixmap(pix)
        if not getattr(self, "_scene_note", ""):
            self.status_lbl.setText("● Face detected" if face_detected else "● LIVE (no face)")

    def set_scene_note(self, note: str) -> None:
        clean = " ".join((note or "").strip().split())
        self._scene_note = clean
        if clean:
            short = clean if len(clean) <= 34 else clean[:31] + "..."
            self.status_lbl.setText(f"● {short}")
            self.status_lbl.setToolTip(clean)

    def clear_preview(self) -> None:
        self._scene_note = ""
        self.video_lbl.setPixmap(QPixmap())
        self.video_lbl.setText("Camera OFF")
        self.status_lbl.setText("● Camera OFF")
        self.status_lbl.setToolTip("")

    def closeEvent(self, event) -> None:
        # Closing the preview window releases the camera hardware immediately
        self.close_camera_requested.emit()
        event.accept()


class FloatingCompanionWindow(QWidget):
    """Draggable, translucent, always-on-top Aries sprite with Camera, Mic, Screen icons."""

    toggle_panel_requested = Signal()
    toggle_camera_requested = Signal()
    toggle_mic_requested = Signal()
    toggle_screen_requested = Signal()
    listen_now_requested = Signal()
    toggle_voice_requested = Signal()
    stop_speech_requested = Signal()
    toggle_master_requested = Signal()
    open_settings_requested = Signal()
    poked_for_reaction = Signal()
    position_changed = Signal(int, int)
    quit_requested = Signal()

    def __init__(self, config: CharacterConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("ARIES")
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

        self._drag_offset: Optional[QPoint] = None
        self._dragging = False
        self._mood = Mood.SLEEPING

        outer = QVBoxLayout(self)
        outer.setContentsMargins(6, 6, 6, 6)
        outer.setSpacing(4)

        # Compact speech bubble
        self.bubble = QFrame()
        self.bubble.setStyleSheet(
            """
            QFrame {
                background-color: rgba(20, 22, 32, 240);
                border: 1px solid rgba(155, 126, 184, 0.55);
                border-radius: 12px;
            }
            """
        )
        b_layout = QVBoxLayout(self.bubble)
        b_layout.setContentsMargins(10, 6, 10, 6)
        self.bubble_label = QLabel("")
        self.bubble_label.setWordWrap(True)
        self.bubble_label.setMaximumWidth(220)
        self.bubble_label.setMinimumWidth(64)
        self.bubble_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.bubble_label.setStyleSheet(
            "color: #EEF1F8; font-size: 12px; background: transparent; border: none;"
        )
        b_layout.addWidget(self.bubble_label)
        self.bubble.hide()
        outer.addWidget(self.bubble, 0, Qt.AlignmentFlag.AlignCenter)

        # Status badge (visible indicator for mood + active sensors: CAM / MIC / WAKE / SCREEN)
        self.status_pill = QLabel("● Sleeping")
        self.status_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._style_status_pill(Mood.SLEEPING, cam=False, mic=False, wake=False, screen=False, offline=False)
        outer.addWidget(self.status_pill, 0, Qt.AlignmentFlag.AlignCenter)

        # Main half-body cartoon girl sprite
        self.character = AriesCharacterWidget(config, interactive=True)
        self.character.setFixedSize(210, 210)
        self.character.poked.connect(self._on_poked)
        outer.addWidget(self.character, 0, Qt.AlignmentFlag.AlignCenter)

        # Three small retro icons directly below her in EXACT ORDER:
        # Camera, Microphone, Screen
        self.icon_bar = QFrame()
        self.icon_bar.setStyleSheet(
            "QFrame { background-color: rgba(20, 22, 32, 232); "
            "border: 2px solid #1C1A22; border-radius: 10px; }"
        )
        ib_layout = QHBoxLayout(self.icon_bar)
        ib_layout.setContentsMargins(8, 5, 8, 5)
        ib_layout.setSpacing(8)

        self.cam_btn = self._make_retro_btn("Camera (OFF)")
        self.cam_btn.clicked.connect(self.toggle_camera_requested.emit)
        ib_layout.addWidget(self.cam_btn)

        self.mic_btn = self._make_retro_btn("Microphone (OFF)")
        self.mic_btn.clicked.connect(self.toggle_mic_requested.emit)
        ib_layout.addWidget(self.mic_btn)

        self.screen_btn = self._make_retro_btn("Screen Access (OFF)")
        self.screen_btn.clicked.connect(self.toggle_screen_requested.emit)
        ib_layout.addWidget(self.screen_btn)

        outer.addWidget(self.icon_bar, 0, Qt.AlignmentFlag.AlignCenter)

        # Discreet mini strip for Chat / Settings / Stop
        mini_row = QHBoxLayout()
        mini_row.setSpacing(4)
        mini_row.addStretch()
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setStyleSheet(
            "QPushButton { background: rgba(232,96,110,0.22); border: 1px solid #E8606E; color: #FF9BA4; "
            "border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 700; }"
        )
        self.stop_btn.clicked.connect(self.stop_speech_requested.emit)
        self.stop_btn.hide()
        mini_row.addWidget(self.stop_btn)

        chat_btn = QPushButton("Chat")
        chat_btn.setToolTip("Open compact chat panel (or double-click Aries)")
        chat_btn.setStyleSheet(
            "QPushButton { background: rgba(20,22,32,200); border: 1px solid rgba(255,255,255,0.14); color: #CBD2E6; "
            "border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 700; }"
            "QPushButton:hover { border-color: #9B7EB8; color: #FFFFFF; }"
        )
        chat_btn.clicked.connect(self.toggle_panel_requested.emit)
        mini_row.addWidget(chat_btn)

        quit_btn = QPushButton("Quit")
        quit_btn.setToolTip("Stop Aries completely (releases camera, mic, screen & exits)")
        quit_btn.setStyleSheet(
            "QPushButton { background: rgba(232,96,110,0.22); border: 1px solid #E8606E; color: #FF9BA4; "
            "border-radius: 8px; padding: 2px 8px; font-size: 10px; font-weight: 700; }"
            "QPushButton:hover { background: #E8606E; color: #FFFFFF; }"
        )
        quit_btn.clicked.connect(self.quit_requested.emit)
        mini_row.addWidget(quit_btn)
        mini_row.addStretch()
        outer.addLayout(mini_row)

        self._bubble_timer = QTimer(self)
        self._bubble_timer.setSingleShot(True)
        self._bubble_timer.timeout.connect(self.bubble.hide)

        self._apply_icon_styles(cam=False, mic=False, wake=False, screen=False)
        self.adjustSize()

    def _make_retro_btn(self, tooltip: str) -> QPushButton:
        btn = QPushButton()
        btn.setFixedSize(36, 36)
        btn.setIconSize(QSize(22, 22))
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setToolTip(tooltip)
        return btn

    def _apply_icon_styles(self, cam: bool, mic: bool, wake: bool, screen: bool) -> None:
        cam_c = "#6ED9A0" if cam else "#6B7086"
        mic_c = "#FF6B78" if (mic and not wake) else ("#67C8F0" if wake else "#6B7086")
        scr_c = "#C895E8" if screen else "#6B7086"

        self.cam_btn.setIcon(_draw_retro_icon("camera", cam_c))
        self.mic_btn.setIcon(_draw_retro_icon("mic", mic_c))
        self.screen_btn.setIcon(_draw_retro_icon("screen", scr_c))

        for btn, active, col, tip in (
            (self.cam_btn, cam, cam_c, "Camera: ON (click to release)" if cam else "Camera: OFF (click to enable)"),
            (
                self.mic_btn,
                mic or wake,
                mic_c,
                "Microphone: WAKE ON" if wake else ("Microphone: LIVE" if mic else "Microphone: OFF (click to enable)"),
            ),
            (
                self.screen_btn,
                screen,
                scr_c,
                "Screen Access: ON (click to stop)" if screen else "Screen Access: OFF (click to enable)",
            ),
        ):
            bg = "rgba(255,255,255,0.09)" if active else "rgba(255,255,255,0.02)"
            btn.setStyleSheet(
                f"QPushButton {{ background: {bg}; border: 2px solid {col}; border-radius: 7px; }}"
                f"QPushButton:hover {{ background: rgba(255,255,255,0.14); }}"
            )
            btn.setToolTip(tip)

    def _style_status_pill(
        self, mood: str, cam: bool, mic: bool, wake: bool, screen: bool, offline: bool
    ) -> None:
        if offline:
            text, color = "● Sleeping", "#7B8CA8"
        else:
            tags = [MOOD_LABELS.get(mood, mood.title())]
            if cam:
                tags.append("CAM")
            if wake:
                tags.append("WAKE")
            elif mic:
                tags.append("MIC")
            if screen:
                tags.append("SCREEN")
            color = (
                "#FF6B78" if (mic and not wake)
                else ("#C895E8" if screen else MOOD_COLORS.get(mood, "#9B7EB8"))
            )
            text = "● " + " · ".join(tags)
        self.status_pill.setText(text)
        self.status_pill.setStyleSheet(
            f"background: rgba(16,18,28,225); color: {color}; "
            f"border: 1px solid {color}; border-radius: 10px; "
            f"padding: 2px 10px; font-size: 11px; font-weight: 700;"
        )

    def place_default(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if not screen:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        self.move(geo.right() - self.width() - 26, geo.bottom() - self.height() - 26)

    # ── State Updates ────────────────────────────────────────────────────────

    def update_state(
        self, mood: str, cam: bool, mic: bool, wake: bool, screen: bool, offline: bool
    ) -> None:
        self._mood = mood
        self.character.set_mood(mood)
        self.character.set_offline(offline)
        self.character.set_mic_state(mic and not wake, self.character.mic_level, wake_active=wake)
        self._apply_icon_styles(cam=cam, mic=mic, wake=wake, screen=screen)
        self._style_status_pill(mood, cam=cam, mic=mic, wake=wake, screen=screen, offline=offline)

    def set_speaking(self, speaking: bool) -> None:
        self.character.set_speaking(speaking)
        self.stop_btn.setVisible(speaking)
        self.adjustSize()

    def show_bubble(self, text: str, duration_ms: int = 7500) -> None:
        display = text.strip()
        if not display:
            return
        if len(display) > 200:
            display = display[:197] + "..."
        self.bubble_label.setText(display)
        self.bubble_label.setWordWrap(len(display) > 28)
        self.bubble.setMaximumWidth(235)
        self.bubble_label.adjustSize()
        self.bubble.adjustSize()
        self.bubble.show()
        self.adjustSize()
        self._bubble_timer.start(duration_ms)

    def _on_poked(self) -> None:
        if not self._dragging:
            self.poked_for_reaction.emit()

    # ── Dragging & Context Menu ──────────────────────────────────────────────

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            self._dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            new_pos = event.globalPosition().toPoint() - self._drag_offset
            if (new_pos - self.frameGeometry().topLeft()).manhattanLength() > 4:
                self._dragging = True
                self.move(new_pos)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        if self._drag_offset is not None:
            if self._dragging:
                self.position_changed.emit(self.x(), self.y())
            self._drag_offset = None
            QTimer.singleShot(60, lambda: setattr(self, "_dragging", False))
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.toggle_panel_requested.emit()
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #141724; color: #E8ECF8; border: 1px solid #303959; padding: 4px; }"
            "QMenu::item:selected { background: rgba(155,126,184,0.28); }"
        )
        for label, slot in (
            ("Toggle Chat Panel", self.toggle_panel_requested.emit),
            ("Listen Command Now", self.listen_now_requested.emit),
            ("Toggle Camera", self.toggle_camera_requested.emit),
            ("Toggle Microphone", self.toggle_mic_requested.emit),
            ("Toggle Screen Access", self.toggle_screen_requested.emit),
            ("Toggle Voice Output", self.toggle_voice_requested.emit),
            ("Stop Speaking", self.stop_speech_requested.emit),
            ("Settings & Memory", self.open_settings_requested.emit),
        ):
            act = QAction(label, self)
            act.triggered.connect(slot)
            menu.addAction(act)

        menu.addSeparator()
        act_power = QAction("Sleep / Wake Aries", self)
        act_power.triggered.connect(self.toggle_master_requested.emit)
        menu.addAction(act_power)

        act_quit = QAction("Quit Aries (Stops Mic & Cam)", self)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)

        menu.exec(event.globalPos())
