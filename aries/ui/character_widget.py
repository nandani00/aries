"""Lightweight sprite-based character widget for ARIES (9 expressions, ~0% idle CPU)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from aries.config import CharacterConfig, MOOD_COLORS, Mood, SPRITES_DIR


class AriesCharacterWidget(QWidget):
    """Displays pre-rendered PNG expression sprites with minimal CPU/RAM overhead."""

    poked = Signal()

    def __init__(
        self,
        config: Optional[CharacterConfig] = None,
        parent: Optional[QWidget] = None,
        interactive: bool = True,
        sprites_dir: Optional[Path] = None,
    ) -> None:
        super().__init__(parent)
        self.config = config or CharacterConfig()
        self.sprites_dir = Path(sprites_dir) if sprites_dir else SPRITES_DIR
        self.mood = Mood.SLEEPING
        self.is_speaking = False
        self.is_thinking = False
        self.mic_active = False
        self.wake_active = False
        self.mic_level = 0
        self.is_offline = False
        self.interactive = interactive

        self._sprites: Dict[str, QPixmap] = {}
        self._mouth_open = False
        self._poke_offset = 0

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(140, 140)
        if interactive:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

        self.reload_sprites()

        # Mouth toggle timer runs ONLY while speaking (0 FPS at idle!)
        self._speak_timer = QTimer(self)
        self._speak_timer.setInterval(190)
        self._speak_timer.timeout.connect(self._toggle_mouth)

        # Short one-shot bounce when poked
        self._poke_timer = QTimer(self)
        self._poke_timer.setSingleShot(True)
        self._poke_timer.setInterval(140)
        self._poke_timer.timeout.connect(self._reset_poke)

    # ── Sprite Loading ───────────────────────────────────────────────────────

    def reload_sprites(self) -> None:
        """Load each mood sprite PNG once into memory."""
        self._sprites.clear()
        for mood in Mood.ALL:
            path = self.sprites_dir / f"{mood}.png"
            if path.exists():
                pix = QPixmap(str(path))
                if not pix.isNull():
                    self._sprites[mood] = pix
        self.update()

    # ── Public State API ─────────────────────────────────────────────────────

    def set_config(self, config: CharacterConfig) -> None:
        self.config = config
        self.update()

    def set_mood(self, mood: str) -> None:
        if mood in Mood.ALL and mood != self.mood:
            self.mood = mood
            self.update()

    def set_speaking(self, speaking: bool) -> None:
        speaking = bool(speaking)
        if self.is_speaking == speaking:
            return
        self.is_speaking = speaking
        if speaking and not self.is_offline:
            self._mouth_open = True
            self._speak_timer.start()
        else:
            self._speak_timer.stop()
            self._mouth_open = False
        self.update()

    def set_thinking(self, thinking: bool) -> None:
        self.is_thinking = bool(thinking)
        self.update()

    def set_mic_state(self, active: bool, level: int = 0, wake_active: bool = False) -> None:
        self.mic_active = bool(active)
        self.wake_active = bool(wake_active)
        self.mic_level = max(0, min(100, int(level)))
        self.update()

    def set_offline(self, offline: bool) -> None:
        self.is_offline = bool(offline)
        if offline:
            self._speak_timer.stop()
            self._mouth_open = False
        self.update()

    def _toggle_mouth(self) -> None:
        self._mouth_open = not self._mouth_open
        self.update()

    def _reset_poke(self) -> None:
        self._poke_offset = 0
        self.update()

    def trigger_poke(self) -> None:
        self._poke_offset = -8
        self._poke_timer.start()
        self.poked.emit()
        self.update()

    def mousePressEvent(self, event) -> None:
        if self.interactive and event.button() == Qt.MouseButton.LeftButton:
            self._poke_offset = -7
            self._poke_timer.start()
            self.poked.emit()
            self.update()
        super().mousePressEvent(event)

    # ── Lightweight Painting ─────────────────────────────────────────────────

    def _active_sprite_key(self) -> str:
        if self.is_offline:
            return Mood.SLEEPING
        if self.is_speaking:
            return Mood.SPEAKING if self._mouth_open else (
                self.mood if self.mood != Mood.SPEAKING else Mood.HAPPY
            )
        if self.is_thinking:
            return Mood.THINKING
        return self.mood

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w, h = self.width(), self.height()
        key = self._active_sprite_key()
        pix = self._sprites.get(key) or self._sprites.get(Mood.SLEEPING) or next(
            iter(self._sprites.values()), None
        )

        # Subtle status ring when actively listening for a command or speaking
        if (self.mic_active or self.is_speaking) and not self.is_offline:
            ring_color = QColor("#FF6B78" if self.mic_active else MOOD_COLORS.get(key, "#82DFD0"))
            ring_color.setAlpha(140 if self.mic_active else 90)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(ring_color)
            pad = 6
            p.drawEllipse(pad, pad, w - pad * 2, h - pad * 2)

        if pix is not None:
            margin = 8
            scaled = pix.scaled(
                max(1, w - margin * 2),
                max(1, h - margin * 2),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (w - scaled.width()) // 2
            y = (h - scaled.height()) // 2 + self._poke_offset
            if self.is_offline:
                p.setOpacity(0.58)
            p.drawPixmap(x, y, scaled)
            p.setOpacity(1.0)
        else:
            # Minimal fallback badge if sprites folder is empty
            p.setPen(QColor("#8FA8E8"))
            p.setBrush(QColor("#1A1F30"))
            p.drawRoundedRect(12, 12, w - 24, h - 24, 18, 18)
            p.setPen(QColor("#E8ECF8"))
            p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, f"ARIES\n[{key}]")

        # Small corner status dot (red = actively capturing command, blue = wake standby)
        if not self.is_offline and (self.mic_active or self.wake_active):
            dot_color = QColor("#FF5C6C") if self.mic_active else QColor("#67C8F0")
            p.setPen(QColor("#111420"))
            p.setBrush(dot_color)
            p.drawEllipse(w - 22, 14, 12, 12)
