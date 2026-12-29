"""Permission-gated desktop window awareness and opt-in screen capture.

Never accesses active windows or captures the screen without explicit authorization.
"""

from __future__ import annotations

import base64
import ctypes
import io
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Optional, Tuple

from aries.config import ActivityCategory


@dataclass
class WindowSnapshot:
    app_name: str
    window_title: str
    category: str
    pid: int
    timestamp: float


# App executable hints -> category
_APP_RULES = {
    ActivityCategory.CODING: (
        "code.exe", "cursor.exe", "pycharm64.exe", "pycharm.exe", "idea64.exe",
        "webstorm64.exe", "clion64.exe", "devenv.exe", "sublime_text.exe",
        "windowsterminal.exe", "wt.exe", "powershell.exe", "cmd.exe",
        "git-bash.exe", "nvim.exe", "notepad++.exe", "androidstudio64.exe",
    ),
    ActivityCategory.EDITING: (
        "premiere", "afterfx.exe", "resolve.exe", "davinci", "capcut.exe",
        "photoshop.exe", "illustrator.exe", "figma.exe", "blender.exe",
        "canva.exe", "audacity.exe", "obs64.exe", "filmora",
    ),
    ActivityCategory.WRITING: (
        "winword.exe", "obsidian.exe", "notion.exe", "onenote.exe",
        "typora.exe", "libreoffice", "soffice.bin", "powerpnt.exe", "excel.exe",
    ),
    ActivityCategory.STUDYING: (
        "anki.exe", "acrord32.exe", "acrobat.exe", "sumatrapdf.exe",
        "foxitpdfreader.exe", "zotero.exe", "calibre.exe",
    ),
    ActivityCategory.MESSAGING: (
        "discord.exe", "telegram.exe", "whatsapp", "slack.exe", "teams.exe",
        "zoom.exe", "signal.exe", "messenger",
    ),
    ActivityCategory.GAMING: (
        "steam.exe", "epicgameslauncher.exe", "valorant", "leagueclient",
        "minecraft", "roblox", "gta5", "cs2.exe", "dota2.exe", "genshin",
    ),
    ActivityCategory.ENTERTAINMENT: (
        "spotify.exe", "vlc.exe", "netflix", "mpv.exe",
    ),
    ActivityCategory.SYSTEM: (
        "explorer.exe", "taskmgr.exe", "settings", "systemsettings.exe",
        "applicationframehost.exe", "searchhost.exe",
    ),
}

_BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe")

# Browser title keyword classification
_TITLE_STUDY_KEYWORDS = (
    "wikipedia", "coursera", "khan academy", "edx", "udemy", "mit opencourseware",
    "arxiv", "scholar", "documentation", "docs", "lecture", "textbook",
    "flashcard", "quizlet", "overleaf", "jupyter", "colab", "math", "physics",
    "chemistry", "tutorial", "study", "notes", "pdf", "canvas", "classroom",
)
_TITLE_CODING_KEYWORDS = (
    "github", "gitlab", "stackoverflow", "stack overflow", "leetcode", "hackerrank",
    "codeforces", "localhost", "127.0.0.1", "mdn web docs", "python", "javascript",
    "typescript", "react", "rust", "pull request", "vscode", "api reference",
)
_TITLE_ENTERTAINMENT_KEYWORDS = (
    "youtube", "netflix", "twitch", "tiktok", "instagram", "reels", "shorts",
    "reddit", "x /", "twitter", "facebook", "hulu", "prime video", "disney+",
    "anime", "crunchyroll", "meme", "9gag", "spotify",
)
_TITLE_EDITING_KEYWORDS = (
    "canva", "figma", "photopea", "capcut", "descript", "notion",
)


def classify_activity(app_name: str, window_title: str) -> str:
    """Classify an active window into a productivity/activity category."""
    app = (app_name or "").lower().strip()
    title = (window_title or "").lower().strip()

    # Ignore Aries itself
    if "aries" in title and "python" in app:
        return ActivityCategory.SYSTEM

    if any(b in app for b in _BROWSERS):
        if "youtube" in title:
            if any(s in title for s in ("tutorial", "lecture", "course", "crash course", "explained")):
                return ActivityCategory.STUDYING
            return ActivityCategory.ENTERTAINMENT
        if any(kw in title for kw in _TITLE_CODING_KEYWORDS):
            return ActivityCategory.CODING
        if any(kw in title for kw in _TITLE_STUDY_KEYWORDS):
            return ActivityCategory.STUDYING
        if any(kw in title for kw in _TITLE_EDITING_KEYWORDS):
            return ActivityCategory.EDITING
        if any(kw in title for kw in _TITLE_ENTERTAINMENT_KEYWORDS):
            return ActivityCategory.ENTERTAINMENT
        return ActivityCategory.BROWSING

    for cat, apps in _APP_RULES.items():
        if any(a in app for a in apps):
            return cat

    if any(kw in title for kw in _TITLE_CODING_KEYWORDS):
        return ActivityCategory.CODING
    if any(kw in title for kw in _TITLE_STUDY_KEYWORDS):
        return ActivityCategory.STUDYING
    if any(kw in title for kw in _TITLE_ENTERTAINMENT_KEYWORDS):
        return ActivityCategory.ENTERTAINMENT

    return ActivityCategory.OTHER


def _get_win32_active_window() -> Optional[WindowSnapshot]:
    """Read foreground window title and process executable via Win32 ctypes."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None

        length = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()

        pid = ctypes.c_ulong(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        app_name = "unknown"
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if handle:
            try:
                size = ctypes.c_ulong(512)
                path_buf = ctypes.create_unicode_buffer(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, path_buf, ctypes.byref(size)):
                    app_name = os.path.basename(path_buf.value)
            finally:
                kernel32.CloseHandle(handle)

        if not title and app_name == "unknown":
            return None

        return WindowSnapshot(
            app_name=app_name,
            window_title=title[:180],
            category=classify_activity(app_name, title),
            pid=int(pid.value),
            timestamp=time.time(),
        )
    except Exception:
        return None


class ScreenAwareness:
    """Strictly gated wrapper around window metadata and optional screen observation."""

    def get_active_window(self, allowed: bool) -> Optional[WindowSnapshot]:
        """Return active window info ONLY if user granted screen_window permission."""
        if not allowed:
            return None
        return _get_win32_active_window()

    def capture_screen_base64(self, allowed: bool, max_width: int = 1024) -> Optional[str]:
        """
        Capture a single in-memory JPEG screenshot ONLY when explicitly authorized
        by the user for a vision request. Never saves secretly to disk.
        """
        if not allowed:
            return None
        try:
            from PIL import ImageGrab

            img = ImageGrab.grab(all_screens=False)
            if img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, max(1, int(img.height * ratio))))
            img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=78)
            return base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return None

    def describe_for_prompt(self, snap: Optional[WindowSnapshot]) -> str:
        if not snap:
            return ""
        return (
            f"Active app: {snap.app_name} | Window title: \"{snap.window_title}\" | "
            f"Detected activity: {snap.category}"
        )


# ── Safe Predefined Desktop Actions (Strict Allowlist — No Arbitrary Shell!) ─

_SAFE_APPS = {
    "notepad": ("Notepad", ["notepad.exe"]),
    "calculator": ("Calculator", ["calc.exe"]),
    "calc": ("Calculator", ["calc.exe"]),
    "explorer": ("File Explorer", ["explorer.exe"]),
    "file explorer": ("File Explorer", ["explorer.exe"]),
    "files": ("File Explorer", ["explorer.exe"]),
    "vs code": ("VS Code", ["code.cmd", "code"]),
    "vscode": ("VS Code", ["code.cmd", "code"]),
    "code": ("VS Code", ["code.cmd", "code"]),
    "terminal": ("Windows Terminal", ["wt.exe", "powershell.exe"]),
    "paint": ("Paint", ["mspaint.exe"]),
    "task manager": ("Task Manager", ["taskmgr.exe"]),
    "settings": ("Windows Settings", ["explorer.exe", "ms-settings:"]),
    "chrome": (
        "Google Chrome",
        [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        ],
    ),
    "edge": (
        "Microsoft Edge",
        [
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ],
    ),
    "browser": (
        "Browser",
        [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ],
    ),
}

_OPEN_APP_RE = re.compile(
    r"\b(?:open|launch|start)\s+(?:the\s+|my\s+)?(notepad|calculator|calc|file\s+explorer|explorer|files|vs\s*code|code|terminal|paint|task\s+manager|settings|chrome|edge|browser)\b",
    re.I,
)
_VK_VOLUME_MUTE = 0xAD
_VK_VOLUME_DOWN = 0xAE
_VK_VOLUME_UP = 0xAF


def _tap_media_key(vk: int, times: int = 1) -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        for _ in range(times):
            user32.keybd_event(vk, 0, 0, 0)
            user32.keybd_event(vk, 0, 2, 0)
        return True
    except Exception:
        return False


def try_safe_desktop_action(text: str) -> Optional[Tuple[bool, str]]:
    """
    Execute a predefined safe Windows desktop action if matched.
    Returns (ok, human_message) or None if text is not a desktop action command.
    """
    norm = (text or "").lower().strip()

    if re.search(r"\b(?:mute|unmute)\b", norm):
        ok = _tap_media_key(_VK_VOLUME_MUTE, 1)
        return ok, "Toggled audio mute." if ok else "Could not toggle mute."
    if re.search(r"\bvolume\s+up\b|\blouder\b", norm):
        ok = _tap_media_key(_VK_VOLUME_UP, 3)
        return ok, "Turned volume up." if ok else "Could not adjust volume."
    if re.search(r"\bvolume\s+down\b|\bquieter\b", norm):
        ok = _tap_media_key(_VK_VOLUME_DOWN, 3)
        return ok, "Turned volume down." if ok else "Could not adjust volume."

    m = _OPEN_APP_RE.search(norm)
    if not m:
        return None
    key = " ".join(m.group(1).lower().split())
    if key not in _SAFE_APPS:
        return None
    label, candidates = _SAFE_APPS[key]

    try:
        if key == "settings":
            subprocess.Popen(["explorer.exe", "ms-settings:"], shell=False)
            return True, f"Opened {label}."
        for exe in candidates:
            if "\\" in exe and not os.path.exists(exe):
                continue
            try:
                subprocess.Popen([exe], shell=False)
                return True, f"Opened {label}."
            except FileNotFoundError:
                continue
        return False, f"{label} was not found on this PC."
    except Exception as exc:
        return False, f"Could not open {label}: {exc}"
