"""Regression test: the thrown yarn ball must be drawn on its own layer.

Official design: the ball lives on a separate canvas that follows the ball, so
it can roll anywhere on the desktop.  Our port paints cat + ball on one fixed
full-screen canvas with dirty-rect uploads; the ball therefore needs its own
dirty rectangle.  This test drags the ball, flicks it so it is thrown well
outside the cat's 500x500 footprint, and verifies:
  * the ball stays visible while far outside the cat footprint,
  * once it has faded out, no ball pixels are left anywhere on the screen,
  * sweeping the cat across the area the ball rolled over never resurrects a
    stale ball pixel (the old clipping / dirty-rect bug).

Usage: python ball_e2e.py [exe]
"""
import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QWidget

u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))

app = QApplication(sys.argv)
geo = QGuiApplication.primaryScreen().geometry()
SW, SH = geo.width(), geo.height()
print("screen", SW, SH, flush=True)


class Backdrop(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.end()


bd = Backdrop()
# Note: the Tool flag matters — with a plain frameless widget, injected relative
# mouse moves are swallowed while the overlay app runs on this machine.
bd.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool)
bd.setGeometry(geo)
bd.show()
app.processEvents()
time.sleep(0.4)

ROOT = os.path.dirname(os.path.abspath(__file__))
arg = sys.argv[1] if len(sys.argv) > 1 else None
if arg and arg.endswith(".exe"):
    cmd = [arg]
    cwd = os.path.dirname(arg)
else:
    cmd = [sys.executable, os.path.join(ROOT, "host.py"), "--no-hide"]
    cwd = ROOT

BALL_PX = 120  # ball ~ 480 yellow px; the cat's eye is ~20-35 px


def cur():
    pt = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def mouse(flags, dx=0, dy=0, data=0):
    u.mouse_event(flags, dx, dy, data, 0)


def full_grab():
    img = QGuiApplication.primaryScreen().grabWindow(0, 0, 0, SW, SH).toImage()
    img = img.convertToFormat(QImage.Format.Format_RGB32)
    return np.frombuffer(ctypes.string_at(int(img.constBits()), SW * SH * 4),
                         dtype=np.uint8).reshape(SH, SW, 4)


def yellow_mask(arr):
    b, g, r = arr[:, :, 0].astype(int), arr[:, :, 1].astype(int), arr[:, :, 2].astype(int)
    return (r > 190) & (g > 140) & (b < 110)


def yellow_of(arr, x0=0, y0=0, x1=None, y1=None):
    x1 = SW if x1 is None else x1
    y1 = SH if y1 is None else y1
    return int(yellow_mask(arr[max(0, y0):min(SH, y1), max(0, x0):min(SW, x1)]).sum())


env = os.environ.copy()
env["CATSMOOTH_MUTEX"] = "Local\\CatCursorBallTest_SingleInstance"
u.SetCursorPos(900, 600)
time.sleep(0.2)
proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3.0)
print("app alive:", proc.poll() is None, flush=True)

# wake the cat at (900, 600) and let it settle
mouse(0x0001, 6, 0)
time.sleep(0.15)
mouse(0x0001, -6, 0)
time.sleep(1.2)
print("idle: yellow on screen =", yellow_of(full_grab()), flush=True)

# grab the ball, drag fast to the right, then flick it (release while the cat
# is still sprinting so the ball really gets thrown, like a real flick).
# The "held" screenshot is taken mid-drag: grabbing the screen stalls the test
# for ~80 ms, which would let the cat stop and kill the throw if done right
# before the release.
u.SetCursorPos(900, 600)
time.sleep(0.3)
mouse(0x0002, 0, 0)
time.sleep(0.06)
held_y = 0
for i in range(90):
    mouse(0x0001, 10, 0)
    time.sleep(0.005)
    if i == 30:
        held_y = yellow_of(full_grab())
print("held: yellow total =", held_y, flush=True)
cx, cy = cur()
mouse(0x0004, 0, 0)          # release -> ball is thrown
t_rel = time.time()
print("released at cursor", (cx, cy), flush=True)

# Sample while the ball is rolling.  The cat lags the cursor (<= ~70px), so its
# 500px footprint ends at most at cursor + 200; yellow beyond cursor + 230 can
# only be the ball travelling outside the cat's box.
hit_far = 0
max_y = 0
band_x0 = min(SW - 10, cx + 230)
for _ in range(26):
    arr = full_grab()
    cnt = yellow_of(arr, band_x0, 0, SW, SH)
    max_y = max(max_y, cnt)
    if cnt > BALL_PX:
        hit_far += 1
    time.sleep(0.03)
print("ball visible beyond cat footprint while rolling (x > %d): samples=%d max_yellow=%d"
      % (band_x0, hit_far, max_y), flush=True)

# wait until the ball is fully gone (fade ends 900 ms after release)
time.sleep(max(0.0, 1.5 - (time.time() - t_rel)))
arr = full_grab()
left = yellow_of(arr)
if left > BALL_PX:
    ys, xs = np.where(yellow_mask(arr))
    print("  residue bbox:", int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
print("after fade-out: yellow left on screen =", left, flush=True)

# sweep the cat back across the area the ball rolled over: any stale ball
# pixel left in the backing canvas would be uploaded again as the dirty rect moves
ghost_frames = 0
ghost_px = 0
for _ in range(60):
    mouse(0x0001, -12, 0)
    time.sleep(0.008)
    arr = full_grab()
    c = yellow_of(arr)
    if c > BALL_PX:
        ghost_frames += 1
        ghost_px = max(ghost_px, c)
print("sweep back across ball area: ghost frames=%d max_ghost_px=%d" % (ghost_frames, ghost_px), flush=True)

ok_ball = hit_far >= 2
ok_clean = left <= BALL_PX and ghost_frames == 0
print("RESULT ball-visible-beyond-footprint:", "PASS" if ok_ball else "FAIL", flush=True)
print("RESULT no-residue-after-boundary-roll:", "PASS" if ok_clean else "FAIL", flush=True)

# graceful exit through WM_CLOSE if this is the packaged exe (restores cursors)
if arg and arg.endswith(".exe"):
    import psutil

    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        if (p.info["name"] or "").lower() == "catcursorsmooth.exe" and "--watchdog" not in (p.info["cmdline"] or []):
            for h in ():
                pass
    # WM_CLOSE to every top-level window of the app pid
    u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
    u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    target = proc.pid
    PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(h, _):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == target:
            u.PostMessageW(h, 0x0010, 0, 0)
        return True

    u.EnumWindows(PROC(_cb), 0)
    for _ in range(40):
        if proc.poll() is not None:
            break
        time.sleep(0.1)
else:
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except Exception:
        proc.kill()
bd.close()
print("BALL E2E DONE", flush=True)
