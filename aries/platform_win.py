"""Windows Job Object helper so child processes always die with ARIES."""

from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Callable, Optional


class _JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _IO_COUNTERS(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", _IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class WindowsJobObject:
    """Assigns child PIDs to a kill-on-close Win32 Job Object (prevents orphaned sensors)."""

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JobObjectExtendedLimitInformation = 9
    _PROCESS_SET_QUOTA = 0x0100
    _PROCESS_TERMINATE = 0x0001

    def __init__(self) -> None:
        self._handle = None
        if sys.platform != "win32":
            return
        try:
            k32 = ctypes.windll.kernel32
            h = k32.CreateJobObjectW(None, None)
            if not h:
                return
            info = _JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
            info.BasicLimitInformation.LimitFlags = self._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = k32.SetInformationJobObject(
                h,
                self._JobObjectExtendedLimitInformation,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if ok:
                self._handle = h
            else:
                k32.CloseHandle(h)
        except Exception:
            self._handle = None

    def assign_pid(self, pid: int) -> bool:
        if not self._handle or sys.platform != "win32" or not pid:
            return False
        try:
            k32 = ctypes.windll.kernel32
            proc = k32.OpenProcess(self._PROCESS_SET_QUOTA | self._PROCESS_TERMINATE, False, int(pid))
            if not proc:
                return False
            try:
                return bool(k32.AssignProcessToJobObject(self._handle, proc))
            finally:
                k32.CloseHandle(proc)
        except Exception:
            return False

    def close(self) -> None:
        if self._handle and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


def check_free_ram_mb() -> float:
    """Return available system RAM in MB (used by the Resource Governor)."""
    try:
        import psutil
        return psutil.virtual_memory().available / (1024 * 1024)
    except Exception:
        return 2048.0


class GlobalHotkey:
    """System-wide Win32 RegisterHotKey listener (works even when Aries is unfocused)."""

    _MOD_ALT = 0x0001
    _MOD_CONTROL = 0x0002
    _MOD_NOREPEAT = 0x4000
    _WM_HOTKEY = 0x0312
    _WM_QUIT = 0x0012

    def __init__(self, callback: Callable[[], None], vk_code: int = ord("Q"), hotkey_id: int = 1) -> None:
        self._callback = callback
        self._vk = vk_code
        self._id = hotkey_id
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self._registered = threading.Event()
        self.active = False

    def start(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._thread and self._thread.is_alive():
            return self.active
        self._registered.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="aries-global-hotkey")
        self._thread.start()
        self._registered.wait(timeout=1.5)
        return self.active

    def _loop(self) -> None:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())
        mods = self._MOD_CONTROL | self._MOD_ALT | self._MOD_NOREPEAT
        ok = bool(user32.RegisterHotKey(None, self._id, mods, self._vk))
        self.active = ok
        self._registered.set()
        if not ok:
            return
        try:
            msg = wintypes.MSG()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                if msg.message == self._WM_HOTKEY and msg.wParam == self._id:
                    try:
                        self._callback()
                    except Exception:
                        pass
                elif msg.message == self._WM_QUIT:
                    break
        finally:
            user32.UnregisterHotKey(None, self._id)
            self.active = False

    def stop(self) -> None:
        if self._thread and self._thread.is_alive() and self._thread_id and sys.platform == "win32":
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, self._WM_QUIT, 0, 0)
            except Exception:
                pass
            self._thread.join(timeout=1.5)
        self._thread = None
        self.active = False
