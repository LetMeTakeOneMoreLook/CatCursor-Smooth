"""Win32 plumbing for CatCursor: click-through overlay, cursor hiding, mouse hook.

Everything here talks to Windows via ctypes only. The system cursor scheme is
never written to the registry: we temporarily override the in-memory cursors
and restore them with SPI_SETCURSORS on pause, exit, or watchdog recovery.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from collections import deque
from ctypes import wintypes
from typing import Deque, Tuple

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
winmm = ctypes.windll.winmm
winmm.timeBeginPeriod.argtypes = [ctypes.c_uint]
winmm.timeBeginPeriod.restype = ctypes.c_uint
winmm.timeEndPeriod.argtypes = [ctypes.c_uint]
winmm.timeEndPeriod.restype = ctypes.c_uint


def begin_high_res_timer() -> None:
    """Ask Windows for 1 ms timer resolution so 120+ fps timers actually fire on time."""
    try:
        winmm.timeBeginPeriod(1)
    except Exception:
        pass


def end_high_res_timer() -> None:
    try:
        winmm.timeEndPeriod(1)
    except Exception:
        pass

# Standard cursor resource IDs overridden while the cat is active.
CURSOR_IDS = (
    32512,  # OCR_NORMAL (arrow)
    32513,  # OCR_IBEAM
    32514,  # OCR_WAIT
    32515,  # OCR_CROSS
    32516,  # OCR_UP
    32642,  # OCR_SIZENWSE
    32643,  # OCR_SIZENESW
    32644,  # OCR_SIZEWE
    32645,  # OCR_SIZENS
    32646,  # OCR_SIZEMALL
    32648,  # OCR_HAND
    32649,  # OCR_HAND (Win2000+)
    32650,  # OCR_APPSTARTING
    32651,  # OCR_HELP
    32671,  # OCR_PIN
    32672,  # OCR_PERSON
)

SPI_SETCURSORS = 0x0057
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
WH_MOUSE_LL = 14
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("pt", POINT),
        ("mouseData", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
user32.SetProcessDpiAwarenessContext.restype = wintypes.BOOL
user32.SetWindowsHookExW.argtypes = [
    ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD,
]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [
    wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM,
]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.CreateCursor.argtypes = [
    wintypes.HINSTANCE, ctypes.c_int, ctypes.c_int,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_ubyte),
    ctypes.POINTER(ctypes.c_ubyte),
]
user32.CreateCursor.restype = wintypes.HICON  # HCURSOR is HICON
user32.SetSystemCursor.argtypes = [wintypes.HICON, wintypes.UINT]
user32.SetSystemCursor.restype = wintypes.BOOL
user32.DestroyCursor.argtypes = [wintypes.HICON]
user32.DestroyCursor.restype = wintypes.BOOL
user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT,
]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


def enable_dpi_awareness() -> None:
    """Use physical pixels everywhere so GetCursorPos matches Qt geometry."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_V2
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def get_cursor_pos() -> Tuple[int, int]:
    pt = POINT()
    if user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 0, 0


def is_button_down(vk: int = 1) -> bool:
    """True while the key/button is held (high bit), ignoring the low 'pressed' bit."""
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def make_click_through(hwnd: int) -> int:
    """Mark a top-level layered window as permanently transparent to input."""
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    new_style = style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
    user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, new_style)
    return user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)


def get_ex_style(hwnd: int) -> int:
    return int(user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE))


def restore_system_cursors() -> bool:
    """Reload the user's current cursor scheme from memory (no registry write)."""
    return bool(user32.SystemParametersInfoW(SPI_SETCURSORS, 0, None, 0))


def hide_system_cursors() -> bool:
    """Replace common system cursors with a 1x1 fully transparent cursor."""
    inst = kernel32.GetModuleHandleW(None)
    and_mask = (ctypes.c_ubyte * 4)(0x80, 0, 0, 0)  # 1x1, all bits masked
    xor_mask = (ctypes.c_ubyte * 4)(0, 0, 0, 0)
    ok = True
    replaced = 0
    for cid in CURSOR_IDS:
        cursor = user32.CreateCursor(inst, 0, 0, 1, 1, and_mask, xor_mask)
        if not cursor:
            ok = False
            continue
        if user32.SetSystemCursor(cursor, cid):
            replaced += 1
        else:
            user32.DestroyCursor(cursor)
            ok = False
    return ok and replaced >= 10


class MouseHook:
    """Low-level global mouse hook feeding a lock-free event deque."""

    def __init__(self) -> None:
        self.events: Deque[Tuple[str, int, int, int]] = deque(maxlen=256)
        self._handle = None
        self._callback = HOOKPROC(self._on_event)

    def _on_event(self, n_code: int, w_param: int, l_param: int) -> int:
        if n_code >= 0:
            data = ctypes.cast(l_param, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
            x, y = int(data.pt.x), int(data.pt.y)
            msg = int(w_param)
            if msg == WM_MOUSEMOVE:
                self.events.append(("move", x, y, 0))
                # Do NOT chain WM_MOUSEMOVE to CallNextHookEx: on this machine it
                # costs ~7 ms per call (measured), which throttles moving the mouse
                # to ~85 events/s and stalls the 120 fps frame loop. Returning 0
                # lets the event through untouched at ~0.5 us.
                return 0
            elif msg == WM_LBUTTONDOWN:
                self.events.append(("left_down", x, y, 0))
            elif msg == WM_LBUTTONUP:
                self.events.append(("left_up", x, y, 0))
            elif msg == WM_RBUTTONDOWN:
                self.events.append(("right_down", x, y, 0))
            elif msg == WM_RBUTTONUP:
                self.events.append(("right_up", x, y, 0))
            elif msg == WM_MBUTTONDOWN:
                self.events.append(("middle_down", x, y, 0))
            elif msg == WM_MBUTTONUP:
                self.events.append(("middle_up", x, y, 0))
            elif msg == WM_MOUSEWHEEL:
                delta = ctypes.c_short((data.mouseData >> 16) & 0xFFFF).value
                self.events.append(("wheel", x, y, int(delta)))
        return int(user32.CallNextHookEx(self._handle, n_code, w_param, l_param))

    def start(self) -> bool:
        if self._handle is not None:
            return True
        # WH_MOUSE_LL runs in the installing thread; a NULL hMod avoids the
        # "module not found" error when the callback lives in Python/ctypes.
        self._handle = user32.SetWindowsHookExW(WH_MOUSE_LL, self._callback, None, 0)
        return bool(self._handle)

    def drain(self):
        while self.events:
            yield self.events.popleft()

    def stop(self) -> None:
        if self._handle is not None:
            user32.UnhookWindowsHookEx(self._handle)
            self._handle = None
        self.events.clear()


_cursor_watchdog: subprocess.Popen | None = None


def start_watchdog(main_pid: int) -> None:
    """Spawn a detached guard that restores cursors if the main process dies.

    Idempotent: the guard lives until the main process exits, so there is no
    reason to start a second one.  apply_cursor() calls this again whenever the
    cursor is re-installed after a pause or a game-mode round trip; without
    the guard every round trip left another ~35 MB watchdog behind.
    """
    global _cursor_watchdog
    if _cursor_watchdog is not None and _cursor_watchdog.poll() is None:
        return
    if getattr(sys, "frozen", False):
        exe = sys.executable
        args = [exe, "--watchdog", str(main_pid)]
    else:
        exe = sys.executable
        script = os.path.abspath(sys.argv[0])
        args = [exe, script, "--watchdog", str(main_pid)]
    detached = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        flags = detached | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        _cursor_watchdog = subprocess.Popen(
            args,
            creationflags=flags,
            close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        pass


def run_watchdog(main_pid: int) -> int:
    """Wait until main_pid exits, then restore system cursors."""
    handle = kernel32.OpenProcess(0x00100000, False, main_pid)  # SYNCHRONIZE
    if not handle:
        # Already gone or inaccessible; restore immediately.
        restore_system_cursors()
        return 0
    try:
        while True:
            result = kernel32.WaitForSingleObject(handle, 1000)
            if result == 0:  # WAIT_OBJECT_0
                restore_system_cursors()
                return 0
            if result != 258:  # WAIT_TIMEOUT
                restore_system_cursors()
                return 0
    finally:
        kernel32.CloseHandle(handle)
