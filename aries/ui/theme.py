"""Modern futuristic dark-glass Qt theme for ARIES."""

from __future__ import annotations


def build_stylesheet(accent: str = "#5CE1E6") -> str:
    return f"""
QWidget {{
    color: #E8ECF8;
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 13px;
}}

QMainWindow, QDialog {{
    background-color: #0D101B;
}}

QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{
    background-color: #0D101B;
    border: none;
}}

/* Sidebar */
#sidebar {{
    background-color: #111626;
    border-right: 1px solid rgba(255, 255, 255, 0.07);
}}

#brandTitle {{
    font-size: 20px;
    font-weight: 800;
    letter-spacing: 3px;
    color: {accent};
}}

#brandSub {{
    font-size: 11px;
    color: #7D88A8;
    letter-spacing: 1px;
}}

QPushButton#navBtn {{
    background: transparent;
    border: none;
    border-radius: 10px;
    padding: 10px 14px;
    text-align: left;
    color: #9AA6C7;
    font-weight: 600;
    font-size: 13px;
}}

QPushButton#navBtn:hover {{
    background-color: rgba(255, 255, 255, 0.05);
    color: #FFFFFF;
}}

QPushButton#navBtn[active="true"] {{
    background-color: rgba(92, 225, 230, 0.14);
    color: {accent};
    border-left: 3px solid {accent};
}}

/* Cards & Panels */
QFrame#card, QGroupBox {{
    background-color: #141A2C;
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 14px;
}}

QGroupBox {{
    margin-top: 12px;
    padding-top: 16px;
    font-weight: 700;
    color: #C7D2EE;
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    left: 14px;
    padding: 0 6px;
}}

QLabel#pageTitle {{
    font-size: 22px;
    font-weight: 700;
    color: #F4F7FF;
}}

QLabel#pageSubtitle {{
    font-size: 12px;
    color: #8A96B8;
}}

QLabel#sectionLabel {{
    font-size: 13px;
    font-weight: 700;
    color: #CFD8F2;
}}

QLabel#muted {{
    color: #7E89AA;
    font-size: 12px;
}}

QLabel#badgeLive {{
    background-color: rgba(255, 82, 99, 0.18);
    border: 1px solid #FF5263;
    color: #FF8A95;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}

QLabel#badgeOk {{
    background-color: rgba(75, 227, 172, 0.14);
    border: 1px solid #4BE3AC;
    color: #7AF0C5;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}

QLabel#badgeWarn {{
    background-color: rgba(247, 160, 72, 0.15);
    border: 1px solid #F7A048;
    color: #FFC07E;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 700;
}}

QLabel#badgeOff {{
    background-color: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    color: #8A96B8;
    border-radius: 10px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
}}

/* Buttons */
QPushButton {{
    background-color: #1D253E;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 7px 14px;
    font-weight: 600;
    color: #E8ECF8;
}}

QPushButton:hover {{
    background-color: #263152;
    border-color: rgba(255, 255, 255, 0.22);
}}

QPushButton:pressed {{
    background-color: #182036;
}}

QPushButton:disabled {{
    opacity: 0.45;
    color: #626D8A;
}}

QPushButton#primaryBtn {{
    background-color: {accent};
    color: #0B1020;
    border: none;
    font-weight: 700;
}}

QPushButton#primaryBtn:hover {{
    background-color: #88ECF0;
}}

QPushButton#dangerBtn {{
    background-color: rgba(255, 82, 99, 0.16);
    border: 1px solid #FF5263;
    color: #FF8C97;
}}

QPushButton#dangerBtn:hover {{
    background-color: rgba(255, 82, 99, 0.28);
}}

QPushButton#toggleBtn {{
    background-color: #1A2138;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    padding: 8px 14px;
    font-weight: 700;
    color: #8F9BBF;
}}

QPushButton#toggleBtn:checked {{
    background-color: rgba(75, 227, 172, 0.16);
    border: 1px solid #4BE3AC;
    color: #7AF0C5;
}}

QPushButton#micToggle:checked {{
    background-color: rgba(255, 82, 99, 0.22);
    border: 1px solid #FF5263;
    color: #FF9BA4;
}}

QPushButton#masterSwitch {{
    background-color: #251B28;
    border: 1px solid #FF5263;
    border-radius: 12px;
    padding: 9px 14px;
    color: #FF8C97;
    font-weight: 800;
    letter-spacing: 0.6px;
}}

QPushButton#masterSwitch:checked {{
    background-color: rgba(75, 227, 172, 0.16);
    border: 1px solid #4BE3AC;
    color: #4BE3AC;
}}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QComboBox, QSpinBox, QTimeEdit {{
    background-color: #0F1423;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 9px;
    padding: 7px 10px;
    color: #EDF1FC;
    selection-background-color: {accent};
    selection-color: #0B1020;
}}

QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{
    border: 1px solid {accent};
}}

QComboBox::drop-down {{
    border: none;
    width: 24px;
}}

QComboBox QAbstractItemView {{
    background-color: #151B2E;
    border: 1px solid rgba(255, 255, 255, 0.12);
    selection-background-color: rgba(92, 225, 230, 0.22);
    color: #EDF1FC;
}}

/* Sliders */
QSlider::groove:horizontal {{
    height: 6px;
    background: #232C47;
    border-radius: 3px;
}}

QSlider::sub-page:horizontal {{
    background: {accent};
    border-radius: 3px;
}}

QSlider::handle:horizontal {{
    background: #FFFFFF;
    border: 2px solid {accent};
    width: 14px;
    height: 14px;
    margin: -5px 0;
    border-radius: 8px;
}}

/* Lists & Tables */
QTableWidget, QListWidget {{
    background-color: #0F1423;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    gridline-color: rgba(255, 255, 255, 0.05);
    alternate-background-color: #13192B;
}}

QHeaderView::section {{
    background-color: #161D33;
    color: #9DA9CA;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    font-weight: 700;
}}

QTableWidget::item:selected, QListWidget::item:selected {{
    background-color: rgba(92, 225, 230, 0.18);
    color: #FFFFFF;
}}

/* Progress Bar */
QProgressBar {{
    background-color: #0F1423;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 6px;
    text-align: center;
    height: 10px;
    font-size: 10px;
}}

QProgressBar::chunk {{
    background-color: {accent};
    border-radius: 5px;
}}

/* Scrollbars */
QScrollArea {{
    border: none;
    background: transparent;
}}

QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 2px;
}}

QScrollBar::handle:vertical {{
    background: rgba(255, 255, 255, 0.15);
    border-radius: 4px;
    min-height: 24px;
}}

QScrollBar::handle:vertical:hover {{
    background: rgba(255, 255, 255, 0.28);
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0;
}}
"""
