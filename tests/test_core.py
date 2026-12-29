"""Unit & integration tests for ARIES Personal AI Watchdog."""

from __future__ import annotations

import datetime as dt
import tempfile
import time
import unittest
from pathlib import Path

from aries.ai_brain import AIBrain
from aries.vision_process import (
    VisionProcessManager,
    assess_visual_goal_alignment,
    build_visual_evidence,
    extract_caption_signals,
    parse_goal_reasoning,
)
from aries.config import (
    AIConfig,
    ActivityCategory,
    CharacterConfig,
    Gender,
    Mood,
    PersonalityConfig,
    SPRITES_DIR,
)
from aries.database import Database
from aries.memory import MemoryManager
from aries.personality import PersonalityEngine, parse_mood_tag
from aries.productivity import ProductivityEngine, is_activity_distraction
from aries.platform_win import GlobalHotkey
from aries.screen_awareness import ScreenAwareness, classify_activity, try_safe_desktop_action
from aries.voice import (
    InstalledVoice,
    VoiceManager,
    is_wake_phrase,
    pick_voice_for_gender,
    wpm_to_sapi_rate,
)


class TestSpritesAndMoods(unittest.TestCase):
    def test_all_nine_mood_sprites_exist(self) -> None:
        expected = {
            "happy", "angry", "listening", "annoyed",
            "sarcastic", "cringe", "speaking", "sleeping", "thinking",
        }
        self.assertEqual(set(Mood.ALL), expected)
        for mood in expected:
            self.assertTrue((SPRITES_DIR / f"{mood}.png").exists())


class TestDatabaseAndMemory(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")
        self.mem = MemoryManager(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_settings_defaults_and_memory_crud(self) -> None:
        self.assertFalse(self.db.get_setting("camera_permission_granted"))
        self.assertFalse(self.db.get_setting("mic_permission_granted"))
        m1 = self.mem.add_memory("Exams start in May", category="goal", importance=5)
        m2 = self.mem.add_memory("exams start in may", category="goal", importance=5)
        self.assertEqual(m1, m2)
        self.assertTrue(self.mem.update_memory(m1, content="Finals May 12"))
        self.assertEqual(len(self.mem.list_memories(search="May 12")), 1)
        self.assertTrue(self.mem.delete_memory(m1))

    def test_explicit_remember_and_tags(self) -> None:
        self.assertEqual(
            self.mem.detect_explicit_memory("Remember that I hate 8 AM lectures."),
            "I hate 8 AM lectures",
        )
        cleaned, found = self.mem.extract_memory_tags("Noted. [[MEMORY:preference|Dark mode]]")
        self.assertEqual(cleaned, "Noted.")
        self.assertEqual(found, [("preference", "Dark mode")])


class TestFocusWatchdogAndProductivity(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "focus.db")
        self.prod = ProductivityEngine(self.db)

    def tearDown(self) -> None:
        self.db.close()
        self.tmp.cleanup()

    def test_focus_session_lifecycle_and_alignment(self) -> None:
        s = self.prod.start_focus_session("Study OS Chapter 4", target_minutes=30, strictness="strict")
        self.assertEqual(s["status"], "active")
        self.assertEqual(s["category"], ActivityCategory.STUDYING)

        # Quiet while reading/aligned with goal
        distracted, _ = self.prod.check_goal_alignment(
            "Study OS Chapter 4", ActivityCategory.STUDYING, "SumatraPDF.exe", "OS Chapter 4 Notes.pdf", ActivityCategory.STUDYING
        )
        self.assertFalse(distracted)

        # Keyword match overrides generic browsing/video
        distracted_kw, _ = self.prod.check_goal_alignment(
            "Study OS Chapter 4", ActivityCategory.STUDYING, "chrome.exe", "YouTube - OS Chapter 4 Lecture", ActivityCategory.ENTERTAINMENT
        )
        self.assertFalse(distracted_kw)

        # Off-goal entertainment detected clearly
        distracted_off, reason = self.prod.check_goal_alignment(
            "Study OS Chapter 4", ActivityCategory.STUDYING, "chrome.exe", "Netflix - Stranger Things", ActivityCategory.ENTERTAINMENT
        )
        self.assertTrue(distracted_off)
        self.assertIn("chrome.exe", reason)

        self.prod.update_focus_progress(s["id"], add_elapsed=600, add_distraction=30, add_nudge=True)
        self.prod.set_focus_status(s["id"], "paused")
        self.assertEqual(self.prod.get_active_focus_session()["status"], "paused")
        self.prod.set_focus_status(s["id"], "completed")
        self.assertIsNone(self.prod.get_active_focus_session())
        hist = self.prod.list_focus_sessions()
        self.assertEqual(len(hist), 1)
        self.assertEqual(hist[0]["nudges_sent"], 1)

    def test_routines_and_reminders(self) -> None:
        self.assertTrue(is_activity_distraction(ActivityCategory.STUDYING, ActivityCategory.GAMING))
        self.prod.add_routine("Deep Study", ActivityCategory.STUDYING, "09:00", "11:00")
        self.assertIsNotNone(self.prod.get_active_routine(now=dt.datetime(2026, 1, 5, 10, 0)))
        rid = self.prod.add_reminder("Drink water", remind_at=time.time() - 5)
        self.assertEqual(len(self.prod.get_due_reminders(repeat_cooldown=60)), 1)
        self.assertEqual(self.prod.mark_reminder_triggered(rid), 1)


class TestVoiceDesktopActionsAndSafety(unittest.TestCase):
    def test_wake_phrase_and_voice_helpers(self) -> None:
        self.assertTrue(is_wake_phrase("hey aries"))
        self.assertTrue(is_wake_phrase("hey aires"))
        self.assertTrue(is_wake_phrase("aries", is_partial=False))
        self.assertFalse(is_wake_phrase("aries", is_partial=True))
        self.assertTrue(is_wake_phrase("hey aries", is_partial=True))
        self.assertTrue(is_wake_phrase("hey aires", is_partial=True))
        self.assertFalse(is_wake_phrase("random sentence"))
        voices = [
            InstalledVoice("Microsoft David Desktop", "Male", "en-US"),
            InstalledVoice("Microsoft Zira Desktop", "Female", "en-US"),
        ]
        self.assertEqual(pick_voice_for_gender(voices, Gender.GIRL), "Microsoft Zira Desktop")
        self.assertEqual(wpm_to_sapi_rate(180), 0)

    def test_whisper_idle_unload_and_hallucination_filter(self) -> None:
        vm = VoiceManager()
        vm._whisper_model = object()
        vm._whisper_last_used_at = time.time() - 10
        self.assertFalse(vm.maybe_unload_idle_whisper())
        self.assertIsNotNone(vm._whisper_model)
        vm._whisper_last_used_at = time.time() - 305
        self.assertTrue(vm.maybe_unload_idle_whisper())
        self.assertIsNone(vm._whisper_model)

        # Quiet noise hallucination ("Thank you.") must be dropped; loud real phrase kept
        import numpy as np
        class _Seg:
            def __init__(self, text: str) -> None:
                self.text = text
        class _FakeWhisper:
            def transcribe(self, *_args, **_kwargs):
                return [_Seg("Thank you.")], None
        vm.config.stt_engine = "faster_whisper"
        vm._whisper_model = _FakeWhisper()
        vm._whisper_last_used_at = time.time()
        quiet_pcm = np.full(16000, 100, dtype=np.int16)
        loud_pcm = np.full(16000, 900, dtype=np.int16)
        self.assertEqual(vm.transcribe_pcm(quiet_pcm, 16000), "")
        self.assertEqual(vm.transcribe_pcm(loud_pcm, 16000), "Thank you.")

    def test_global_hotkey_register_and_unregister(self) -> None:
        import sys
        if sys.platform != "win32":
            self.skipTest("Win32 only")
        fired = []
        hk = GlobalHotkey(lambda: fired.append(True), vk_code=ord("Q"), hotkey_id=91)
        ok = hk.start()
        self.assertTrue(ok, "RegisterHotKey(Ctrl+Alt+Q) failed (already claimed?)")
        self.assertTrue(hk.active)
        hk.stop()
        self.assertFalse(hk.active)
        self.assertIsNone(hk._thread)

    def test_option_a_visual_evidence_and_raw_capture(self) -> None:
        # Caption extraction on desk scenes
        s1 = extract_caption_signals("A young man is seated at a desk studying with a pen, notebook, and book.")
        self.assertTrue(s1["person_mentioned"])
        self.assertEqual(s1["activity_hint"], "studying")
        self.assertIn("book", s1["objects"])
        self.assertIn("notebook", s1["objects"])

        s2 = extract_caption_signals("A phone, a water bottle, and a book are on the desk.")
        self.assertFalse(s2["person_mentioned"])
        self.assertIn("phone", s2["objects"])
        self.assertEqual(s2["activity_hint"], "possible_phone")

        # Confirmed vs uncertain separation (poor blur must mark face_detected as None)
        ev = build_visual_evidence(
            {"frame_quality": "poor_blur", "brightness": 90.0, "motion": 1.2, "present": {"value": True, "conf": 0.9}},
            "A man typing on a laptop with a mug.",
            screen_desc="Code.exe — main.py",
        )
        self.assertIsNone(ev["confirmed"]["face_detected"])
        self.assertEqual(ev["confirmed"]["active_window"], "Code.exe — main.py")
        self.assertIn("tentative", ev["uncertain_vlm"]["source"])
        self.assertIn("laptop", ev["uncertain_vlm"]["objects"])

        ev_study = build_visual_evidence(
            {"frame_quality": "good", "brightness": 120.0, "motion": 1.0, "present": {"value": True, "conf": 0.9}},
            "urn of water on a desk, open book, notebook, pen, and a mug of coffee.",
        )
        self.assertEqual(ev_study["uncertain_vlm"]["activity_hint"], "possible_studying")
        self.assertEqual(assess_visual_goal_alignment(ev_study, "studying")[0], "aligned")

        ev_phone = build_visual_evidence(
            {"frame_quality": "good", "brightness": 120.0, "motion": 1.0, "present": {"value": True, "conf": 0.9}},
            "urn of water on a desk, a book, a phone, and a backpack are present in a dorm room.",
        )
        self.assertEqual(assess_visual_goal_alignment(ev_phone, "studying")[0], "conflict")

        ev_empty = build_visual_evidence(
            {"frame_quality": "good", "brightness": 120.0, "motion": 0.2, "present": {"value": False, "conf": 0.95}},
            "A wooden desk with an office chair and a water bottle.",
        )
        self.assertEqual(ev_empty["uncertain_vlm"]["activity_hint"], "empty_desk")
        self.assertEqual(assess_visual_goal_alignment(ev_empty, "studying")[0], "conflict")

        # Goal reasoning parser + malformed safe fallback (never auto-interrupt)
        inter, mood, reply = parse_goal_reasoning("INTERRUPT: YES\nMOOD: sarcastic\nREPLY: Looks like a phone — still studying?")
        self.assertTrue(inter)
        self.assertEqual(mood, Mood.SARCASTIC)
        self.assertIn("phone", reply)

        inter_bad, mood_bad, _ = parse_goal_reasoning("random unstructured reply", fallback_mood=Mood.THINKING)
        self.assertFalse(inter_bad)
        self.assertEqual(mood_bad, Mood.THINKING)

        # Clean un-boxed raw frame takes precedence over purple-boxed preview
        import base64, io, numpy as np
        from PIL import Image
        vm = VisionProcessManager()
        vm.active = True
        vm._latest_rgb = np.full((240, 320, 3), 255, dtype=np.uint8)       # white boxed preview
        vm._latest_raw_rgb = np.full((360, 480, 3), 10, dtype=np.uint8)    # dark un-boxed raw
        b64 = vm.capture_frame_base64()
        self.assertIsNotNone(b64)
        decoded = Image.open(io.BytesIO(base64.b64decode(b64)))
        self.assertEqual(decoded.size, (480, 360))
        self.assertLess(np.mean(np.array(decoded)), 30.0)

    def test_describe_image_plain_uses_generate_and_unloads(self) -> None:
        import json
        from unittest.mock import MagicMock, patch
        captured = {}
        class _FakeResp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps({"response": "A desk with a notebook."}).encode("utf-8")

        def _fake_urlopen(req, timeout=0):
            if req.full_url.endswith("/api/tags"):
                m = MagicMock()
                m.__enter__.return_value = m
                m.__exit__.return_value = False
                m.read.return_value = json.dumps({"models": [{"name": "moondream:latest"}]}).encode("utf-8")
                return m
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeResp()

        brain = AIBrain(AIConfig(provider="ollama", vision_model="moondream:latest"))
        with patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            res = brain.describe_image_plain("AAAA")
        self.assertTrue(res.ok)
        self.assertEqual(res.text, "A desk with a notebook.")
        self.assertTrue(captured["url"].endswith("/api/generate"))
        self.assertEqual(captured["body"]["keep_alive"], "0")
        self.assertEqual(captured["body"]["prompt"], "Describe this image briefly.")

    def test_screen_classification_and_safe_allowlist(self) -> None:
        self.assertEqual(classify_activity("Code.exe", "main.py"), ActivityCategory.CODING)
        self.assertEqual(classify_activity("chrome.exe", "YouTube - Python Tutorial"), ActivityCategory.STUDYING)
        # Arbitrary commands MUST be ignored (return None)
        self.assertIsNone(try_safe_desktop_action("run powershell rm -rf /"))
        self.assertIsNone(try_safe_desktop_action("delete my files"))

    def test_permission_gates(self) -> None:
        self.assertIsNone(ScreenAwareness().get_active_window(allowed=False))
        self.assertIsNone(ScreenAwareness().capture_screen_base64(allowed=False))
        self.assertFalse(VisionProcessManager().start(allowed=False))
        self.assertFalse(VoiceManager().start_listening(allowed=False))

    def test_ai_offline_and_personality_prompt(self) -> None:
        mood, text = parse_mood_tag("[MOOD:cringe] Nope.")
        self.assertEqual(mood, Mood.CRINGE)
        self.assertEqual(text, "Nope.")
        prompt = PersonalityEngine().build_system_prompt(
            CharacterConfig(), PersonalityConfig(), "Alex", "(none)", voice_mode=True
        )
        self.assertLess(len(prompt), 500)
        self.assertIn("Never invent", prompt)
        self.assertIn("Now:", prompt)
        full_prompt = PersonalityEngine().build_system_prompt(
            CharacterConfig(), PersonalityConfig(), "Alex", "(none)", voice_mode=False
        )
        self.assertIn("mini-cat", full_prompt)
        brain = AIBrain(AIConfig(provider="ollama", ollama_url="http://127.0.0.1:59999", timeout_sec=2))
        self.assertFalse(brain.chat("sys", [{"role": "user", "content": "hi"}]).ok)


if __name__ == "__main__":
    unittest.main()
