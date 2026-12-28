"""Multi-monitor support: run the whole overlay on the virtual desktop.

On a multi-monitor setup the usable desktop is the *virtual* screen, which can
start at negative coordinates (monitors left of / above the primary one) and is
larger than the primary screen.  The overlay, the pointer feedback and the
mouse hook used to be anchored to the primary screen only, so the cat could
never walk onto a secondary display.

This module switches the whole app to virtual-desktop-relative coordinates:

* the layered overlay is created at the virtual-screen size and positioned at
  (SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN) instead of (0, 0);
* HitWindow.show_at() offsets its placement into real desktop coordinates;
* get_cursor_pos() and MouseHook.drain() subtract the virtual-screen origin so
  the rest of the app (engine bounds, hit testing, nap spots, ...) only ever
  sees coordinates in [0, virtual_width) x [0, virtual_height).

Importing this module applies the patches.  host.py must import it *before*
binding names from win32_cursor / overlay so the from-imports pick up the
patched callables.
"""
from __future__ import annotations

import ctypes

from PyQt6.QtCore import QRect

_mm_user32 = ctypes.windll.user32

# SM_XVIRTUALSCREEN / SM_YVIRTUALSCREEN / SM_CXVIRTUALSCREEN / SM_CYVIRTUALSCREEN
_MM_VX = _mm_user32.GetSystemMetrics(76)
_MM_VY = _mm_user32.GetSystemMetrics(77)
_MM_VW = _mm_user32.GetSystemMetrics(78)
_MM_VH = _mm_user32.GetSystemMetrics(79)


def _virtual_desktop() -> QRect:
    return QRect(_MM_VX, _MM_VY, _MM_VW, _MM_VH)


VIRTUAL_DESKTOP = _virtual_desktop()

# --- overlay: cover and present on the virtual desktop ----------------------
try:
    import overlay as _mm_overlay
except ImportError:          # pragma: no cover - only when overlay is missing
    _mm_overlay = None

if _mm_overlay is not None:
    _mm_orig_ov_init = _mm_overlay.ScreenOverlay.__init__

    def _mm_overlay_init(self, width: int, height: int, on_close=None):
        _mm_orig_ov_init(self, width, height, on_close)
        self._pt_dst.x = _MM_VX
        self._pt_dst.y = _MM_VY
        # SWP_NOSIZE(0x1) | SWP_NOZORDER(0x4) | SWP_NOACTIVATE(0x10)
        _mm_user32.SetWindowPos(self.hwnd, 0, _MM_VX, _MM_VY, 0, 0, 21)

    _mm_overlay.ScreenOverlay.__init__ = _mm_overlay_init

    _mm_orig_show_at = _mm_overlay.HitWindow.show_at

    def _mm_show_at(self, left: int, top: int, width: int, height: int):
        return _mm_orig_show_at(self, left + _MM_VX, top + _MM_VY, width, height)

    _mm_overlay.HitWindow.show_at = _mm_show_at

# --- pointer position & mouse events: translate into virtual-desktop space --
try:
    import win32_cursor as _mm_win32_cursor
except ImportError:          # pragma: no cover - only when win32_cursor is missing
    _mm_win32_cursor = None

if _mm_win32_cursor is not None:
    _mm_orig_get_cursor_pos = _mm_win32_cursor.get_cursor_pos

    def _mm_get_cursor_pos():
        x, y = _mm_orig_get_cursor_pos()
        return (x - _MM_VX, y - _MM_VY)

    _mm_win32_cursor.get_cursor_pos = _mm_get_cursor_pos

    _mm_orig_drain = _mm_win32_cursor.MouseHook.drain

    def _mm_drain(self):
        for kind, x, y, extra in _mm_orig_drain(self):
            yield kind, x - _MM_VX, y - _MM_VY, extra

    _mm_win32_cursor.MouseHook.drain = _mm_drain
