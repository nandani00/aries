"""Explicit permission request dialog for sensitive hardware & screen features."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)


PERMISSION_INFO = {
    "screen_window": {
        "title": "Allow Active Window Awareness?",
        "body": (
            "ARIES is asking for permission to read the title and app name of your currently "
            "active window (for example: 'Code.exe — main.py' or 'Chrome — YouTube').\n\n"
            "• Used only locally to understand your activity and support focus reminders.\n"
            "• Does NOT take screenshots or record keystrokes.\n"
            "• Only active while Monitoring is manually turned ON (or when you click 'Observe Screen').\n"
            "• You can revoke this anytime in Privacy & Devices."
        ),
        "allow": "Allow Window Access",
    },
    "screen_capture": {
        "title": "Allow On-Demand Screen Observation?",
        "body": (
            "ARIES is asking for permission to capture a single in-memory snapshot of your "
            "visible screen ONLY when you explicitly press 'Share Screen' / 'Observe Screen'.\n\n"
            "• NEVER runs automatically in the background.\n"
            "• Sent only to your configured AI backend (local Ollama by default).\n"
            "• Not saved to disk and resets to OFF every time ARIES restarts."
        ),
        "allow": "Enable Screen Capture",
    },
    "camera": {
        "title": "Allow Camera Access?",
        "body": (
            "ARIES is asking for permission to turn on your webcam for local face-presence detection "
            "(for example, noticing when you step away from your desk).\n\n"
            "• Processed 100% locally with OpenCV on your laptop.\n"
            "• No video is recorded, saved, or uploaded anywhere.\n"
            "• A visible green CAM indicator stays active while ON.\n"
            "• Turning Camera OFF immediately releases the webcam."
        ),
        "allow": "Allow & Turn Camera ON",
    },
    "microphone": {
        "title": "Allow Microphone Access?",
        "body": (
            "ARIES is asking for permission to use your microphone locally on your PC.\n\n"
            "• Wake-word listening (\"Hey Aries\") runs offline with lightweight Vosk.\n"
            "• Command transcription runs locally with Faster-Whisper tiny.en (or Vosk fallback).\n"
            "• Zero audio is uploaded anywhere.\n"
            "• Turning the mic OFF or closing ARIES stops listening immediately."
        ),
        "allow": "Allow Microphone",
    },
    "monitoring": {
        "title": "Enable Manual Activity Monitoring?",
        "body": (
            "This enables ARIES to check your active window every 5 seconds and compare it "
            "against your active study/work routines.\n\n"
            "• Strictly local SQLite logging (you can clear logs anytime).\n"
            "• Triggers adaptive distraction nudges only after your grace period.\n"
            "• Turn Monitoring OFF anytime to stop all checks immediately."
        ),
        "allow": "Start Monitoring",
    },
}


class PermissionDialog(QDialog):
    """Modal confirmation gate ensuring zero silent access to mic, camera, or screen."""

    def __init__(self, permission_key: str, parent=None) -> None:
        super().__init__(parent)
        info = PERMISSION_INFO.get(
            permission_key,
            {
                "title": "Permission Request",
                "body": f"Allow ARIES to enable '{permission_key}'?",
                "allow": "Allow",
            },
        )
        self.setWindowTitle(f"ARIES — {info['title']}")
        self.setMinimumWidth(460)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(14)

        badge = QLabel("PERMISSION REQUIRED")
        badge.setObjectName("badgeWarn")
        badge.setFixedWidth(160)
        layout.addWidget(badge)

        title = QLabel(info["title"])
        title.setStyleSheet("font-size: 18px; font-weight: 700; color: #FFFFFF;")
        layout.addWidget(title)

        body = QLabel(info["body"])
        body.setWordWrap(True)
        body.setStyleSheet("color: #BAC6E6; line-height: 1.5; font-size: 13px;")
        layout.addWidget(body)

        btn_row = QHBoxLayout()
        btn_row.addStretch()

        deny_btn = QPushButton("Keep OFF")
        deny_btn.clicked.connect(self.reject)
        btn_row.addWidget(deny_btn)

        allow_btn = QPushButton(info["allow"])
        allow_btn.setObjectName("primaryBtn")
        allow_btn.setDefault(True)
        allow_btn.clicked.connect(self.accept)
        btn_row.addWidget(allow_btn)

        layout.addLayout(btn_row)


def confirm_permission(permission_key: str, parent=None) -> bool:
    """Display the explicit permission dialog and return True only if approved."""
    dlg = PermissionDialog(permission_key, parent=parent)
    return dlg.exec() == QDialog.DialogCode.Accepted
