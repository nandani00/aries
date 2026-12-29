"""Isolated Vision child process (PDF Sections 1 & 5).

Exists ONLY while Camera is ON. Turning Camera OFF terminates this process,
releasing the webcam handle and memory completely.

Implements:
- Tier 0 Gate: frame difference, brightness, blur variance (detects covered/dark lens)
- Tier 1 Presence: Haar face detection with rolling-window confidence smoothing
- Structured fact observations (NOT judgments) over multiprocessing Pipe
- In-memory frames only (never written to disk)
"""

from __future__ import annotations

import collections
import datetime as dt
import multiprocessing as mp
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import numpy as np


_BUNDLED_CASCADE = (
    Path(__file__).resolve().parent / "assets" / "haarcascade_frontalface_default.xml"
)

_OBJ_PATTERNS: List[Tuple[str, re.Pattern[str]]] = [
    ("phone", re.compile(r"\b(?:smartphone|cell\s*phone|mobile\s*phone|phone|iphone|android)\b", re.I)),
    ("book", re.compile(r"\b(?:textbook|books?)\b", re.I)),
    ("notebook", re.compile(r"\b(?:notebook|notepad|journal|binder)\b", re.I)),
    ("laptop", re.compile(r"\b(?:laptop|macbook|computer|monitor|screen)\b", re.I)),
    ("pen", re.compile(r"\b(?:pen|pencil|stylus)\b", re.I)),
    ("mug", re.compile(r"\b(?:mug|coffee\s*cup|cup)\b", re.I)),
    ("water bottle", re.compile(r"\b(?:water\s*bottle|bottle)\b", re.I)),
    ("chair", re.compile(r"\b(?:chair)\b", re.I)),
    ("desk", re.compile(r"\b(?:desk|table)\b", re.I)),
]
_PERSON_RE = re.compile(r"\b(?:person|man|woman|student|guy|girl|boy|someone|he|she|people|human)\b", re.I)
_STUDY_ACT_RE = re.compile(r"\b(?:study|studying|reading|writing|taking\s+notes|homework|textbook)\b", re.I)
_LAPTOP_ACT_RE = re.compile(r"\b(?:typing|coding|programming|working\s+on\s+(?:a\s+|the\s+)?laptop|computer)\b", re.I)
_PHONE_ACT_RE = re.compile(r"\b(?:holding\s+(?:a\s+|the\s+)?phone|scrolling|texting|using\s+(?:a\s+|the\s+)?(?:smart)?phone|looking\s+at\s+(?:a\s+|the\s+)?phone)\b", re.I)


def extract_caption_signals(caption: str) -> Dict[str, Any]:
    """Extract tentative object/activity hints from a plain Moondream caption."""
    text = " ".join((caption or "").strip().split())
    objs = [name for name, pat in _OBJ_PATTERNS if pat.search(text)]
    person = bool(_PERSON_RE.search(text))
    if _PHONE_ACT_RE.search(text):
        activity = "phone"
    elif _STUDY_ACT_RE.search(text):
        activity = "studying"
    elif _LAPTOP_ACT_RE.search(text):
        activity = "laptop_work"
    elif "phone" in objs and "laptop" not in objs:
        activity = "possible_phone"
    elif not person and "desk" in objs:
        activity = "empty_desk"
    else:
        activity = "unknown"
    return {
        "person_mentioned": person,
        "objects": objs,
        "activity_hint": activity,
        "raw_caption": text,
    }


def build_visual_evidence(
    obs: Optional[Dict[str, Any]],
    caption: str,
    screen_desc: str = "",
) -> Dict[str, Any]:
    """Separate confirmed local sensor facts from uncertain single-frame VLM guesses."""
    obs = obs or {}
    fq = str(obs.get("frame_quality") or "unknown")
    present = obs.get("present") or {}
    face_detected = present.get("value") if fq == "good" else None
    confirmed: Dict[str, Any] = {
        "frame_quality": fq,
        "brightness": obs.get("brightness"),
        "motion": obs.get("motion"),
        "face_detected": face_detected,
        "face_confidence": present.get("conf", 0.0) if fq == "good" else 0.0,
    }
    if screen_desc:
        confirmed["active_window"] = screen_desc

    sigs = extract_caption_signals(caption)
    activity = sigs["activity_hint"]
    objs = set(sigs["objects"])
    # Never label empty_desk when local Tier 1 Haar confirmed a face at the desk
    if activity == "empty_desk" and face_detected is True:
        if "book" in objs or "notebook" in objs:
            activity = "possible_studying"
        elif "laptop" in objs:
            activity = "laptop_work"
        else:
            activity = "unknown"
    elif activity == "unknown" and face_detected is True and ("book" in objs or "notebook" in objs) and "phone" not in objs:
        activity = "possible_studying"

    uncertain: Dict[str, Any] = {
        "source": "single-frame moondream caption (tentative — may miss or mislabel small/cropped items)",
        "caption": sigs["raw_caption"],
        "objects": sigs["objects"],
        "person_mentioned": sigs["person_mentioned"],
        "activity_hint": activity,
    }
    return {"confirmed": confirmed, "uncertain_vlm": uncertain}


def assess_visual_goal_alignment(evidence: Dict[str, Any], goal_category: str) -> Tuple[str, str]:
    """Deterministic goal-vs-evidence gate: returns ('aligned'|'conflict'|'uncertain', reason)."""
    conf = evidence.get("confirmed") or {}
    unc = evidence.get("uncertain_vlm") or {}
    if conf.get("frame_quality") in ("covered_or_dark", "poor_blur"):
        return "uncertain", f"frame is {conf.get('frame_quality')}"
    hint = str(unc.get("activity_hint") or "unknown")
    objs = unc.get("objects") or []
    face = conf.get("face_detected")

    if hint in ("phone", "possible_phone"):
        return "conflict", f"tentative phone visible ({', '.join(objs[:4])})"
    if hint == "empty_desk" and face is False:
        return "conflict", "no face detected and caption shows no person at desk"
    if hint in ("studying", "possible_studying"):
        return "aligned", f"looks aligned with study/work ({', '.join(objs[:4])})"
    if hint == "laptop_work" and goal_category in ("coding", "writing", "editing", "studying"):
        return "aligned", f"looks like active laptop work ({', '.join(objs[:4])})"
    return "uncertain", f"cannot confirm conflict from single frame ({hint})"


def parse_goal_reasoning(text: str, fallback_mood: str = "thinking") -> Tuple[bool, str, str]:
    """Parse INTERRUPT/MOOD/REPLY from Llama 3.2 1B visual goal reasoning."""
    from aries.config import Mood

    raw = (text or "").strip()
    m_int = re.search(r"INTERRUPT\s*:\s*(YES|NO)\b", raw, re.I)
    m_mood = re.search(r"MOOD\s*:\s*([a-zA-Z_]+)", raw, re.I)
    m_reply = re.search(r"REPLY\s*:\s*(.+)", raw, re.I | re.S)

    should_interrupt = bool(m_int and m_int.group(1).upper() == "YES")
    raw_mood = m_mood.group(1).strip().lower() if m_mood else fallback_mood
    mood = raw_mood if raw_mood in Mood.ALL else fallback_mood
    reply = m_reply.group(1).strip() if m_reply else raw
    # Strip any leaked label lines from reply
    reply = re.sub(r"^(?:INTERRUPT|MOOD)\s*:.*$", "", reply, flags=re.I | re.M).strip()
    return should_interrupt, mood, " ".join(reply.split())


def _vision_worker(conn, camera_index: int, away_seconds: float) -> None:
    """Child process loop: captures 640x480 frames, gates quality, emits fact observations."""
    try:
        import cv2
    except ImportError:
        conn.send({"type": "state", "active": False, "message": "OpenCV not installed."})
        return

    cap = cv2.VideoCapture(camera_index, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap = cv2.VideoCapture(camera_index)
    if not cap.isOpened():
        conn.send({"type": "state", "active": False, "message": "Could not open webcam."})
        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    cascade_path = str(_BUNDLED_CASCADE) if _BUNDLED_CASCADE.exists() else None
    face_cascade = cv2.CascadeClassifier(cascade_path) if cascade_path else None
    has_detector = bool(face_cascade is not None and not face_cascade.empty())

    conn.send({
        "type": "state",
        "active": True,
        "message": "Vision process ON — Tier 0 gate + presence active" if has_detector else "Vision process ON — preview only",
    })

    prev_small = None
    present_history: Deque[bool] = collections.deque(maxlen=6)
    last_state = "cannot_tell"
    last_seen_face = time.time()
    left_at = 0.0
    ever_seen = False

    try:
        while True:
            # Handle stop command immediately
            if conn.poll(0):
                try:
                    cmd = conn.recv()
                    if isinstance(cmd, dict) and cmd.get("cmd") == "stop":
                        break
                except (EOFError, OSError):
                    break

            ok, frame = cap.read()
            if not ok or frame is None:
                time.sleep(0.2)
                continue

            # ── Tier 0 Gate: brightness, blur, frame difference (~2-3 FPS) ──
            small = cv2.resize(frame, (160, 120))
            gray_small = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            brightness = float(np.mean(gray_small))
            blur_var = float(cv2.Laplacian(gray_small, cv2.CV_64F).var())
            motion = 0.0
            if prev_small is not None:
                motion = float(np.mean(cv2.absdiff(gray_small, prev_small)))
            prev_small = gray_small

            if brightness < 18.0:
                frame_quality = "covered_or_dark"
            elif blur_var < 12.0:
                frame_quality = "poor_blur"
            else:
                frame_quality = "good"

            # ── Tier 1 Presence (runs even when sitting still!) ─────────────
            face_detected = False
            faces = ()
            if has_detector and face_cascade is not None and frame_quality == "good":
                gray_det = cv2.cvtColor(cv2.resize(frame, (320, 240)), cv2.COLOR_BGR2GRAY)
                faces = face_cascade.detectMultiScale(
                    gray_det, scaleFactor=1.15, minNeighbors=4, minSize=(36, 36)
                )
                face_detected = len(faces) > 0

            now = time.time()
            if frame_quality == "good":
                present_history.append(face_detected)
                agree_ratio = (
                    sum(1 for x in present_history if x) / len(present_history)
                    if present_history else 0.0
                )
                present_val = agree_ratio >= 0.34
                present_conf = round(agree_ratio if present_val else (1.0 - agree_ratio), 2)
            else:
                present_val = None
                present_conf = 0.0

            # Structured fact observation (PDF Section 5 format)
            obs = {
                "t": dt.datetime.now().isoformat(timespec="seconds"),
                "present": {"value": present_val, "conf": present_conf},
                "frame_quality": frame_quality,
                "brightness": round(brightness, 1),
                "blur": round(blur_var, 1),
                "motion": round(motion, 2),
            }

            # Downscaled preview frame (with Haar box for UI display only)
            preview = cv2.resize(frame, (320, 240))
            for (x, y, w, h) in faces:
                cv2.rectangle(preview, (x, y), (x + w, y + h), (155, 126, 184), 2)
            rgb = cv2.cvtColor(preview, cv2.COLOR_BGR2RGB)
            # Clean un-boxed frame for VLM (avoids sending purple Haar box to Moondream)
            raw_rgb = cv2.cvtColor(cv2.resize(frame, (480, 360)), cv2.COLOR_BGR2RGB)

            try:
                conn.send({"type": "frame", "rgb": rgb, "raw_rgb": raw_rgb, "face": face_detected, "obs": obs})
            except (BrokenPipeError, OSError):
                break

            # Rolling stable presence events
            if frame_quality != "good":
                new_state = "cannot_tell"
            elif face_detected:
                ever_seen = True
                last_seen_face = now
                if last_state == "away":
                    gone_for = max(1.0, now - (left_at or last_seen_face))
                    left_at = 0.0
                    conn.send({"type": "event", "event": "returned", "seconds": gone_for})
                new_state = "at_desk"
            elif ever_seen and (now - last_seen_face) >= away_seconds:
                if last_state != "away":
                    left_at = now
                    conn.send({"type": "event", "event": "left_desk", "seconds": now - last_seen_face})
                new_state = "away"
            else:
                new_state = last_state if ever_seen else "cannot_tell"
            last_state = new_state

            time.sleep(0.35)  # ~2.8 FPS — gentle on CPU & RAM
    except Exception as exc:
        try:
            conn.send({"type": "state", "active": False, "message": f"Vision error: {exc}"})
        except Exception:
            pass
    finally:
        cap.release()
        try:
            conn.send({"type": "state", "active": False, "message": "Vision process stopped (camera released)"})
        except Exception:
            pass
        try:
            conn.close()
        except Exception:
            pass


class VisionProcessManager:
    """Supervises the isolated Vision child process so OFF truly releases camera & RAM."""

    def __init__(
        self,
        job_object=None,
        on_frame: Optional[Callable[[np.ndarray, bool], None]] = None,
        on_observation: Optional[Callable[[Dict[str, Any]], None]] = None,
        on_presence_event: Optional[Callable[[str, float], None]] = None,
        on_state_change: Optional[Callable[[bool, str], None]] = None,
        away_seconds: float = 180.0,
    ) -> None:
        self._job = job_object
        self._on_frame = on_frame
        self._on_observation = on_observation
        self._on_presence_event = on_presence_event
        self._on_state_change = on_state_change
        self.away_seconds = max(5.0, float(away_seconds))

        self.active = False
        self.last_obs: Optional[Dict[str, Any]] = None
        self.last_obs_at = 0.0
        self._latest_rgb: Optional[np.ndarray] = None
        self._latest_raw_rgb: Optional[np.ndarray] = None
        self._proc: Optional[mp.Process] = None
        self._conn = None
        self._reader: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def start(self, allowed: bool, camera_index: int = 0) -> bool:
        if not allowed:
            self.stop()
            if self._on_state_change:
                self._on_state_change(False, "Camera permission not granted.")
            return False
        with self._lock:
            if self._proc and self._proc.is_alive():
                return True
            parent_conn, child_conn = mp.Pipe(duplex=True)
            ctx = mp.get_context("spawn")
            proc = ctx.Process(
                target=_vision_worker,
                args=(child_conn, camera_index, self.away_seconds),
                daemon=True,
                name="aries-vision",
            )
            proc.start()
            child_conn.close()
            if self._job:
                self._job.assign_pid(proc.pid)
            self._proc = proc
            self._conn = parent_conn
            self.active = True
            self._reader = threading.Thread(target=self._read_loop, args=(parent_conn, proc), daemon=True)
            self._reader.start()
            return True

    def _read_loop(self, conn, proc: mp.Process) -> None:
        try:
            while proc.is_alive() or conn.poll(0):
                if not conn.poll(0.2):
                    continue
                msg = conn.recv()
                mtype = msg.get("type")
                if mtype == "frame":
                    rgb = msg["rgb"]
                    self._latest_rgb = rgb
                    if "raw_rgb" in msg and msg["raw_rgb"] is not None:
                        self._latest_raw_rgb = msg["raw_rgb"]
                    self.last_obs = msg.get("obs")
                    self.last_obs_at = time.time()
                    if self._on_frame:
                        self._on_frame(rgb, bool(msg.get("face")))
                    if self._on_observation and self.last_obs:
                        self._on_observation(self.last_obs)
                elif mtype == "event":
                    if self._on_presence_event:
                        self._on_presence_event(str(msg.get("event")), float(msg.get("seconds", 0.0)))
                elif mtype == "state":
                    act = bool(msg.get("active"))
                    self.active = act
                    if self._on_state_change:
                        self._on_state_change(act, str(msg.get("message", "")))
        except (EOFError, OSError):
            pass
        finally:
            if self._proc is proc:
                self.active = False
                self._latest_rgb = None
                self._latest_raw_rgb = None
                self.last_obs = None
                self.last_obs_at = 0.0

    def stop(self) -> None:
        """Terminate the Vision child process immediately (releases device & RAM)."""
        with self._lock:
            proc = self._proc
            conn = self._conn
            self._proc = None
            self._conn = None
        if conn is not None:
            try:
                conn.send({"cmd": "stop"})
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        if proc is not None:
            proc.join(timeout=1.5)
            if proc.is_alive():
                proc.terminate()
                proc.join(timeout=1.0)
        self.active = False
        self._latest_rgb = None
        self._latest_raw_rgb = None
        self.last_obs = None
        self.last_obs_at = 0.0
        if self._on_state_change:
            self._on_state_change(False, "Vision process stopped")

    def get_fresh_observation(self, max_age_sec: float = 30.0) -> Optional[Dict[str, Any]]:
        """Return latest observation ONLY if fresher than 30s (PDF Section 7 rule)."""
        if not self.active or not self.last_obs:
            return None
        if (time.time() - self.last_obs_at) > max_age_sec:
            return None
        return self.last_obs

    def capture_frame_base64(self, max_width: int = 480) -> Optional[str]:
        """Encode clean un-boxed raw frame (falls back to preview only if unavailable)."""
        src = self._latest_raw_rgb if self._latest_raw_rgb is not None else self._latest_rgb
        if not self.active or src is None:
            return None
        try:
            import base64
            import io
            from PIL import Image

            img = Image.fromarray(src)
            if img.width > max_width:
                ratio = max_width / float(img.width)
                img = img.resize((max_width, max(1, int(img.height * ratio))))
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=80)
            return base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            return None
