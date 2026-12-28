"""CatCursor Smooth — original CatCursor artwork on a velocity-limited chase controller.

Runs the verbatim cat.js / yarn.js from SpaceX-Vision/CatCursor v1.1.0 on V8
(Node) with a Canvas 2D -> QPainter bridge: no WebView2 / Chromium overhead,
100% original appearance, smooth constant-speed pointer following.
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
import winreg
from ctypes import wintypes
from pathlib import Path

os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "0")

from PyQt6.QtCore import Qt, QRect, QRectF, QTimer
from PyQt6.QtGui import QAction, QActionGroup, QBrush, QColor, QIcon, QImage, QPainter, QPixmap, QRegion
from PyQt6.QtWidgets import QApplication, QColorDialog, QMenu, QSystemTrayIcon, QWidget

# Must run before importing win32_cursor / overlay names below: it patches
# them to use the full virtual desktop (multi-monitor) coordinate space.
from multimonitor_patch import VIRTUAL_DESKTOP  # noqa: E402

from win32_cursor import (  # noqa: E402
    MouseHook, begin_high_res_timer, enable_dpi_awareness, end_high_res_timer,
    get_cursor_pos, is_button_down, kernel32, restore_system_cursors,
    run_watchdog, start_watchdog, user32,
)
from engine import CatEngine  # noqa: E402
from overlay import HitWindow, ScreenOverlay  # noqa: E402
from game_detect import game_active  # noqa: E402

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
DATA = Path(os.environ.get("CATSMOOTH_DATA") or (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "CatCursorSmooth"))
SETTINGS = DATA / "settings.json"
ICON = ROOT / "app.ico"

APP_NAME = "丝滑猫猫光标"
APP_VERSION = "2.9.1228"

# Auto-start lives in the per-user Run key (no admin rights required).
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "CatCursorSmooth"


def startup_command() -> str:
    """Command Windows runs at logon: the packaged exe, or pythonw + host.py in dev."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    exe = Path(sys.executable).resolve()
    pyw = exe.with_name("pythonw.exe")
    interp = pyw if pyw.exists() else exe
    return f'"{interp}" "{Path(__file__).resolve()}"'


def _run_value_name() -> str:
    # Tests point this at a throwaway value so they never touch the real entry.
    return os.environ.get("CATSMOOTH_RUN_NAME", RUN_NAME)


def startup_value(name: str | None = None) -> str | None:
    """Raw Run-key value for this app, or None when auto-start is off."""
    name = name or _run_value_name()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, name)
            value = str(value).strip()
            return value or None
    except OSError:
        return None


def startup_enabled(name: str | None = None) -> bool:
    return startup_value(name) is not None


def set_startup(enabled: bool, name: str | None = None) -> bool:
    """Turn the Run-key entry on (writing the current command) or off."""
    name = name or _run_value_name()
    try:
        if enabled:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, startup_command())
        else:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False


def sync_startup_path() -> None:
    """If auto-start is on but points at an older location, refresh it."""
    old = startup_value()
    if old is not None and old != startup_command():
        set_startup(True)

# Coat palettes registered in coats.js on top of the official CatRig.COATS table.
COATS = (
    ("黑猫", "black"),
    ("橘猫", "orange"),
    ("狸花猫", "tabby"),
    ("美短银虎斑", "silver"),
    ("英短蓝猫", "blue"),
    ("白猫", "white"),
    ("暹罗猫", "siamese"),
    ("金渐层", "golden"),
)
COAT_LABELS = {key: label for label, key in COATS}

# Chase-feel presets registered in smooth.js (key -> tray label).
PRESETS = (
    ("匀速丝滑", "smooth"),
    ("柔顺跟手", "balanced"),
    ("原版扑跃", "original"),
    ("悠闲漫步", "leisurely"),
    ("树懒散步", "lazy"),
)
PRESET_LABELS = {key: label for label, key in PRESETS}

# Game mode (auto-triggered when a fullscreen game owns the foreground):
#   off  - never changes anything (default)
#   hide - 猫猫神隐: the cat overlay and the red-dot cursor get out of the way
#   nap  - 猫猫睡大觉: the cat runs to a spot, sleeps there and can be dragged
GAME_MODES = (
    ("关闭", "off"),
    ("猫猫神隐", "hide"),
    ("猫猫睡大觉", "nap"),
)
GAME_LABELS = {key: label for label, key in GAME_MODES}

# Laser-pointer (the dot the cat chases) colours, stored as "#rrggbb".
DOT_COLORS = (
    ("红色（原版）", "#ff0000"),
    ("橙色", "#ff8a00"),
    ("黄色", "#ffd400"),
    ("翠绿", "#00d26a"),
    ("青色", "#00d5ff"),
    ("蓝色", "#2f6bff"),
    ("紫色", "#9b4dff"),
    ("粉色", "#ff4fa3"),
)
DOT_COLOR_LABELS = {key: label for label, key in DOT_COLORS}
DEFAULT_DOT_COLOR = "#ff0000"


def parse_dot_color(value) -> str | None:
    """Return a normalised '#rrggbb' string, or None when invalid."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    if len(value) == 7 and value[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in value[1:]):
        return value.lower()
    return None


enable_dpi_awareness()

# --- Official red-dot laser cursor (port of Windows/Laser.cs) ---

class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = wintypes.BOOL
user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
user32.CreateIconIndirect.restype = wintypes.HICON
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
user32.GetSystemMetrics.restype = ctypes.c_int
gdi32 = ctypes.windll.gdi32
gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint,
                               ctypes.c_uint, ctypes.c_void_p]
gdi32.CreateBitmap.restype = wintypes.HBITMAP
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL

LASER_IDS = (32512, 32513, 32514, 32515, 32516, 32642, 32643, 32644,
             32645, 32646, 32648, 32649, 32650, 32651)
SIDE = 500  # Small click-through overlay that follows the pointer (official design).
FPS_CHOICES = (60, 90, 120, 144, 240)

user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
SWP_NOSIZE, SWP_NOZORDER, SWP_NOACTIVATE = 0x0001, 0x0004, 0x0010


def qimage_to_hicon(img: QImage) -> int:
    img = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = img.width(), img.height()
    bits = ctypes.string_at(int(img.constBits()), w * h * 4)
    stride = ((w + 31) // 32) * 4
    and_mask = bytearray(stride * h)
    for y in range(h):
        for x in range(w):
            if bits[(y * w + x) * 4 + 3] < 8:
                and_mask[y * stride + x // 8] |= 0x80 >> (x % 8)
    and_bytes = (ctypes.c_ubyte * len(and_mask)).from_buffer_copy(and_mask)
    xor_bytes = (ctypes.c_ubyte * len(bits)).from_buffer_copy(bits)
    hbm_mask = gdi32.CreateBitmap(w, h, 1, 1, and_bytes)
    hbm_color = gdi32.CreateBitmap(w, h, 32, 1, xor_bytes)
    info = ICONINFO(True, w // 2, h // 2, hbm_mask, hbm_color)
    return int(user32.CreateIconIndirect(ctypes.byref(info)))


def laser_image(size: int, hidden: bool = False, color: str = DEFAULT_DOT_COLOR) -> QImage:
    """Render the laser-dot cursor bitmap: soft glowing halo, white ring,
    coloured core and a tiny white highlight.  `color` is any "#rrggbb"."""
    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    if hidden:
        return img
    core = QColor(parse_dot_color(color) or DEFAULT_DOT_COLOR)
    glow = QColor(core.red(), core.green(), core.blue(), 30)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.translate(size / 2 + 0.5, size / 2 + 0.5)
    p.scale(size / 32.0, size / 32.0)
    p.setPen(Qt.PenStyle.NoPen)
    for r in range(12, 5, -1):
        p.setBrush(QBrush(glow))
        p.drawEllipse(QRectF(-r, -r, 2 * r, 2 * r))
    p.setBrush(QBrush(QColor("white")))
    p.drawEllipse(QRectF(-5, -5, 10, 10))
    p.setBrush(QBrush(core))
    p.drawEllipse(QRectF(-3.5, -3.5, 7, 7))
    p.setBrush(QBrush(QColor("white")))
    p.drawEllipse(QRectF(-1, -1, 2, 2))
    p.end()
    return img


def apply_laser_cursor(hidden: bool = False, color: str = DEFAULT_DOT_COLOR) -> bool:
    size = max(32, int(user32.GetSystemMetrics(13)))
    img = laser_image(size, hidden, color)
    icon = qimage_to_hicon(img)
    if not icon:
        return False
    try:
        info = ICONINFO()
        if not user32.GetIconInfo(icon, ctypes.byref(info)):
            return False
        try:
            info.fIcon = False
            info.xHotspot = info.yHotspot = size // 2
            for cid in LASER_IDS:
                cur = user32.CreateIconIndirect(ctypes.byref(info))
                if not cur or not user32.SetSystemCursor(cur, cid):
                    return False
            return True
        finally:
            gdi32.DeleteObject(info.hbmMask)
            gdi32.DeleteObject(info.hbmColor)
    finally:
        user32.DestroyIcon(icon)


# --- Main window ---

class SmoothCat(QWidget):
    def __init__(self, no_hide: bool = False, preset: str | None = None, probe: bool = False):
        super().__init__()
        self.no_hide = no_hide or probe
        self.probe = probe
        self.prefs = self.load_settings()
        sync_startup_path()  # kept here so a moved install still boots the right exe
        if preset:
            self.prefs["preset"] = preset
        self.coat = self.prefs["coat"]
        self.size = self.prefs["size"]
        self.preset = self.prefs["preset"]
        self.fps = self.prefs["fps"]
        self.game_mode = self.prefs["game_mode"]
        self.dot_color = self.prefs["dot_color"]
        self.cursor_color: str | None = None  # colour the live cursor icon was drawn with
        self.game_kind: str | None = None      # currently applied: None / "hide" / "nap"
        self.nap_running = False               # nap: cat is still running to the spot (full fps)
        self._game_hits = 0                    # consecutive fullscreen detections
        self.cat_dragging = False              # dragging the sleeping cat (nap mode)
        self._hit_down = False                 # left button held on the cat's hit window
        self._hit_latch = False                # a hit-window press happened since last frame
        self._grab_off = (0.0, 0.0)
        self._nap_off = (0.0, 0.0)             # offset already sent to the worker
        self._drag_base = (0.0, 0.0)           # cat's anchor without the drag offset
        self._cat_pos: tuple[float, float] | None = None
        self._nap_dragged = False
        self.hit_window = None                 # click catcher over the sleeping cat
        try:
            env_fps = int(os.environ.get("CATSMOOTH_FPS", ""))
            if env_fps in FPS_CHOICES:
                self.fps = env_fps
        except ValueError:
            pass
        self._period = 1.0 / float(self.fps)
        self._next = time.perf_counter()
        self.paused = False
        self.closing = False
        self.cursor_active = False
        self.cursor_hidden = False
        self.ready = True
        self.drawn = False
        self.bounds = None
        # Previous frame's drawn regions: the cat footprint and, separately, the
        # yarn ball layer (the ball is thrown across the whole desktop, so it
        # can be far outside the cat's box and must be cleared/committed on its own).
        self.prev_cat: tuple[int, int, int, int] | None = None
        self.prev_yarn: tuple[int, int, int, int] | None = None
        self.previous = None
        self.origin = None
        self.dragging = False
        self.pending: list[tuple] = []
        self.layer: QImage | None = None
        self.hook = MouseHook()
        screen = VIRTUAL_DESKTOP
        self.engine = CatEngine(screen.width(), screen.height(), on_status=self.on_status)
        self.engine.set_preset(self.preset)

        # Stationary full-screen layered window: it never moves, so Windows can
        # never show an old bitmap at a new window position. Only the dirty
        # rectangle (previous + current cat footprint) is uploaded each frame.
        self.overlay = ScreenOverlay(screen.width(), screen.height(), on_close=self._request_close)

        self.tray = QSystemTrayIcon(QIcon(str(ICON)) if ICON.exists() else QIcon(), self)
        self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION}")
        self.tray.activated.connect(self.on_tray_activated)
        self.tray.setContextMenu(self.build_menu())

        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)  # default CoarseTimer adds 5% slack
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.frame)
        self.timer.start(0)

        # Fullscreen-game watcher: 400 ms poll, two consecutive hits to enter.
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(300)
        self.watch_timer.timeout.connect(self._watch_games)
        self.watch_timer.start()

        if probe:
            self.probe_step = 0
            self.probe_x = 700
            self.probe_timer = QTimer(self)
            self.probe_timer.setInterval(8)
            self.probe_timer.timeout.connect(self.probe_tick)
            QTimer.singleShot(700, self.probe_timer.start)

    def load_settings(self) -> dict:
        defaults = {"coat": "black", "size": 78, "preset": "smooth", "fps": 120,
                    "game_mode": "off", "nap_x": None, "nap_y": None,
                    "dot_color": DEFAULT_DOT_COLOR}
        try:
            data = json.loads(SETTINGS.read_text(encoding="utf-8"))
            if data.get("coat") in COAT_LABELS:
                defaults["coat"] = data["coat"]
            if data.get("size") in (55, 78, 116):
                defaults["size"] = data["size"]
            if data.get("preset") in PRESET_LABELS:
                defaults["preset"] = data["preset"]
            if data.get("fps") in FPS_CHOICES:
                defaults["fps"] = int(data["fps"])
            if data.get("game_mode") in GAME_LABELS:
                defaults["game_mode"] = data["game_mode"]
            color = parse_dot_color(data.get("dot_color"))
            if color:
                defaults["dot_color"] = color
            for key in ("nap_x", "nap_y"):
                val = data.get(key)
                if isinstance(val, (int, float)) and val == val and abs(val) < 1e6:
                    defaults[key] = int(val)
        except Exception:
            pass
        return defaults

    def save_settings(self) -> None:
        DATA.mkdir(parents=True, exist_ok=True)
        SETTINGS.write_text(json.dumps(self.prefs, ensure_ascii=False, indent=2), encoding="utf-8")

    def build_menu(self) -> QMenu:
        menu = QMenu()
        header = menu.addAction(f"{APP_NAME} v{APP_VERSION}")
        header.setEnabled(False)
        menu.addSeparator()
        coat_menu = menu.addMenu("猫猫品种")
        coat_group = QActionGroup(coat_menu)
        for label, coat in COATS:
            act = QAction(label, coat_menu, checkable=True, checked=self.coat == coat)
            act.triggered.connect(lambda _=False, c=coat: self.set_coat(c))
            coat_group.addAction(act)
            coat_menu.addAction(act)
        menu.addSeparator()
        size_group = QActionGroup(menu)
        for label, size in (("小", 55), ("中", 78), ("大", 116)):
            act = QAction(label, menu, checkable=True, checked=self.size == size)
            act.triggered.connect(lambda _=False, s=size: self.set_size(s))
            size_group.addAction(act)
            menu.addAction(act)
        menu.addSeparator()
        preset_group = QActionGroup(menu)
        for label, key in PRESETS:
            act = QAction(label, menu, checkable=True, checked=self.preset == key)
            act.triggered.connect(lambda _=False, p=key: self.set_preset(p))
            preset_group.addAction(act)
            menu.addAction(act)
        menu.addSeparator()
        fps_menu = menu.addMenu("帧率")
        fps_group = QActionGroup(fps_menu)
        for fps in FPS_CHOICES:
            act = QAction(f"{fps} 帧", fps_menu, checkable=True, checked=self.fps == fps)
            act.triggered.connect(lambda _=False, f=fps: self.set_fps(f))
            fps_group.addAction(act)
            fps_menu.addAction(act)
        menu.addSeparator()
        dot_menu = menu.addMenu("激光点颜色")
        dot_group = QActionGroup(dot_menu)
        for label, color in DOT_COLORS:
            act = QAction(label, dot_menu, checkable=True, checked=self.dot_color == color)
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(color))
            act.setIcon(QIcon(swatch))
            act.triggered.connect(lambda _=False, c=color: self.set_dot_color(c))
            dot_group.addAction(act)
            dot_menu.addAction(act)
        dot_menu.addSeparator()
        is_custom = self.dot_color not in DOT_COLOR_LABELS
        custom = QAction("自定义颜色…", dot_menu)
        if is_custom:
            swatch = QPixmap(14, 14)
            swatch.fill(QColor(self.dot_color))
            custom.setIcon(QIcon(swatch))
            custom.setText(f"自定义颜色…（当前 {self.dot_color}）")
        custom.triggered.connect(self.choose_dot_color)
        dot_menu.addAction(custom)
        menu.addSeparator()
        game_menu = menu.addMenu("游戏模式")
        game_group = QActionGroup(game_menu)
        for label, key in GAME_MODES:
            act = QAction(label, game_menu, checkable=True, checked=self.game_mode == key)
            act.triggered.connect(lambda _=False, k=key: self.set_game_mode(k))
            game_group.addAction(act)
            game_menu.addAction(act)
        menu.addSeparator()
        self.startup_action = QAction("开机自启", menu, checkable=True, checked=startup_enabled())
        self.startup_action.triggered.connect(self.set_autostart)
        menu.addAction(self.startup_action)
        menu.addSeparator()
        self.pause_action = QAction("暂停/恢复", menu)
        self.pause_action.triggered.connect(self.toggle_pause)
        menu.addAction(self.pause_action)
        menu.addAction("恢复系统指针", self.restore_cursor)
        menu.addAction("退出", self.close)
        return menu

    def refresh_menu(self) -> None:
        self.tray.setContextMenu(self.build_menu())

    def on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.toggle_pause()

    def set_coat(self, coat: str) -> None:
        self.coat = coat
        self.prefs["coat"] = coat
        self.save_settings()
        self.previous = None
        self.refresh_menu()
        self.tray.showMessage(APP_NAME, "已换装「" + COAT_LABELS.get(coat, coat) + "」", msecs=1500)

    def set_size(self, size: int) -> None:
        self.size = size
        self.prefs["size"] = size
        self.save_settings()
        self.previous = None
        self.refresh_menu()

    def set_preset(self, preset: str) -> None:
        self.preset = preset
        self.prefs["preset"] = preset
        self.save_settings()
        self.engine.set_preset(preset)
        self.tray.showMessage(APP_NAME, "已切换为「" + PRESET_LABELS.get(preset, preset) + "」", msecs=1500)
        self.refresh_menu()

    def set_fps(self, fps: int) -> None:
        self.fps = int(fps)
        self.prefs["fps"] = self.fps
        self._period = 1.0 / float(self.fps)
        self._next = time.perf_counter()
        self.save_settings()
        self.tray.showMessage(APP_NAME, f"帧率目标已设为 {self.fps} 帧/秒", msecs=1500)
        self.refresh_menu()

    def set_dot_color(self, color: str) -> None:
        color = parse_dot_color(color) or DEFAULT_DOT_COLOR
        self.dot_color = color
        self.prefs["dot_color"] = color
        self.save_settings()
        self.apply_cursor()   # repaints the live cursor icon if it is showing
        self.refresh_menu()

    def choose_dot_color(self) -> None:
        color = QColorDialog.getColor(QColor(self.dot_color), None, "选择激光点颜色")
        if color.isValid():
            self.set_dot_color(color.name())

    def set_autostart(self, checked: bool) -> None:
        if set_startup(bool(checked)):
            self.tray.showMessage(APP_NAME, "已开启开机自启" if checked else "已关闭开机自启", msecs=1500)
        else:
            self.tray.showMessage(APP_NAME, "开机自启设置失败（注册表不可写）", msecs=2000)
        self.refresh_menu()

    # --- Game mode -------------------------------------------------------

    def set_game_mode(self, mode: str) -> None:
        if mode not in GAME_LABELS:
            mode = "off"
        self.game_mode = mode
        self.prefs["game_mode"] = mode
        self.save_settings()
        self.refresh_menu()
        self.tray.showMessage(
            APP_NAME,
            "游戏模式已关闭" if mode == "off" else "游戏模式：" + GAME_LABELS[mode],
            msecs=1500)
        self._watch_games()

    def _set_game_tooltip(self, in_game: bool) -> None:
        if in_game:
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} · 游戏模式 · "
                                 + GAME_LABELS.get(self.game_kind or "", ""))
        else:
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} · " + self.preset)

    def _watch_games(self) -> None:
        """400 ms poll: enter game mode while a fullscreen game is in front,
        leave as soon as it is gone (or the mode is switched off / paused)."""
        if self.closing or self.probe:
            return
        want: str | None = self.game_kind
        if self.game_mode == "off" or self.paused:
            self._game_hits = 0
            want = None
        elif game_active(self_pid=os.getpid()):
            self._game_hits += 1
            if self.game_kind is None:
                if self._game_hits >= 2:          # ~0.6 s of steady game foreground
                    want = self.game_mode
            else:
                want = self.game_mode             # stays in mode, follows setting changes
        else:
            self._game_hits = 0
            want = None
        if want != self.game_kind:
            if self.game_kind is not None:
                self._leave_game_mode()
            if want is not None:
                self._enter_game_mode(want)

    def _enter_game_mode(self, kind: str) -> None:
        self.game_kind = kind
        self.dragging = False
        self.origin = None
        self.previous = None
        self.pending.clear()
        self.restore_cursor()          # the game gets the normal system pointer back
        try:
            self.hook.stop()           # no low-level hook overhead while gaming
        except Exception:
            pass
        if kind == "hide":
            try:
                self.engine.stop_cat()
            except Exception as exc:
                self.log_error("game-hide", exc)
            self.overlay.hide()
            self.timer.stop()
        else:
            self.cat_dragging = False
            self._hit_down = False
            self._hit_latch = False
            self._cat_pos = None
            self._nap_dragged = False
            self._nap_off = (0.0, 0.0)
            # keep the normal frame rate while the cat runs over; the worker's
            # "napstay" status drops it to the 30 fps sleep cadence on arrival
            self.nap_running = True
            self._next = time.perf_counter()
            try:
                self.engine.start_nap(*self._nap_spot())
            except Exception as exc:
                self.recover_engine(exc)
            self.timer.start(0)
        self._set_game_tooltip(True)

    def _leave_game_mode(self) -> None:
        kind = self.game_kind
        if kind is None:
            return
        self.game_kind = None
        self.nap_running = False
        self.cat_dragging = False
        self._hit_down = False
        self._hit_latch = False
        self.dragging = False
        self.origin = None
        self.previous = None
        # Keep prev_cat / prev_yarn: the overlay canvas still holds the sleeping
        # cat's pixels (or the last frame from before "hide"). The next frame
        # clears that footprint and commits the wipe; dropping it here leaves a
        # ghost at the nap spot until the pointer happens to move across it.
        if kind == "nap":
            if self.hit_window is not None:
                self.hit_window.hide()
            if self._nap_dragged:
                bx, by = self._drag_base
                ox, oy = self._nap_off
                self._remember_nap((bx + ox, by + oy))
            self._nap_dragged = False
            self._nap_off = (0.0, 0.0)
            try:
                self.engine.end_nap()
            except Exception as exc:
                self.recover_engine(exc)
        self.drawn = True
        self._next = time.perf_counter()
        self._set_game_tooltip(False)
        if not self.paused and not self.closing:
            self.timer.start(0)
            self.apply_cursor()

    def _nap_spot(self) -> tuple[float, float]:
        """Where the cat runs to sleep: last dragged spot, else bottom-right."""
        w, h = self.overlay.width, self.overlay.height
        x, y = self.prefs.get("nap_x"), self.prefs.get("nap_y")
        if not isinstance(x, int) or not isinstance(y, int):
            x, y = w - 120, h - 100
        return self._clamp_nap(float(x), float(y))

    def _clamp_nap(self, x: float, y: float) -> tuple[float, float]:
        """Keep the whole sleeping cat on screen (body spans ~±30 px around the
        ground anchor at the 0.78 default scale)."""
        k = self.size / 78.0
        w, h = self.overlay.width, self.overlay.height
        return (max(32 * k, min(w - 32 * k, x)), max(40 * k, min(h - 14 * k, y)))

    def _remember_nap(self, pos: tuple[float, float]) -> None:
        self.prefs["nap_x"] = int(round(pos[0]))
        self.prefs["nap_y"] = int(round(pos[1]))
        self.save_settings()

    def _hit_box(self, pos: tuple[float, float]) -> tuple[float, float, float, float]:
        """Box (left, top, w, h) of the sleeping cat around its ground anchor.

        Measured from the rendered sleep pose at the 0.78 default scale: the
        body spans x -30..29, y -37..12, padded to 80 x 68.
        """
        k = self.size / 78.0
        return (pos[0] - 40.0 * k, pos[1] - 46.0 * k, 80.0 * k, 68.0 * k)

    def _over_cat(self, pt: tuple[int, int], pos: tuple[float, float]) -> bool:
        """True when the pointer is on the sleeping cat."""
        x0, y0, w, h = self._hit_box(pos)
        return x0 <= pt[0] <= x0 + w and y0 <= pt[1] <= y0 + h

    def _place_hit_window(self) -> None:
        """Keep the invisible click catcher on the sleeping cat (nap mode only)."""
        if self._cat_pos is None:
            return
        try:
            if self.hit_window is None:
                self.hit_window = HitWindow(on_press=self._on_cat_press,
                                            on_release=self._on_cat_release)
            x, y, w, h = self._hit_box(self._cat_pos)
            self.hit_window.show_at(x, y, w, h)
        except Exception as exc:
            self.log_error("hit-window", exc)
            self.hit_window = None

    def _on_cat_press(self) -> None:
        self._hit_down = True
        self._hit_latch = True

    def _on_cat_release(self) -> None:
        self._hit_down = False

    def _nap_pointer_step(self) -> tuple[int, int]:
        """Nap mode owns the pointer for the game; only a press on the sleeping
        cat grabs it and drags it. The drag offset is tracked here (absolute,
        not derived from the pipelined frame position) so the cat lands exactly
        under the pointer without oscillating around it.

        Button state comes from two sources: clicks delivered to the cat's
        own hit window (always works, even when the foreground game runs
        elevated and UIPI makes GetAsyncKeyState return 0) plus the global
        poll (covers a press that raced the hit window's capture arming)."""
        now = get_cursor_pos()
        down = is_button_down(1) or self._hit_down or self._hit_latch
        self._hit_latch = False
        pos = self._cat_pos
        over = pos is not None and self._over_cat(now, pos)
        if self.hit_window is not None:
            # only swallow clicks while the pointer is on the cat (or dragging)
            self.hit_window.set_capture(over or self.cat_dragging)
        if not self.cat_dragging:
            if down and pos is not None and self._over_cat(now, pos):
                self.cat_dragging = True
                self._nap_dragged = True
                ox, oy = self._nap_off
                self._drag_base = (pos[0] - ox, pos[1] - oy)
                self._grab_off = (now[0] - pos[0], now[1] - pos[1])
                self.engine.queue_command("napgrab")
            return now
        if not down:
            self.cat_dragging = False
            self.engine.queue_command("naprelease")
            bx, by = self._drag_base
            ox, oy = self._nap_off
            self._remember_nap((bx + ox, by + oy))
            return now
        tx, ty = self._clamp_nap(now[0] - self._grab_off[0], now[1] - self._grab_off[1])
        bx, by = self._drag_base
        want_x, want_y = tx - bx, ty - by
        ox, oy = self._nap_off
        dx, dy = want_x - ox, want_y - oy
        if abs(dx) > 0.01 or abs(dy) > 0.01:
            self._nap_off = (want_x, want_y)
            self.engine.queue_command("napmove %.2f %.2f" % (dx, dy))
        return now

    def apply_cursor(self) -> None:
        if self.no_hide or self.paused or not self.drawn or self.closing or self.game_kind:
            return
        hidden = bool(self.dragging)  # official: the laser dot hides while carrying the yarn
        color = self.dot_color
        if not self.cursor_active:
            if apply_laser_cursor(hidden, color):
                self.cursor_active = True
                self.cursor_hidden = hidden
                self.cursor_color = color
                start_watchdog(os.getpid())
        elif self.cursor_hidden != hidden or self.cursor_color != color:
            if apply_laser_cursor(hidden, color):
                self.cursor_hidden = hidden
                self.cursor_color = color

    def restore_cursor(self) -> None:
        if self.cursor_active:
            restore_system_cursors()
            self.cursor_active = False
            self.cursor_hidden = False
            self.cursor_color = None

    def toggle_pause(self) -> None:
        if not self.paused and self.game_kind is not None:
            self._leave_game_mode()
        if self.paused:
            self.paused = False
            self._game_hits = 0
            self._next = time.perf_counter()
            # overlay reappears automatically on the next commit()
            self.hook.start()
            self.apply_cursor()
            self.timer.start(0)
        else:
            self.paused = True
            self.dragging = False
            self.origin = self.previous = None
            self.restore_cursor()
            self.hook.stop()
            self.engine.stop_cat()
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} · 已暂停")
            self.overlay.hide()
        self.refresh_menu()

    def on_status(self, message: str) -> None:
        if message == "drawn":
            self.drawn = True
            self.apply_cursor()
        elif message == "napstay":
            self.nap_running = False
        elif message.startswith("fps "):
            suffix = ("游戏模式 · " + GAME_LABELS.get(self.game_kind, "")) if self.game_kind else self.preset
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} · " + message + " · " + suffix)
            path = os.environ.get("CATSMOOTH_STATS")
            if path:
                try:
                    with open(path, "a", encoding="utf-8") as f:
                        f.write(json.dumps({"t": round(time.time(), 3), "kind": "fps", "fps": message,
                                            "target": self.fps}) + "\n")
                except Exception:
                    pass
        else:
            print("Cat status:", message, file=sys.stderr)

    def _request_close(self) -> None:
        """Called from the overlay's WndProc on WM_CLOSE (e.g. taskkill / close)."""
        QTimer.singleShot(0, self.close)

    def _frame_rect(self, cat_xy: tuple[float, float]) -> tuple[int, int, int, int] | None:
        """Cat footprint on the fixed full-screen canvas (SIDE x SIDE, clipped)."""
        x, y = int(cat_xy[0]), int(cat_xy[1])
        x0, y0 = x - SIDE // 2, y - SIDE // 2
        x1, y1 = x0 + SIDE, y0 + SIDE
        w, h = self.overlay.width, self.overlay.height
        r = (max(0, x0), max(0, y0), min(w, x1), min(h, y1))
        if r[2] <= r[0] or r[3] <= r[1]:
            return None
        return r

    def _yarn_rect(self, yr) -> tuple[int, int, int, int] | None:
        """Yarn ball layer footprint (screen bbox reported by the worker, clipped)."""
        if not yr:
            return None
        w, h = self.overlay.width, self.overlay.height
        r = (max(0, int(yr[0])), max(0, int(yr[1])), min(w, int(yr[2])), min(h, int(yr[3])))
        if r[2] <= r[0] or r[3] <= r[1]:
            return None
        return r

    @staticmethod
    def _union(a, b):
        if a is None:
            return b
        if b is None:
            return a
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))

    @staticmethod
    def _contains(a, b) -> bool:
        """True if rect a fully covers rect b."""
        return (a is not None and b is not None and a[0] <= b[0] and a[1] <= b[1]
                and a[2] >= b[2] and a[3] >= b[3])

    def send(self, point: tuple[int, int], action: str = "", dx: int = 0, dy: int = 0) -> None:
        # Always feed the engine SCREEN coordinates. The overlay window follows the
        # cat, but the cat must chase across the whole desktop, not sit on a
        # pointer that looks stationary in window-local space.
        self.previous = point
        self.pending.append((float(point[0]), float(point[1]), self.coat, self.size / 100.0, action, dx, dy))

    def _composite(self, px: float, py: float, cmds: list, now: tuple[int, int]):
        """Replay one worker frame onto the fixed full-screen canvas.

        Clears the previous cat / yarn footprint, draws the new frame clipped
        to the current footprint and returns the dirty rectangles to upload.
        prev_cat / prev_yarn must survive game-mode switches and pauses: the
        overlay bitmap keeps its pixels while hidden or napping, so the first
        frame afterwards has to clear that footprint and commit the clearing.
        """
        prev_cat, prev_yarn = self.prev_cat, self.prev_yarn
        cur_cat = self._frame_rect((px, py))
        cur_yarn = self._yarn_rect(self.engine.last_yarn_rect)
        if prev_cat is None and prev_yarn is None and cur_cat is None and cur_yarn is None:
            return None
        region = None
        for rect in (cur_cat, cur_yarn):
            if rect is not None:
                qr = QRect(rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1])
                region = QRegion(qr) if region is None else region.united(QRegion(qr))
        p = QPainter(self.overlay.canvas)
        ok = True
        try:
            if prev_cat is not None or prev_yarn is not None:
                # CompositionMode_Source with transparent writes zeros
                # (plain SourceOver would leave old pixels untouched).
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
                for rect in (prev_cat, prev_yarn):
                    if rect is not None:
                        p.fillRect(rect[0], rect[1], rect[2] - rect[0],
                                   rect[3] - rect[1], QColor(0, 0, 0, 0))
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            if region is not None:
                p.setClipRegion(region)
                t_before_draw = time.perf_counter()
                self.engine.draw_frame(p, cmds, offset=(0.0, 0.0))
                self._t_draw = (time.perf_counter() - t_before_draw) * 1000.0
            self._diag_tick(now)
        except Exception as exc:
            ok = self.recover_engine(exc)
        finally:
            p.end()
        if not ok:
            return None
        self.prev_cat, self.prev_yarn = cur_cat, cur_yarn
        cat_dirty = self._union(prev_cat, cur_cat)
        yarn_dirty = self._union(prev_yarn, cur_yarn)
        # One upload when the ball sits inside the cat's dirty box
        # (the common held / nearby case), two when it is far away.
        if self._contains(cat_dirty, yarn_dirty):
            return (cat_dirty,)
        if self._contains(yarn_dirty, cat_dirty):
            return (yarn_dirty,)
        return (cat_dirty, yarn_dirty)

    def frame(self) -> None:
        """One tick of the pipelined renderer.

        Frame k does three things:
          1. sample the pointer / drain the mouse hook into pending inputs;
          2. consume FRAME k-1 that the V8 worker computed meanwhile, replay it
             onto the overlay image and repaint (the expensive Qt half);
          3. queue request k (inputs + timestamp) so V8 computes it while we're
             idle / drawing next time.
        V8 and Qt therefore run concurrently: frame cost = max(V8, Qt), not sum.
        """
        if self.paused or self.closing or self.game_kind == "hide":
            return
        t_start = time.perf_counter()
        gap_ms = (t_start - getattr(self, "_prev_start", t_start)) * 1000.0
        self._prev_start = t_start
        try:
            if self.game_kind == "nap":
                # Game mode nap: the pointer belongs to the game, so the normal
                # chase input is skipped; only a drag on the sleeping cat is
                # picked up (the worker itself walks the cat to its nap spot).
                now = self._nap_pointer_step()
            else:
                if not self.hook._handle:
                    self.hook.start()
                events = list(self.hook.drain())
                self._last_events = len(events)
                now = get_cursor_pos()
                if self.origin is not None:
                    if not is_button_down(1):
                        self.release_ball(now)
                    elif not self.dragging and (now[0] - self.origin[0]) ** 2 + (now[1] - self.origin[1]) ** 2 >= 9:
                        self.dragging = True
                        self.apply_cursor()
                        self.send(now, "drag")
                # Coalesce consecutive move events: a 1000 Hz mouse fires dozens of
                # moves per frame, and the cat only cares where the pointer is NOW.
                # (Every extra input line costs a full JS pointerMove + pipe round.)
                moved = False
                last_move = None
                for kind, x, y, extra in events:
                    if kind == "move":
                        last_move = (x, y)
                        continue
                    if last_move is not None:
                        self.send(last_move, "")
                        moved = True
                        last_move = None
                    if kind == "left_down":
                        self.origin = (x, y)
                        self.send((x, y), "left")
                    elif kind == "left_up":
                        self.release_ball((x, y))
                    elif kind == "right_down":
                        self.send((x, y), "right")
                    elif kind == "middle_down":
                        self.send((x, y), "both")
                    elif kind == "wheel":
                        self.send((x, y), "scroll", 0, -extra)
                if last_move is not None:
                    self.send(last_move, "")
                    moved = True
                if not moved and now != self.previous:
                    self.send(now, "")

            # (2) consume the result of the previous tick
            t_after_sample = time.perf_counter()
            self._t_read = 0.0
            self._t_draw = 0.0
            cmds = None
            px = py = 0.0
            if self.engine.frame_pending:
                try:
                    t_before_read = time.perf_counter()
                    px, py, cmds = self.engine.read_frame()
                    self._cat_pos = (px, py)
                    if self.game_kind == "nap":
                        self._place_hit_window()
                    self._t_read = (time.perf_counter() - t_before_read) * 1000.0
                except Exception as exc:  # worker died, pipe broke, ...
                    self.recover_engine(exc)

            # (3) queue this frame's request BEFORE replaying: V8 computes it in
            # parallel with the Qt replay below, so the two never add up.
            if not self.paused and not self.closing and not self.engine.frame_pending:
                try:
                    self.engine.write_frame(time.perf_counter() * 1000.0, self.pending)
                except Exception as exc:
                    self.recover_engine(exc)
            self.pending.clear()

            # (4) replay the frame we just read straight onto the fixed full-screen
            # canvas in screen coordinates, then upload only the dirty rectangles.
            # The window never moves, so a stale bitmap can never appear at a
            # different position.  Two independent layers are tracked: the cat
            # footprint and the yarn ball box (the ball is thrown across the whole
            # desktop, far outside the cat's box).  Every pixel that is painted
            # must lie inside a rectangle that is clipped this frame and cleared
            # next frame, otherwise old ball pixels freeze on screen.
            if cmds is not None:
                commits = self._composite(px, py, cmds, now)
                if commits:
                    try:
                        t_before_present = time.perf_counter()
                        for dirty in commits:
                            if dirty is not None:
                                self.overlay.commit(dirty[0], dirty[1], dirty[2], dirty[3])
                        self._t_paint = (time.perf_counter() - t_before_present) * 1000.0
                        self._paint_count = getattr(self, "_paint_count", 0) + 1
                        self._paint_acc = getattr(self, "_paint_acc", 0.0) + self._t_paint
                    except Exception as exc:
                        self.log_error("present", exc)
            self._t_work_before_queue = (time.perf_counter() - t_after_sample) * 1000.0
            self._t_write = 0.0
        finally:
            self._work_ms = (time.perf_counter() - t_start) * 1000.0
            self._gap_ms = gap_ms
            self._schedule_next()
            _timing = os.environ.get("CATSMOOTH_TIMING")
            if _timing:
                try:
                    with open(_timing, "a", encoding="utf-8") as f:
                        f.write("%.4f %.2f %.2f %.2f %.2f %.2f %d %d %d\n" % (
                            time.time(), gap_ms, self._work_ms, getattr(self, "_t_read", 0.0),
                            getattr(self, "_t_draw", 0.0), getattr(self, "_t_paint", 0.0),
                            getattr(self, "_last_delay", -1), self._last_events,
                            getattr(self, "_paint_count", 0)))
                except Exception:
                    pass

    def _schedule_next(self) -> None:
        """Deadline-based frame pacing (keeps the average rate exact)."""
        if self.paused or self.closing:
            return
        now = time.perf_counter()
        # A napping cat only breathes: 30 fps is indistinguishable and leaves
        # the CPU to the game.  While it is still running to its spot (or
        # running it back to the pointer after the game releases it) keep the
        # full frame rate so the run looks smooth, and dragging the sleeper
        # also uses the chosen rate; "napstay" ends the run budget.
        per = self._period if (self.game_kind != "nap" or self.nap_running
                               or self.cat_dragging) \
            else max(self._period, 1.0 / 30.0)
        self._next += per
        # Always leave V8 a sliver of the interval to compute the queued frame;
        # starting the next tick immediately starves the worker and collapses
        # the pipeline back to sequential (V8 + Qt) speed.
        if self._next < now + 0.0025:
            self._next = now + 0.0025
        delay_ms = int((self._next - now) * 1000.0)
        self._last_delay = delay_ms
        self.timer.start(delay_ms if delay_ms > 0 else 1)

    def _diag_tick(self, now: tuple[int, int]) -> None:
        path = os.environ.get("CATSMOOTH_DIAG")
        if not path:
            return
        self._diag_n = getattr(self, "_diag_n", 0) + 1
        if self._diag_n % 6:
            return
        try:
            st = self.engine.state()
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps({
                    "t": round(time.time(), 3), "cursor": list(now),
                    "gait": st.get("gait"), "x": st.get("x"), "y": st.get("y"),
                    "speed": st.get("speed"), "held": st.get("held"),
                    "state": st.get("state"), "nap": st.get("nap"),
                    "game": self.game_kind, "fps_eff": self._period,
                    "pending": len(self.pending), "dragging": self.dragging,
                    "work_ms": round(getattr(self, "_work_ms", 0.0), 2),
                    "gap_ms": round(getattr(self, "_gap_ms", 0.0), 2),
                    "delay": getattr(self, "_last_delay", None),
                    "read_ms": round(getattr(self, "_t_read", 0.0), 2),
                    "draw_ms": round(getattr(self, "_t_draw", 0.0), 2),
                    "write_ms": round(getattr(self, "_t_write", 0.0), 2),
                    "paint_ms": round(getattr(self, "_t_paint", 0.0), 2),
                    "paints": getattr(self, "_paint_count", 0),
                    "paint_acc": round(getattr(self, "_paint_acc", 0.0), 2),
                    "move_ms": round(getattr(self, "_t_move", 0.0), 2),
                    "fps_target": self.fps,
                }) + "\n")
        except Exception:
            pass

    def log_error(self, where: str, exc: BaseException) -> None:
        try:
            DATA.mkdir(parents=True, exist_ok=True)
            with open(DATA / "error.log", "a", encoding="utf-8") as f:
                f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {where}: {exc!r}\n")
        except Exception:
            pass

    def recover_engine(self, exc: Exception) -> bool:
        """Restart the V8 worker if it ever dies; otherwise pause safely."""
        self.log_error("engine", exc)
        try:
            self.engine.close()
        except Exception:
            pass
        try:
            screen = VIRTUAL_DESKTOP
            self.engine = CatEngine(screen.width(), screen.height(), on_status=self.on_status)
            self.engine.set_preset(self.preset)
            self.previous = None
            self.origin = None
            self.dragging = False
            self.drawn = True
            if self.game_kind == "nap":
                # stay in game mode: send the fresh worker straight back to napping
                self._cat_pos = None
                self.cat_dragging = False
                self._nap_off = (0.0, 0.0)
                self.nap_running = True
                self.engine.start_nap(*self._nap_spot())
            elif self.game_kind == "hide":
                self.engine.stop_cat()
            else:
                # A fresh worker has no cat until its first input arrives; make sure
                # this frame's queued request carries one (pending may be empty when
                # the pointer is stationary), otherwise the first tick has nothing to move.
                pt = get_cursor_pos()
                self.pending.append((float(pt[0]), float(pt[1]), self.coat, self.size / 100.0, "", 0, 0))
                self.apply_cursor()
            self.tray.showMessage(APP_NAME, "动画引擎已自动重启", msecs=1500)
            return True
        except Exception as exc2:
            self.log_error("engine-restart", exc2)
            self.paused = True
            self.drawn = False
            self.dragging = False
            self.origin = self.previous = None
            self.restore_cursor()
            self.hook.stop()
            self.tray.setToolTip(f"{APP_NAME} v{APP_VERSION} · 已暂停")
            self.overlay.hide()
            self.refresh_menu()
            return False

    def release_ball(self, point: tuple[int, int]) -> None:
        self.origin = None
        if not self.dragging:
            return
        self.dragging = False
        self.apply_cursor()
        self.send(point, "drop")

    def probe_tick(self) -> None:
        self.probe_step += 1
        s = self.probe_step
        if s <= 55:
            self.probe_x += 18          # fast sweep ~2250 px/s
        elif s <= 70:
            pass                        # sudden stop
        elif s <= 125:
            self.probe_x -= 18          # quick reversal
        user32.SetCursorPos(min(2400, max(100, self.probe_x)), 760)
        if s >= 150:
            self.probe_timer.stop()
            QTimer.singleShot(350, self.finish_probe)

    def finish_probe(self) -> None:
        rows = [r for r in self.engine.trace() if len(r) >= 3]
        pts = [(r[0], r[1]) for r in rows]
        steps = []
        for i in range(1, len(pts)):
            dt = pts[i][0] - pts[i - 1][0]
            dx = pts[i][1] - pts[i - 1][1]
            if dt > 0:
                steps.append((dt, dx, abs(dx) / dt * 1000))
        if steps:
            ds = sorted(abs(s[1]) for s in steps)
            dts = sorted(s[0] for s in steps)
            sp = [s[2] for s in steps]
            mean = sum(sp) / len(sp)
            cv = (sum((x - mean) ** 2 for x in sp) / len(sp)) ** 0.5 / max(mean, 1e-6)
            print("PROBE preset=%s frames=%d dt_med=%.1fms dt_max=%.1fms "
                  "step_med=%.2fpx step_p90=%.2fpx step_max=%.2fpx "
                  "jump>18px=%d speed_cv=%.2f" % (
                      self.preset, len(steps), dts[len(dts) // 2], max(dts),
                      ds[len(ds) // 2], ds[int(len(ds) * 0.9)], max(ds),
                      sum(1 for d in ds if d > 18), cv), flush=True)
        else:
            print("PROBE no data", flush=True)
        QTimer.singleShot(50, QApplication.quit)

    def closeEvent(self, event) -> None:
        if self.closing:
            event.accept()
            return
        self.closing = True
        self.timer.stop()
        self.watch_timer.stop()
        self.hook.stop()
        self.restore_cursor()
        self.tray.hide()
        try:
            self.overlay.destroy()
        except Exception:
            pass
        if self.hit_window is not None:
            self.hit_window.destroy()
            self.hit_window = None
        self.engine.close()
        super().closeEvent(event)
        # quitOnLastWindowClosed is off (tray app), so closing the window alone
        # would leave a hidden zombie process. "退出" must really exit.
        QTimer.singleShot(0, QApplication.quit)


def acquire_single_instance():
    """One cat at a time: a second launch while running exits quietly."""
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.GetLastError.restype = wintypes.DWORD
    name = os.environ.get("CATSMOOTH_MUTEX", "Local\\CatCursorSmooth_SingleInstance")
    handle = kernel32.CreateMutexW(None, False, name)
    if handle and kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def main() -> int:
    args = sys.argv[1:]
    if args == ["--restore"]:
        return 0 if restore_system_cursors() else 1
    if len(args) == 2 and args[0] == "--watchdog":
        return run_watchdog(int(args[1]))
    preset = None
    no_hide = "--no-hide" in args
    probe = "--probe" in args
    if "--preset" in args:
        i = args.index("--preset")
        if i + 1 < len(args):
            preset = args[i + 1]
    mutex = acquire_single_instance()
    if mutex is None:
        return 0
    begin_high_res_timer()  # 1 ms timer resolution: required for >64 fps QTimer pacing
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.aboutToQuit.connect(end_high_res_timer)
    cat = SmoothCat(no_hide=no_hide, preset=preset, probe=probe)
    if not probe:
        cat.tray.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
