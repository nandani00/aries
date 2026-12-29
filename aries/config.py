"""Configuration, paths, constants, and typed settings for ARIES."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, List


APP_NAME = "ARIES"
APP_VERSION = "2.0.0"

ROOT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
SPRITES_DIR = ASSETS_DIR / "sprites"
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "aries.db"
SCREENSHOT_TEMP_DIR = DATA_DIR / "temp_captures"

DATA_DIR.mkdir(parents=True, exist_ok=True)
SPRITES_DIR.mkdir(parents=True, exist_ok=True)


class Mood:
    """All 9 core character expressions for Aries."""

    HAPPY = "happy"
    ANGRY = "angry"
    LISTENING = "listening"
    ANNOYED = "annoyed"
    SARCASTIC = "sarcastic"
    CRINGE = "cringe"
    SPEAKING = "speaking"
    SLEEPING = "sleeping"
    THINKING = "thinking"

    ALL: List[str] = [
        HAPPY,
        ANGRY,
        LISTENING,
        ANNOYED,
        SARCASTIC,
        CRINGE,
        SPEAKING,
        SLEEPING,
        THINKING,
    ]


class Gender:
    """Retained for backward compatibility with existing helpers/tests."""

    GIRL = "girl"
    BOY = "boy"
    ALL: List[str] = [GIRL, BOY]


class ActivityCategory:
    CODING = "coding"
    STUDYING = "studying"
    EDITING = "editing"
    WRITING = "writing"
    BROWSING = "browsing"
    ENTERTAINMENT = "entertainment"
    GAMING = "gaming"
    MESSAGING = "messaging"
    SYSTEM = "system"
    OTHER = "other"

    ALL: List[str] = [
        CODING,
        STUDYING,
        EDITING,
        WRITING,
        BROWSING,
        ENTERTAINMENT,
        GAMING,
        MESSAGING,
        SYSTEM,
        OTHER,
    ]


MOOD_COLORS: Dict[str, str] = {
    Mood.HAPPY: "#6ED9A0",
    Mood.ANGRY: "#E8606E",
    Mood.LISTENING: "#67C8F0",
    Mood.ANNOYED: "#E8A25B",
    Mood.SARCASTIC: "#C895E8",
    Mood.CRINGE: "#E8D06A",
    Mood.SPEAKING: "#82DFD0",
    Mood.SLEEPING: "#7B8CA8",
    Mood.THINKING: "#8FA8E8",
}

MOOD_LABELS: Dict[str, str] = {
    Mood.HAPPY: "Happy",
    Mood.ANGRY: "Angry",
    Mood.LISTENING: "Listening",
    Mood.ANNOYED: "Annoyed",
    Mood.SARCASTIC: "Sarcastic",
    Mood.CRINGE: "Cringe",
    Mood.SPEAKING: "Speaking",
    Mood.SLEEPING: "Sleeping",
    Mood.THINKING: "Thinking",
}

RECOMMENDED_OLLAMA_MODELS: List[Dict[str, str]] = [
    {"name": "llama3.2:3b", "note": "Installed default (~2.0 GB RAM) — sharp & balanced"},
    {"name": "gemma2:2b", "note": "Lighter (~1.6 GB RAM) — faster on 8GB CPU"},
    {"name": "qwen2.5:3b", "note": "Strong reasoning & coding (~1.9 GB RAM)"},
]

# Short, casual wake-word response cues (no goal nagging, no Ollama wait)
WAKE_RESPONSES: List[str] = [
    "Yeah?",
    "Listening.",
    "Go ahead.",
    "Mm? What's up?",
]

# Brief casual greeting spoken once when Aries opens
STARTUP_GREETINGS: List[str] = [
    "Hey, I'm here.",
    "Online. Talk whenever.",
    "Hey — ready when you are.",
    "I'm up. What do you need?",
]

# Strictness profiles for Focus Watchdog Mode (PDF Section 9 defaults)
WATCHDOG_PROFILES: Dict[str, Dict[str, float]] = {
    "relaxed": {"grace_sec": 180.0, "away_sec": 240.0, "cooldown_sec": 420.0, "break_overrun_sec": 180.0},
    "balanced": {"grace_sec": 120.0, "away_sec": 180.0, "cooldown_sec": 300.0, "break_overrun_sec": 120.0},
    "strict": {"grace_sec": 45.0, "away_sec": 90.0, "cooldown_sec": 180.0, "break_overrun_sec": 60.0},
}

ACTIVITY_PROFILES: Dict[str, str] = {
    "computer_study": "Computer Study (coding, docs, Java, notes)",
    "paper_study": "Paper Study (desk, head down, writing, book)",
    "reading_lecture": "Reading / Lecture (stillness never counts against you)",
}


@dataclass
class CharacterConfig:
    """Single fixed Aries identity (compact mini-cat companion)."""

    name: str = "Aries"
    gender: str = Gender.GIRL
    accent_color: str = "#9B7EB8"
    scale: float = 1.0

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "CharacterConfig":
        if not isinstance(data, dict):
            return cls()
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)


@dataclass
class PersonalityConfig:
    """Default sleepy, brutally honest, slightly sarcastic Aries traits."""

    honesty: int = 88
    sarcasm: int = 78
    strictness: int = 76
    humor: int = 72
    empathy: int = 60
    energy: int = 45
    custom_instructions: str = ""

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "PersonalityConfig":
        if not isinstance(data, dict):
            return cls()
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)


@dataclass
class AIConfig:
    provider: str = "ollama"               # "ollama" or "openai_compatible"
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2:3b"
    vision_model: str = ""                 # Reserved for future screen features
    openai_base_url: str = "http://localhost:1234/v1"
    openai_model: str = ""
    openai_api_key: str = ""
    temperature: float = 0.78
    max_tokens: int = 260
    timeout_sec: int = 60

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "AIConfig":
        if not isinstance(data, dict):
            return cls()
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)


@dataclass
class VoiceConfig:
    voice_name: str = ""                   # Auto-pick local SAPI5 voice if blank
    rate: int = 180                        # Words per minute (100-260)
    volume: float = 0.9                    # 0.0-1.0
    stt_engine: str = "faster_whisper"     # "faster_whisper" (tiny.en) or "vosk"
    wake_word_enabled: bool = False        # Explicit opt-in for "Hey Aries"
    wake_phrase: str = "hey aries"
    auto_speak_replies: bool = True
    listen_continuous: bool = True         # Stay ready in direct-listen mode when Mic is ON
    mic_device_index: int = -1             # -1 = OS default input device

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> "VoiceConfig":
        if not isinstance(data, dict):
            return cls()
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        filtered = {k: v for k, v in data.items() if k in valid}
        return cls(**filtered)


@dataclass
class RuntimePermissions:
    """Explicit opt-in states. Hardware sensors always start OFF."""

    aries_active: bool = True
    voice_enabled: bool = True
    mic_enabled: bool = False
    wake_word_active: bool = False
    # Reserved for future phases (inactive in this build)
    monitoring_enabled: bool = False
    screen_window_allowed: bool = False
    screen_capture_allowed: bool = False
    camera_allowed: bool = False
    camera_enabled: bool = False

    def to_dict(self) -> Dict:
        return asdict(self)


DEFAULT_SETTINGS: Dict[str, object] = {
    "setup_complete": True,
    "user_name": "Boss",
    "floating_x": -1,
    "floating_y": -1,
    "floating_visible": True,
    "character": CharacterConfig().to_dict(),
    "personality": PersonalityConfig().to_dict(),
    "ai": AIConfig().to_dict(),
    "voice": VoiceConfig().to_dict(),
    "distraction_grace_seconds": 90,
    "reminder_cooldown_seconds": 180,
    "camera_away_seconds": 6,
    "allow_proactive_window_comment": False,
    "screen_window_permission_granted": False,
    "screen_capture_permission_granted": False,
    "camera_permission_granted": False,
    "mic_permission_granted": False,
}
