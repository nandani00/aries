"""Voice subsystem for ARIES — lightweight local offline TTS, wake word & STT.

- TTS: Native Windows SAPI5 COM (SAPI.SpVoice via pywin32) — <50ms latency, instant stop.
- Wake Word: Lazy-loaded Vosk small (constrained grammar for "Hey Aries" — low CPU/RAM).
- Command STT: Lazy-loaded Faster-Whisper tiny.en (int8, CPU) if selected & installed,
  falling back cleanly to Vosk small so only what's needed is loaded.
- Strict Privacy: Microphone opens ONLY when explicitly enabled by the user,
  and stops immediately on toggle OFF or app exit.
"""

from __future__ import annotations

import gc
import json
import queue
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Optional

import numpy as np

from aries.config import ASSETS_DIR, Gender, Mood, VoiceConfig


_VOSK_MODEL_DIR = ASSETS_DIR / "vosk-model-small-en-us-0.15"

# SAPI5 Speak flags & RunningState values
_SVSF_ASYNC = 1
_SVSF_PURGE = 2
_SRSE_DONE = 1

# Constrained grammar phrases for Vosk wake-word mode (handles common mishearings of "Aries")
_WAKE_PHRASES = [
    "hey aries",
    "hey aires",
    "hey iris",
    "hey areas",
    "hey eris",
    "hey aris",
    "aries",
]
_WAKE_GRAMMAR_JSON = json.dumps(_WAKE_PHRASES + ["[unk]"])

# Mood -> SAPI5 rate delta (relative to user base rate)
_MOOD_RATE_DELTA = {
    Mood.HAPPY: 1,
    Mood.ANGRY: 2,
    Mood.LISTENING: 0,
    Mood.ANNOYED: 0,
    Mood.SARCASTIC: -1,
    Mood.CRINGE: -1,
    Mood.SPEAKING: 0,
    Mood.SLEEPING: -3,
    Mood.THINKING: -1,
}


@dataclass
class InstalledVoice:
    name: str
    gender: str
    culture: str


@dataclass
class InputDevice:
    index: int
    name: str


def wpm_to_sapi_rate(wpm: int) -> int:
    """Map user-friendly 100-260 WPM slider to SAPI5 rate (-10..10)."""
    clamped = max(100, min(260, int(wpm)))
    return max(-10, min(10, round((clamped - 180) / 16)))


def list_installed_voices() -> List[InstalledVoice]:
    """Enumerate local Windows SAPI5 voices instantly via COM."""
    voices: List[InstalledVoice] = []
    if sys.platform != "win32":
        return voices
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore

        pythoncom.CoInitialize()
        try:
            sp = win32com.client.Dispatch("SAPI.SpVoice")
            tokens = sp.GetVoices()
            for i in range(tokens.Count):
                tok = tokens.Item(i)
                desc = tok.GetDescription()
                name = desc.split(" - ")[0].strip() if " - " in desc else desc
                try:
                    gender = str(tok.GetAttribute("Gender") or "")
                except Exception:
                    gender = ""
                try:
                    lang = str(tok.GetAttribute("Language") or "")
                    culture = "en-US" if lang == "409" else ("en-GB" if lang == "809" else lang)
                except Exception:
                    culture = ""
                if name:
                    voices.append(InstalledVoice(name, gender, culture))
                del tok
            del tokens, sp
        finally:
            pythoncom.CoUninitialize()
        if voices:
            return voices
    except Exception:
        pass
    return voices


def list_input_devices() -> List[InputDevice]:
    """Enumerate available microphone input devices via sounddevice."""
    devices: List[InputDevice] = []
    try:
        import sounddevice as sd

        seen = set()
        for idx, d in enumerate(sd.query_devices()):
            if d.get("max_input_channels", 0) > 0:
                name = str(d.get("name", f"Mic {idx}")).strip()
                if not name or name.startswith("Input ()"):
                    continue
                if name in seen:
                    continue
                seen.add(name)
                devices.append(InputDevice(index=idx, name=name))
    except Exception:
        pass
    return devices


def pick_voice_for_gender(voices: List[InstalledVoice], gender: str) -> str:
    """Select the best matching local voice."""
    if not voices:
        return ""
    want = "female" if gender == Gender.GIRL else "male"
    for v in voices:
        if want in v.gender.lower() and "en" in v.culture.lower():
            return v.name
    for v in voices:
        if want in v.gender.lower():
            return v.name
    return voices[0].name


def is_wake_phrase(text: str, custom_phrase: str = "hey aries", is_partial: bool = False) -> bool:
    """Return True if recognized text contains the wake phrase or close phonetic variant.

    Partial matches require a two-word 'hey ...' phrase to avoid false wakes from
    background chatter; standalone exact 'aries' is allowed only on finalized utterances.
    """
    norm = " ".join(text.lower().strip().split())
    if not norm:
        return False
    phrase = " ".join(custom_phrase.lower().strip().split())
    if phrase and phrase in norm:
        return True
    two_word_variants = [p for p in _WAKE_PHRASES if " " in p]
    if any(p in norm for p in two_word_variants):
        return True
    if not is_partial and norm == "aries":
        return True
    return False


_HALLUCINATION_PHRASES = {
    "thank you", "thank you.", "thanks for watching", "thanks for watching.",
    "you", "you.", "bye", "bye.", "okay", "okay.", "uh", "um", "hmm",
}


def faster_whisper_available() -> bool:
    try:
        import faster_whisper  # noqa: F401
        return True
    except ImportError:
        return False


def vosk_available() -> bool:
    if not _VOSK_MODEL_DIR.exists():
        return False
    try:
        import vosk  # noqa: F401
        import sounddevice  # noqa: F401
        return True
    except ImportError:
        return False


class VoiceManager:
    """Manages local SAPI5 TTS and a 2-state wake-word + command STT listener."""

    def __init__(
        self,
        config: Optional[VoiceConfig] = None,
        gender: str = Gender.BOY,
        on_speaking_change: Optional[Callable[[bool], None]] = None,
        on_transcript: Optional[Callable[[str], None]] = None,
        on_wake_detected: Optional[Callable[[], None]] = None,
        on_mic_level: Optional[Callable[[int], None]] = None,
        on_mic_state: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        self.config = config or VoiceConfig()
        self.gender = gender
        self.voice_enabled = True
        self.mic_enabled = False
        self.wake_word_active = False
        self.is_speaking = False
        self.is_listening = False
        self.listen_mode = "off"  # "off" | "wake" | "command"

        self._on_speaking_change = on_speaking_change
        self._on_transcript = on_transcript
        self._on_wake_detected = on_wake_detected
        self._on_mic_level = on_mic_level
        self._on_mic_state = on_mic_state

        # Native COM TTS thread & command queue
        self._tts_queue: "queue.Queue[tuple]" = queue.Queue()
        self._tts_thread: Optional[threading.Thread] = None
        self._tts_lock = threading.Lock()
        self._tts_stop_flag = threading.Event()
        self._last_spoke_ended_at = 0.0

        # Audio listener thread & lazy models (only loaded when needed!)
        self._listen_stop = threading.Event()
        self._listen_thread: Optional[threading.Thread] = None
        self._listen_lock = threading.Lock()
        self._force_command_event = threading.Event()
        self._followup_event = threading.Event()
        self._vosk_model = None
        self._whisper_model = None
        self._whisper_last_used_at = 0.0
        self._whisper_idle_unload_sec = 300.0
        self._last_wake_at = 0.0
        self.last_stt_latency_sec = 0.0
        self.last_tts_latency_sec = 0.0

        self._voices_cache: Optional[List[InstalledVoice]] = None

    def get_voices(self) -> List[InstalledVoice]:
        if self._voices_cache is None:
            self._voices_cache = list_installed_voices()
        return self._voices_cache

    def update_config(self, config: VoiceConfig, gender: Optional[str] = None) -> None:
        self.config = config
        if gender:
            self.gender = gender

    def set_voice_enabled(self, enabled: bool) -> None:
        self.voice_enabled = bool(enabled)
        if not self.voice_enabled:
            self.stop_speaking()

    # ── TTS (Native Windows SAPI.SpVoice COM) ────────────────────────────────

    def prewarm_tts(self) -> None:
        """Initialize the SAPI5 COM thread eagerly so first wake response is instant."""
        self._ensure_tts_worker()

    def _ensure_tts_worker(self) -> bool:
        if sys.platform != "win32":
            return False
        with self._tts_lock:
            if self._tts_thread and self._tts_thread.is_alive():
                return True
            self._tts_stop_flag.clear()
            self._tts_thread = threading.Thread(target=self._tts_loop, daemon=True)
            self._tts_thread.start()
            return True

    def _set_speaking(self, speaking: bool) -> None:
        if self.is_speaking != speaking:
            self.is_speaking = speaking
            if not speaking:
                self._last_spoke_ended_at = time.time()
            if self._on_speaking_change:
                self._on_speaking_change(speaking)

    def _select_com_voice(self, sp, wanted_name: str) -> None:
        if not wanted_name:
            return
        needle = wanted_name.lower()
        try:
            tokens = sp.GetVoices()
            for i in range(tokens.Count):
                tok = tokens.Item(i)
                if needle in tok.GetDescription().lower():
                    sp.Voice = tok
                    return
        except Exception:
            pass

    def _tts_loop(self) -> None:
        try:
            import pythoncom  # type: ignore
            import win32com.client  # type: ignore
        except ImportError:
            return

        pythoncom.CoInitialize()
        sp = None
        try:
            sp = win32com.client.Dispatch("SAPI.SpVoice")
            active_speaking = False

            while not self._tts_stop_flag.is_set():
                try:
                    item = self._tts_queue.get(timeout=0.06)
                except queue.Empty:
                    if active_speaking:
                        try:
                            state = sp.Status.RunningState
                        except Exception:
                            state = _SRSE_DONE
                        if state == _SRSE_DONE:
                            active_speaking = False
                            self._set_speaking(False)
                    continue

                cmd = item[0]
                if cmd == "QUIT":
                    try:
                        sp.Speak("", _SVSF_ASYNC | _SVSF_PURGE)
                    except Exception:
                        pass
                    break
                if cmd == "STOP":
                    try:
                        sp.Speak("", _SVSF_ASYNC | _SVSF_PURGE)
                    except Exception:
                        pass
                    if active_speaking:
                        active_speaking = False
                        self._set_speaking(False)
                    continue
                if cmd == "SPEAK":
                    _, text, voice_name, rate, volume, purge = item
                    try:
                        if purge:
                            sp.Speak("", _SVSF_ASYNC | _SVSF_PURGE)
                        self._select_com_voice(sp, voice_name)
                        sp.Rate = max(-10, min(10, int(rate)))
                        sp.Volume = max(0, min(100, int(volume)))
                        flags = (_SVSF_ASYNC | _SVSF_PURGE) if purge else _SVSF_ASYNC
                        sp.Speak(text, flags)
                        active_speaking = True
                        self._set_speaking(True)
                    except Exception:
                        active_speaking = False
                        self._set_speaking(False)
        finally:
            self._set_speaking(False)
            del sp
            pythoncom.CoUninitialize()

    def _resolve_voice(self) -> str:
        if self.config.voice_name.strip():
            return self.config.voice_name.strip()
        return pick_voice_for_gender(self.get_voices(), self.gender)

    def speak(self, text: str, mood: str = Mood.HAPPY, force: bool = False, purge: bool = True) -> bool:
        """Speak text locally via native Windows SAPI5. Set purge=False to queue next sentence."""
        clean = " ".join(text.replace("`", "").replace("*", "").split())
        if not clean:
            return False
        if not force and not self.voice_enabled:
            return False
        if not self._ensure_tts_worker():
            return False

        rate = wpm_to_sapi_rate(self.config.rate) + _MOOD_RATE_DELTA.get(mood, 0)
        volume = max(0, min(100, int(self.config.volume * 100)))
        self._tts_queue.put(("SPEAK", clean[:1500], self._resolve_voice(), rate, volume, purge))
        return True

    def stop_speaking(self) -> None:
        """Immediately cancel current speech playback."""
        while not self._tts_queue.empty():
            try:
                self._tts_queue.get_nowait()
            except queue.Empty:
                break
        if self._tts_thread and self._tts_thread.is_alive():
            self._tts_queue.put(("STOP",))
        else:
            self._set_speaking(False)

    # ── Lazy Model Loading (RAM-friendly for 8 GB laptops) ───────────────────

    def _get_vosk_model(self):
        if self._vosk_model is None:
            import vosk

            vosk.SetLogLevel(-1)
            self._vosk_model = vosk.Model(str(_VOSK_MODEL_DIR))
        return self._vosk_model

    def _get_whisper_model(self):
        if self._whisper_model is None:
            from faster_whisper import WhisperModel

            self._whisper_model = WhisperModel(
                "tiny.en",
                device="cpu",
                compute_type="int8",
                cpu_threads=4,
            )
        self._whisper_last_used_at = time.time()
        return self._whisper_model

    def maybe_unload_idle_whisper(self) -> bool:
        """Release faster-whisper (~125 MB RAM) after 5 min of no voice commands."""
        if self._whisper_model is None:
            return False
        if (time.time() - self._whisper_last_used_at) < self._whisper_idle_unload_sec:
            return False
        self._whisper_model = None
        gc.collect()
        return True

    def transcribe_pcm(self, pcm_int16: np.ndarray, samplerate: int = 16000) -> str:
        """Transcribe a recorded command utterance using configured STT engine."""
        if pcm_int16.size < int(samplerate * 0.25):
            return ""
        # Compute peak RMS to filter quiet noise hallucinations
        avg_rms = float(np.sqrt(np.mean(pcm_int16.astype(np.float32) ** 2)))

        use_whisper = (
            self.config.stt_engine == "faster_whisper" and faster_whisper_available()
        )
        if use_whisper:
            try:
                audio_f32 = pcm_int16.astype(np.float32) / 32768.0
                model = self._get_whisper_model()
                segments, _ = model.transcribe(
                    audio_f32,
                    beam_size=1,
                    vad_filter=False,
                    language="en",
                )
                text = " ".join(s.text.strip() for s in segments).strip()
                if text.lower() in _HALLUCINATION_PHRASES and avg_rms < 550.0:
                    return ""
                return text
            except Exception:
                pass

        # Fallback to Vosk small
        if vosk_available():
            import vosk

            rec = vosk.KaldiRecognizer(self._get_vosk_model(), samplerate)
            rec.AcceptWaveform(pcm_int16.tobytes())
            res = json.loads(rec.FinalResult() or "{}")
            return (res.get("text") or "").strip()
        return ""

    # ── Opt-In Microphone & Wake-Word State Machine ──────────────────────────

    def start_listening(self, allowed: bool, wake_word_mode: Optional[bool] = None) -> bool:
        """Start local mic stream (either continuous wake-word or direct command listen)."""
        if not allowed:
            self.stop_listening()
            if self._on_mic_state:
                self._on_mic_state(False, "Microphone permission not granted.")
            return False

        if not vosk_available() and not faster_whisper_available():
            if self._on_mic_state:
                self._on_mic_state(False, "No local STT engine available (install vosk or faster-whisper).")
            return False

        if wake_word_mode is None:
            wake_word_mode = bool(self.config.wake_word_enabled)

        with self._listen_lock:
            self.wake_word_active = bool(wake_word_mode)
            if self._listen_thread and self._listen_thread.is_alive():
                if not wake_word_mode:
                    self._force_command_event.set()
                return True
            self._listen_stop.clear()
            self._force_command_event.clear()
            if not wake_word_mode:
                self._force_command_event.set()
            self.mic_enabled = True
            self._listen_thread = threading.Thread(target=self._audio_loop, daemon=True)
            self._listen_thread.start()
            return True

    def trigger_command_now(self) -> None:
        """Jump straight into command recording (push-to-talk button)."""
        if self._listen_thread and self._listen_thread.is_alive():
            self._force_command_event.set()

    def request_followup_listen(self) -> None:
        """After replying to a voice turn, stay attentive for a follow-up without wake word."""
        if self.wake_word_active and self._listen_thread and self._listen_thread.is_alive():
            self._followup_event.set()

    def _emit_state(self, active: bool, mode: str, msg: str) -> None:
        self.listen_mode = mode
        self.is_listening = active and mode == "command"
        if self._on_mic_state:
            self._on_mic_state(active, msg)

    def _audio_loop(self) -> None:
        try:
            import sounddevice as sd
        except ImportError as exc:
            self._emit_state(False, "off", f"sounddevice missing: {exc}")
            return

        samplerate = 16000
        blocksize = 3200  # 200ms chunks — responsive and light on CPU
        device = self.config.mic_device_index if self.config.mic_device_index >= 0 else None
        audio_q: "queue.Queue[bytes]" = queue.Queue()

        def _callback(indata, frames, time_info, status):
            if not self._listen_stop.is_set():
                audio_q.put(bytes(indata))

        wake_rec = None
        if vosk_available() and self.wake_word_active:
            self._emit_state(True, "wake", "Loading lightweight wake-word listener...")
            try:
                import vosk

                model = self._get_vosk_model()
                wake_rec = vosk.KaldiRecognizer(model, samplerate, _WAKE_GRAMMAR_JSON)
            except Exception as exc:
                self._emit_state(False, "off", f"Wake-word init error: {exc}")
                return

        try:
            with sd.RawInputStream(
                samplerate=samplerate,
                blocksize=blocksize,
                dtype="int16",
                channels=1,
                device=device,
                callback=_callback,
            ):
                state = "command" if self._force_command_event.is_set() else "wake"
                self._force_command_event.clear()

                cmd_chunks: List[np.ndarray] = []
                speech_started = False
                consecutive_voice = 0
                speech_started_at = 0.0
                last_voice_at = 0.0
                cmd_wait_started = time.time()
                noise_floor = 120.0
                last_level_emit = 0.0

                if state == "wake":
                    self._emit_state(True, "wake", 'Wake word active — say "Hey Aries"')
                else:
                    self._emit_state(True, "command", "Listening for your command...")

                while not self._listen_stop.is_set():
                    if self._force_command_event.is_set():
                        self._force_command_event.clear()
                        state = "command"
                        cmd_chunks = []
                        speech_started = False
                        consecutive_voice = 0
                        cmd_wait_started = time.time()
                        self._emit_state(True, "command", "Listening for your command...")
                    elif self._followup_event.is_set() and not self.is_speaking and (time.time() - self._last_spoke_ended_at) >= 0.4:
                        self._followup_event.clear()
                        state = "command"
                        cmd_chunks = []
                        speech_started = False
                        consecutive_voice = 0
                        cmd_wait_started = time.time()
                        self._emit_state(True, "command", "Follow-up window (speak now)...")

                    try:
                        raw = audio_q.get(timeout=0.15)
                    except queue.Empty:
                        continue

                    samples = np.frombuffer(raw, dtype=np.int16)
                    if not samples.size:
                        continue

                    rms = float(np.sqrt(np.mean(samples.astype(np.float32) ** 2)))
                    now = time.time()
                    if (now - last_level_emit) >= 0.09 and self._on_mic_level:
                        last_level_emit = now
                        self._on_mic_level(max(0, min(100, int(rms / 30.0))))

                    # Skip while Aries is speaking (+0.9s tail guard) to prevent self-triggering echo loops
                    if self.is_speaking or (now - self._last_spoke_ended_at) < 0.9:
                        if wake_rec is not None:
                            wake_rec.Reset()
                        continue

                    if state == "wake":
                        # Periodically unload idle faster-whisper to free ~125 MB RAM
                        self.maybe_unload_idle_whisper()
                        # Track ambient noise floor gently
                        noise_floor = 0.96 * noise_floor + 0.04 * min(rms, 600.0)
                        if wake_rec is None:
                            state = "command"
                            cmd_wait_started = now
                            continue
                        # Gate very quiet hiss/murmur so Vosk doesn't false-wake
                        if rms < max(145.0, noise_floor * 1.45):
                            continue
                        if (now - self._last_wake_at) < 1.8:
                            continue
                        triggered = False
                        if wake_rec.AcceptWaveform(raw):
                            text = (json.loads(wake_rec.Result() or "{}").get("text") or "").strip()
                            triggered = is_wake_phrase(text, self.config.wake_phrase, is_partial=False)
                        else:
                            partial = (json.loads(wake_rec.PartialResult() or "{}").get("partial") or "").strip()
                            triggered = is_wake_phrase(partial, self.config.wake_phrase, is_partial=True)
                        if triggered:
                            self._last_wake_at = now
                            wake_rec.Reset()
                            state = "command"
                            cmd_chunks = []
                            speech_started = False
                            consecutive_voice = 0
                            cmd_wait_started = now
                            if self._on_wake_detected:
                                self._on_wake_detected()
                            self._emit_state(True, "command", "Listening for your command...")
                        continue

                    # ── state == "command" ───────────────────────────────────
                    threshold = max(230.0, noise_floor * 2.4)
                    is_voice = rms >= threshold

                    if is_voice:
                        consecutive_voice += 1
                        if not speech_started:
                            cmd_chunks.append(samples.copy())
                            # Require 2 consecutive voiced chunks (~400ms) to ignore clicks/taps
                            if consecutive_voice >= 2:
                                speech_started = True
                                speech_started_at = now
                                last_voice_at = now
                        else:
                            last_voice_at = now
                            cmd_chunks.append(samples.copy())
                    elif speech_started:
                        consecutive_voice = 0
                        cmd_chunks.append(samples.copy())
                        silence_dur = now - last_voice_at
                        total_dur = now - speech_started_at
                        if silence_dur >= 0.75 or total_dur >= 10.0:
                            pcm = np.concatenate(cmd_chunks)
                            cmd_chunks = []
                            speech_started = False
                            consecutive_voice = 0
                            self._emit_state(True, "wake" if self.wake_word_active else "off", "Transcribing command...")
                            t_stt = time.time()
                            transcript = self.transcribe_pcm(pcm, samplerate=samplerate)
                            self.last_stt_latency_sec = time.time() - t_stt
                            if transcript and self._on_transcript:
                                self._on_transcript(transcript)
                            if self.wake_word_active:
                                state = "wake"
                                if wake_rec is not None:
                                    wake_rec.Reset()
                                self._emit_state(True, "wake", 'Wake word active — say "Hey Aries"')
                            elif self.config.listen_continuous:
                                # Direct-listen mode: stay ready without forcing "Hey Aries" every time
                                cmd_wait_started = time.time()
                                self._emit_state(True, "command", "Listening — just speak...")
                            else:
                                break
                    else:
                        consecutive_voice = 0
                        cmd_chunks.clear()
                        if (now - cmd_wait_started) >= 8.0:
                            if self.wake_word_active:
                                state = "wake"
                                self._emit_state(True, "wake", 'Wake word active — say "Hey Aries"')
                            elif self.config.listen_continuous:
                                cmd_wait_started = now
                            else:
                                break
        except Exception as exc:
            self._emit_state(False, "off", f"Mic error: {exc}")
        finally:
            self.mic_enabled = False
            self.wake_word_active = False
            self.is_listening = False
            self.listen_mode = "off"
            if self._on_mic_level:
                self._on_mic_level(0)
            if self._on_mic_state:
                self._on_mic_state(False, "Microphone OFF")

    def stop_listening(self) -> None:
        """Immediately stop microphone capture and wake-word listener."""
        self._listen_stop.set()
        with self._listen_lock:
            t = self._listen_thread
            self._listen_thread = None
        self.mic_enabled = False
        self.wake_word_active = False
        self.is_listening = False
        self.listen_mode = "off"
        if t and t.is_alive():
            t.join(timeout=2.0)
        if self._on_mic_level:
            self._on_mic_level(0)
        if self._on_mic_state:
            self._on_mic_state(False, "Microphone OFF")

    def shutdown(self) -> None:
        """Cleanly stop mic, wake listener, and TTS thread."""
        self.stop_listening()
        self._tts_stop_flag.set()
        self._tts_queue.put(("QUIT",))
        with self._tts_lock:
            t = self._tts_thread
            self._tts_thread = None
        if t and t.is_alive():
            t.join(timeout=1.5)
