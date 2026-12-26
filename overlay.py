"""Atomic layered-window presenter for the cat overlay.

Why this exists
---------------
The cat lives in a small click-through overlay window that has to hop across the
screen as the cat roams.  With a regular Qt translucent widget, moving the
window (SetWindowPos) and repainting it (paintEvent) are two separate steps:
between them Windows happily composites the *old* bitmap at the *new* location,
so every hop flashed a ghost copy of the cat for a frame.

Windows' UpdateLayeredWindow() takes the new position, new size and new pixels
in ONE call, so the compositor only ever sees complete frames.  We therefore
present the QImage ourselves instead of letting Qt paint the widget.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

from PyQt6 import sip
from PyQt6.QtGui import QImage

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
WM_CLOSE = 0x0010
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_CAPTURECHANGED = 0x0215
LWA_ALPHA = 0x00000002
GWL_EXSTYLE = -20
HWND_TOPMOST = -1
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT), ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH), ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
    ]


user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT),
    wintypes.DWORD, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetLayeredWindowAttributes.argtypes = [
    wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD,
]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetCapture.argtypes = [wintypes.HWND]
user32.SetCapture.restype = wintypes.HWND
user32.ReleaseCapture.argtypes = []
user32.ReleaseCapture.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

_CLASS_NAME = "CatCursorSmoothOverlay"
_HIT_CLASS = "CatCursorSmoothHit"
_registered: set[str] = set()


def _register_class(hinst, wndproc: WNDPROC, name: str = _CLASS_NAME) -> None:
    if name in _registered:
        return
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = 0
    wc.lpfnWndProc = wndproc
    wc.hInstance = hinst
    wc.lpszClassName = name
    if not user32.RegisterClassExW(ctypes.byref(wc)):
        err = ctypes.get_last_error()
        if err != 1410:  # ERROR_CLASS_ALREADY_EXISTS
            raise ctypes.WinError(err)
    _registered.add(name)


class LayeredOverlay:
    """A WS_EX_LAYERED click-through window whose position and pixels update together."""

    def __init__(self, width: int, height: int, on_close=None):
        self.width, self.height = int(width), int(height)
        self._on_close = on_close
        self._shown = False
        self._destroyed = False
        self.hwnd = None
        self._dib = None
        self._memdc = None
        self._bits = ctypes.c_void_p()

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinst = kernel32.GetModuleHandleW(None)

        self._wndproc_ref = WNDPROC(self._wndproc)
        _register_class(hinst, self._wndproc_ref)

        ex_style = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
                    | WS_EX_TOPMOST | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(
            ex_style, _CLASS_NAME, "CatCursorSmooth", WS_POPUP,
            -32000, -32000, self.width, self.height,
            None, None, hinst, None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = hwnd

        # One reusable 32-bit top-down DIB + memory DC: QImage ARGB32_Premultiplied
        # is B,G,R,A in memory, exactly what a 32bpp BI_RGB DIB expects.
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.width
        bmi.bmiHeader.biHeight = -self.height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        self._memdc = gdi32.CreateCompatibleDC(None)
        self._dib = gdi32.CreateDIBSection(self._memdc, ctypes.byref(bmi),
                                          DIB_RGB_COLORS, ctypes.byref(self._bits), None, 0)
        if not self._memdc or not self._dib or not self._bits:
            raise ctypes.WinError(ctypes.get_last_error())
        gdi32.SelectObject(self._memdc, self._dib)

        self._pt_src = wintypes.POINT(0, 0)
        self._sz = SIZE(self.width, self.height)
        self._blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_CLOSE:
            if self._on_close is not None:
                try:
                    self._on_close()
                except Exception:
                    pass
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def present(self, img: QImage, x: int, y: int) -> None:
        """Show *img* at screen position (x, y) in a single atomic compositor update."""
        if self._destroyed or not self.hwnd:
            return
        if img.width() != self.width or img.height() != self.height:
            raise ValueError("image size does not match overlay size")
        if img.format() != QImage.Format.Format_ARGB32_Premultiplied:
            img = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        nbytes = self.width * self.height * 4
        ctypes.memmove(self._bits, int(img.constBits()), nbytes)

        pt_dst = wintypes.POINT(int(x), int(y))
        screen_dc = user32.GetDC(None)
        try:
            ok = user32.UpdateLayeredWindow(
                self.hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(self._sz),
                self._memdc, ctypes.byref(self._pt_src), 0,
                ctypes.byref(self._blend), ULW_ALPHA,
            )
        finally:
            user32.ReleaseDC(None, screen_dc)
        if not ok:
            raise ctypes.WinError(ctypes.get_last_error())
        if not self._shown:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self._shown = True

    def hide(self) -> None:
        if self.hwnd and not self._destroyed and self._shown:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self._shown = False

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        try:
            if self.hwnd:
                user32.DestroyWindow(self.hwnd)
                self.hwnd = None
        finally:
            if self._memdc:
                gdi32.DeleteDC(self._memdc)
                self._memdc = None
            if self._dib:
                gdi32.DeleteObject(self._dib)
                self._dib = None


class UPDATELAYEREDWINDOWINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hdcDst", wintypes.HDC),
        ("pptDst", ctypes.POINTER(wintypes.POINT)),
        ("psize", ctypes.POINTER(SIZE)),
        ("hdcSrc", wintypes.HDC),
        ("pptSrc", ctypes.POINTER(wintypes.POINT)),
        ("crKey", wintypes.DWORD),
        ("pblend", ctypes.POINTER(BLENDFUNCTION)),
        ("dwFlags", wintypes.DWORD),
        ("prcDirty", ctypes.POINTER(wintypes.RECT)),
    ]


user32.UpdateLayeredWindowIndirect.argtypes = [
    wintypes.HWND, ctypes.POINTER(UPDATELAYEREDWINDOWINFO),
]
user32.UpdateLayeredWindowIndirect.restype = wintypes.BOOL


class ScreenOverlay:
    """Stationary, full-screen click-through layered window with dirty-rect uploads.

    Empirically UpdateLayeredWindow() moving a window + replacing its bitmap is
    NOT atomic at composition time: the compositor may show the old bitmap at
    the new position for a frame (or the new bitmap at the old position).  The
    cure is to never move the window: pin it at (0, 0) covering the primary
    screen, paint straight into its persistent DIB (via a zero-copy QImage),
    and commit only the dirty rectangle (previous + current cat footprint).
    """

    def __init__(self, width: int, height: int, on_close=None):
        self.width, self.height = int(width), int(height)
        self._on_close = on_close
        self._shown = False
        self._presented = False
        self._destroyed = False
        self.hwnd = None
        self._dib = None
        self._memdc = None
        self._bits = ctypes.c_void_p()

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinst = kernel32.GetModuleHandleW(None)

        self._wndproc_ref = WNDPROC(self._wndproc)
        _register_class(hinst, self._wndproc_ref)

        ex_style = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
                    | WS_EX_TOPMOST | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(
            ex_style, _CLASS_NAME, "CatCursorSmooth", WS_POPUP,
            0, 0, self.width, self.height,
            None, None, hinst, None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = hwnd

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = self.width
        bmi.bmiHeader.biHeight = -self.height  # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB
        self._memdc = gdi32.CreateCompatibleDC(None)
        self._dib = gdi32.CreateDIBSection(self._memdc, ctypes.byref(bmi),
                                          DIB_RGB_COLORS, ctypes.byref(self._bits), None, 0)
        if not self._memdc or not self._dib or not self._bits:
            raise ctypes.WinError(ctypes.get_last_error())
        gdi32.SelectObject(self._memdc, self._dib)

        # Zero-copy QImage that paints directly into the DIB pixels.
        self.canvas = QImage(sip.voidptr(self._bits.value), self.width, self.height,
                             self.width * 4, QImage.Format.Format_ARGB32_Premultiplied)

        self._pt_dst = wintypes.POINT(0, 0)
        self._pt_src = wintypes.POINT(0, 0)
        self._sz = SIZE(self.width, self.height)
        self._blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._info = UPDATELAYEREDWINDOWINFO()
        self._info.cbSize = ctypes.sizeof(UPDATELAYEREDWINDOWINFO)
        self._info.pptDst = ctypes.pointer(self._pt_dst)
        self._info.psize = ctypes.pointer(self._sz)
        self._info.hdcSrc = self._memdc
        self._info.pptSrc = ctypes.pointer(self._pt_src)
        self._info.crKey = 0
        self._info.pblend = ctypes.pointer(self._blend)
        self._info.dwFlags = ULW_ALPHA
        self._info.prcDirty = None

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_CLOSE:
            if self._on_close is not None:
                try:
                    self._on_close()
                except Exception:
                    pass
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def commit(self, left: int, top: int, right: int, bottom: int) -> None:
        """Upload the dirty rectangle (left, top, right, bottom) in screen pixels."""
        if self._destroyed or not self.hwnd:
            return
        left, top = max(0, int(left)), max(0, int(top))
        right = min(self.width, int(right))
        bottom = min(self.height, int(bottom))
        if right <= left or bottom <= top:
            return
        screen_dc = user32.GetDC(None)
        try:
            self._info.hdcDst = screen_dc
            if not self._presented:
                # first upload initialises the whole layered surface
                self._info.prcDirty = None
                ok = user32.UpdateLayeredWindowIndirect(self.hwnd, ctypes.byref(self._info))
                if not ok:
                    raise ctypes.WinError(ctypes.get_last_error())
                self._presented = True
            else:
                rect = wintypes.RECT(left, top, right, bottom)
                self._info.prcDirty = ctypes.pointer(rect)
                ok = user32.UpdateLayeredWindowIndirect(self.hwnd, ctypes.byref(self._info))
                if not ok:
                    raise ctypes.WinError(ctypes.get_last_error())
        finally:
            user32.ReleaseDC(None, screen_dc)
        if not self._shown:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self._shown = True

    def hide(self) -> None:
        if self.hwnd and not self._destroyed and self._shown:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self._shown = False

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        self.canvas = None
        try:
            if self.hwnd:
                user32.DestroyWindow(self.hwnd)
                self.hwnd = None
        finally:
            if self._memdc:
                gdi32.DeleteDC(self._memdc)
                self._memdc = None
            if self._dib:
                gdi32.DeleteObject(self._dib)
                self._dib = None


class HitWindow:
    """Invisible, non-activating window that sits on the sleeping cat.

    It is a layered popup WITHOUT WS_EX_TRANSPARENT, drawn at alpha 1/255
    (invisible in practice; alpha 0 would be skipped by layered hit-testing),
    so it is hit-testable: a mouse press on the
    cat lands on this window instead of the game/desktop underneath.  Because
    it has WS_EX_NOACTIVATE and is shown with SW_SHOWNOACTIVATE, that click
    never changes the foreground window - the game keeps focus, and the host
    can read the drag by polling the button + cursor position (no hooks).

    Normally the window is WS_EX_TRANSPARENT (clicks pass through to whatever
    is underneath, e.g. the game). Only while the pointer hovers on the cat
    (or a drag is in progress) does the host call set_capture(True) so the
    press lands here instead of the game/desktop.

    Left-button messages on this window drive the drag directly (on_press /
    on_release) instead of relying on GetAsyncKeyState: when the game runs
    elevated (e.g. launchers started as administrator), UIPI makes
    GetAsyncKeyState return 0 for a normal-privilege process, but clicks on
    our own window are always delivered.  Capture is taken for the press so
    the matching release arrives even when the pointer leaves the cat."""

    def __init__(self, on_close=None, on_press=None, on_release=None):
        self._on_close = on_close
        self._on_press = on_press
        self._on_release = on_release
        self.down = False
        self._shown = False
        self._destroyed = False
        self.hwnd = None

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc_ref = WNDPROC(self._wndproc)
        _register_class(hinst, self._wndproc_ref, _HIT_CLASS)
        ex_style = WS_EX_LAYERED | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style, _HIT_CLASS, "CatCursorSmooth", WS_POPUP,
            -32000, -32000, 8, 8, None, None, hinst, None,
        )
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        self.hwnd = hwnd
        self._capture = False
        # alpha 1/255 keeps the window invisible while still hit-testable
        user32.SetLayeredWindowAttributes(hwnd, 0, 1, LWA_ALPHA)
        self.set_capture(False)

    def set_capture(self, on: bool) -> None:
        """True: swallow clicks on this window; False: let them pass through."""
        if self._destroyed or not self.hwnd or on == self._capture:
            return
        style = int(user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE))
        if on:
            style &= ~WS_EX_TRANSPARENT
        else:
            style |= WS_EX_TRANSPARENT
        user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, style)
        self._capture = bool(on)

    def _fire(self, cb) -> None:
        if cb is not None:
            try:
                cb()
            except Exception:
                pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_CLOSE:
            self._fire(self._on_close)
            return 0
        if msg == WM_LBUTTONDOWN:
            self.down = True
            user32.SetCapture(hwnd)
            self._fire(self._on_press)
            return 0
        if msg == WM_LBUTTONUP:
            was_down = self.down
            self.down = False
            user32.ReleaseCapture()
            if was_down:
                self._fire(self._on_release)
            return 0
        if msg == WM_CAPTURECHANGED:
            if self.down:
                self.down = False
                self._fire(self._on_release)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def show_at(self, left: int, top: int, width: int, height: int) -> None:
        if self._destroyed or not self.hwnd:
            return
        user32.SetWindowPos(self.hwnd, wintypes.HWND(HWND_TOPMOST), int(left), int(top),
                            max(1, int(width)), max(1, int(height)),
                            SWP_NOACTIVATE | SWP_NOZORDER)
        if not self._shown:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
            self._shown = True

    def hide(self) -> None:
        if self.hwnd and not self._destroyed and self._shown:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self._shown = False

    def destroy(self) -> None:
        if self._destroyed:
            return
        self._destroyed = True
        try:
            if self.hwnd:
                user32.DestroyWindow(self.hwnd)
                self.hwnd = None
        except Exception:
            pass
