"""Windows 10/11 OS monitoring via GetLastInputInfo, WTSRegisterSessionNotification, WM_POWERBROADCAST, and CreateMutexW."""

from __future__ import annotations

import ctypes
import logging
import threading
from collections.abc import Callable
from ctypes import wintypes

from study_tracker.config import SINGLE_INSTANCE_MUTEX_NAME
from study_tracker.platform.base import PlatformMonitor, SingleInstanceLock

logger = logging.getLogger("study_tracker.platform.windows")

# Win32 constants
ERROR_ALREADY_EXISTS = 183
NOTIFY_FOR_THIS_SESSION = 0

WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_POWERBROADCAST = 0x0218
WM_WTSSESSION_CHANGE = 0x02B1

WTS_SESSION_LOGOFF = 0x6
WTS_SESSION_LOCK = 0x7
WTS_SESSION_UNLOCK = 0x8

PBT_APMSUSPEND = 0x0004
PBT_APMRESUMESUSPEND = 0x0007
PBT_APMRESUMEAUTOMATIC = 0x0012

WS_OVERLAPPED = 0x00000000
CS_HREDRAW = 0x0002
CS_VREDRAW = 0x0001

if hasattr(ctypes, "WINFUNCTYPE"):
    WNDPROC = ctypes.WINFUNCTYPE(
        ctypes.c_ssize_t,
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    )
else:  # pragma: no cover - non-Windows import safety
    WNDPROC = ctypes.CFUNCTYPE(ctypes.c_ssize_t)


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("dwTime", wintypes.DWORD),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HANDLE),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HANDLE),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HANDLE),
    ]


class WindowsSingleInstanceLock(SingleInstanceLock):
    """Named kernel mutex ensuring only one copy of the app runs at once on Windows."""

    def __init__(self, mutex_name: str = SINGLE_INSTANCE_MUTEX_NAME) -> None:
        self._mutex_name = mutex_name
        self._handle: wintypes.HANDLE | None = None
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    def acquire(self) -> bool:
        if self._handle is not None:
            return True
        self._kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = self._kernel32.CreateMutexW(None, False, self._mutex_name)
        if not handle:
            err = ctypes.get_last_error()
            logger.error("CreateMutexW failed with Win32 error %s", err)
            return False
        err = ctypes.get_last_error()
        if err == ERROR_ALREADY_EXISTS:
            self._kernel32.CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


class WindowsPlatformMonitor(PlatformMonitor):
    """Monitors Windows idle input, lock/logoff, sleep/resume, and shutdown notifications."""

    def __init__(self) -> None:
        self._user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)

        self._user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
        self._user32.GetLastInputInfo.restype = wintypes.BOOL
        self._kernel32.GetTickCount.argtypes = []
        self._kernel32.GetTickCount.restype = wintypes.DWORD

        self._thread: threading.Thread | None = None
        self._hwnd: wintypes.HWND | None = None
        self._ready_event = threading.Event()
        self._running = False
        self._wndproc_ref: WNDPROC | None = None

        self._on_lock: Callable[[], None] = lambda: None
        self._on_unlock: Callable[[], None] = lambda: None
        self._on_sleep: Callable[[], None] = lambda: None
        self._on_resume: Callable[[], None] = lambda: None
        self._on_shutdown: Callable[[], None] = lambda: None

    def get_idle_seconds(self) -> float:
        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not self._user32.GetLastInputInfo(ctypes.byref(lii)):
            err = ctypes.get_last_error()
            logger.warning("GetLastInputInfo failed with error=%s", err)
            return 0.0
        now_tick = self._kernel32.GetTickCount()
        elapsed_ms = (now_tick - lii.dwTime) & 0xFFFFFFFF
        return elapsed_ms / 1000.0

    def start(
        self,
        *,
        on_lock: Callable[[], None],
        on_unlock: Callable[[], None],
        on_sleep: Callable[[], None],
        on_resume: Callable[[], None],
        on_shutdown: Callable[[], None],
    ) -> None:
        if self._running:
            return
        self._on_lock = on_lock
        self._on_unlock = on_unlock
        self._on_sleep = on_sleep
        self._on_resume = on_resume
        self._on_shutdown = on_shutdown

        self._running = True
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._message_loop,
            name="WindowsPlatformMonitorThread",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=3.0)

    def stop(self) -> None:
        self._running = False
        hwnd = self._hwnd
        if hwnd:
            self._user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._thread = None
        self._hwnd = None

    def _message_loop(self) -> None:
        hinstance = self._kernel32.GetModuleHandleW(None)
        class_name = f"StudyTimeTrackerMonitorWindow_{id(self)}"

        def wnd_proc(hwnd, msg, wparam, lparam):
            try:
                if msg == WM_WTSSESSION_CHANGE:
                    if wparam in (WTS_SESSION_LOCK, WTS_SESSION_LOGOFF):
                        self._on_lock()
                    elif wparam == WTS_SESSION_UNLOCK:
                        self._on_unlock()
                elif msg == WM_POWERBROADCAST:
                    if wparam == PBT_APMSUSPEND:
                        self._on_sleep()
                    elif wparam in (PBT_APMRESUMESUSPEND, PBT_APMRESUMEAUTOMATIC):
                        self._on_resume()
                elif msg == WM_QUERYENDSESSION:
                    return 1
                elif msg == WM_ENDSESSION:
                    if wparam:
                        self._on_shutdown()
                    return 0
                elif msg == WM_CLOSE:
                    self._user32.DestroyWindow(hwnd)
                    return 0
                elif msg == WM_DESTROY:
                    self._user32.PostQuitMessage(0)
                    return 0
            except Exception:
                logger.exception("Error inside Windows message handler for msg=%s", msg)
            return self._user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(wnd_proc)
        self._user32.DefWindowProcW.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        self._user32.DefWindowProcW.restype = ctypes.c_ssize_t

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.style = CS_HREDRAW | CS_VREDRAW
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = class_name

        atom = self._user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            logger.error("RegisterClassExW failed: %s", ctypes.get_last_error())
            self._ready_event.set()
            return

        # Hidden top-level window (NOT HWND_MESSAGE) so broadcast messages like WM_POWERBROADCAST arrive.
        hwnd = self._user32.CreateWindowExW(
            0,
            class_name,
            "StudyTimeTrackerMonitor",
            WS_OVERLAPPED,
            0,
            0,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        if not hwnd:
            logger.error("CreateWindowExW failed: %s", ctypes.get_last_error())
            self._user32.UnregisterClassW(class_name, hinstance)
            self._ready_event.set()
            return

        self._hwnd = hwnd
        registered = self._wtsapi32.WTSRegisterSessionNotification(hwnd, NOTIFY_FOR_THIS_SESSION)
        if not registered:
            logger.warning("WTSRegisterSessionNotification failed: %s", ctypes.get_last_error())

        self._ready_event.set()

        msg = wintypes.MSG()
        while self._running and self._user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._user32.TranslateMessage(ctypes.byref(msg))
            self._user32.DispatchMessageW(ctypes.byref(msg))

        if registered:
            self._wtsapi32.WTSUnRegisterSessionNotification(hwnd)
        self._user32.UnregisterClassW(class_name, hinstance)
        self._hwnd = None
