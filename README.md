# ARIES — Interactive AI Desktop Companion

A lightweight, privacy-first Windows desktop AI companion built with **Python + PySide6 + SQLite + local Windows SAPI5 voice + optional OpenCV camera + local Ollama**.

## Quick Start

1. Launch ARIES:
   - Double-click **`run.bat`**, or run:
     ```powershell
     .\.venv\Scripts\python.exe main.py
     ```
2. On first launch, choose **Girl** or **Boy** companion and enter your name.

## Real AI Setup (Recommended for 8GB RAM)

ARIES never fakes AI responses. Connect a real local model using **Ollama** (free, offline, private):

1. Download and install Ollama from https://ollama.com/download
2. Pull a lightweight model suited for 8GB RAM:
   ```powershell
   ollama pull llama3.2:3b
   ```
   Other great lightweight options:
   - `gemma2:2b` (~1.6 GB RAM — fastest)
   - `qwen2.5:3b` (~1.9 GB RAM — great for coding & reasoning)
   - `moondream` (~1.7 GB RAM — optional vision model for screen observation)
3. Open ARIES → **Settings** → click **Detect Models**.

You can also switch the provider to any **OpenAI-compatible endpoint** (e.g., LM Studio, llama.cpp server, or a custom API) in **Settings**.

## Voice (100% Local Offline)

- **Text-to-Speech (TTS)**: Uses Windows built-in SAPI5 (`Microsoft David Desktop` for Boy, `Microsoft Zira Desktop` for Girl) with instant speech interruption (`Stop Speech`).
- **Speech-to-Text (STT)**: Uses Windows built-in offline `SpeechRecognitionEngine` (`MS-1033-80-DESK`). Audio is never uploaded anywhere.
- **Vosk Wake Word / Fallback Model**: Not included in the repo (~40 MB download). Download [vosk-model-small-en-us-0.15.zip](https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip) and extract it to `aries/assets/vosk-model-small-en-us-0.15/`.

## Privacy & Permissions

- **Microphone, Camera, Screen Window Access, Screen Capture, and Monitoring all start OFF.**
- Every sensitive capability requires explicit confirmation before enabling.
- Turning any switch OFF immediately terminates its worker/timer and releases hardware handles.
- On-demand Screen Capture resets to **OFF** every time ARIES restarts.
- All data (settings, memories, chat history, tasks, routines, reminders, permission audit log) stays locally in `data/aries.db`.

## Running Tests

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Architecture

- `aries/config.py` — Config dataclasses, moods, defaults
- `aries/database.py` — Thread-safe SQLite storage & audit log
- `aries/memory.py` — Persistent memory CRUD, search, explicit remember detection
- `aries/personality.py` — Character/trait prompt builder & `[MOOD:...]` parser
- `aries/ai_brain.py` — Real Ollama & OpenAI-compatible HTTP client (no fake replies)
- `aries/voice.py` — Offline SAPI5 TTS (interruptible) & offline Windows STT
- `aries/screen_awareness.py` — Permission-gated Win32 active window reader & opt-in capture
- `aries/camera.py` — Permission-gated OpenCV Haar-cascade face presence detector
- `aries/productivity.py` — Tasks, routines, distraction rules & adaptive reminders
- `aries/controller.py` — Central Qt coordinator connecting backend workers & UI signals
- `aries/ui/` — Animated `QPainter` character, floating companion, hub UI, dialogs
