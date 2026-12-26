"""End-to-end acceptance test for the packaged CatCursorSmooth.exe."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes

import numpy as np
import psutil
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter
from PyQt6.QtWidgets import QApplication, QWidget

ROOT = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(ROOT, "CatCursorSmooth-Fixed", "CatCursorSmooth.exe")
DIAG = os.path.join(ROOT, "diag_exe.jsonl")
STATS = os.path.join(ROOT, "stats_exe.jsonl")
# Isolated settings dir: the user's real settings (e.g. 游戏模式) must never leak in
DATA = os.path.join(ROOT, "_exe_e2e_data")
os.makedirs(DATA, exist_ok=True)
u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
u.IsWindowVisible.argtypes = [wintypes.HWND]
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
u.PostMessageW.restype = wintypes.BOOL
u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]


class CI(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("hCursor", wintypes.HICON), ("ptScreenPos", wintypes.POINT)]


class II(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD),
                ("yHotspot", wintypes.DWORD), ("hbmMask", wintypes.HBITMAP),
                ("hbmColor", wintypes.HBITMAP)]


def cursor_hotspot():
    ci = CI()
    ci.cbSize = ctypes.sizeof(CI)
    if not u.GetCursorInfo(ctypes.byref(ci)):
        return (-1, -1)
    ii = II()
    if not u.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
        return (-1, -1)
    return ii.xHotspot, ii.yHotspot


def visible_consoles():
    out = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if u.IsWindowVisible(h):
            cls = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(h, cls, 128)
            if "console" in cls.value.lower() or "cascadia" in cls.value.lower():
                title = ctypes.create_unicode_buffer(256)
                u.GetWindowTextW(h, title, 256)
                out.append((int(h), cls.value, title.value))
        return True

    u.EnumWindows(proc(cb), 0)
    return out


def app_pids():
    res = []
    for p in psutil.process_iter(["pid", "name", "cmdline"]):
        if (p.info["name"] or "").lower() == "catcursorsmooth.exe":
            if "--watchdog" not in (p.info["cmdline"] or []):
                res.append(p.pid)
    return res


def node_children(pid):
    try:
        return [c.pid for c in psutil.Process(pid).children(recursive=True)
                if c.name().lower() == "node.exe"]
    except psutil.Error:
        return []


def windows_of(pid):
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(h, cls, 128)
            found.append((int(h), cls.value, bool(u.IsWindowVisible(h))))
        return True

    u.EnumWindows(proc(cb), 0)
    return found


u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
u.GetWindowLongPtrW.restype = ctypes.c_ssize_t


def dark_column_clusters(arr, gap=45):
    """Count horizontally separate dark blobs (a ghost = stale copy of the cat)."""
    mask = (arr[:, :, 0] < 70) & (arr[:, :, 1] < 70) & (arr[:, :, 2] < 70)
    cols = np.where(mask.any(axis=0))[0]
    rows = np.where(mask.any(axis=1))[0]
    def groups(idx):
        if len(idx) == 0:
            return 0
        g, prev = 1, idx[0]
        for v in idx[1:]:
            if v - prev >= gap:
                g += 1
            prev = v
        return g
    return groups(cols), groups(rows), int(mask.sum())


app = QApplication(sys.argv)
screen = QGuiApplication.primaryScreen()
geo = screen.geometry()
print("screen", geo.width(), geo.height(), flush=True)


class Backdrop(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.end()


bd = Backdrop()
bd.setWindowFlags(Qt.WindowType.FramelessWindowHint)
bd.setGeometry(geo)
bd.show()
app.processEvents()
time.sleep(0.4)

u.SetCursorPos(500, 700)
app.processEvents()
consoles_before = visible_consoles()
if os.path.exists(DIAG):
    os.remove(DIAG)
errlog = os.path.join(DATA, "error.log")
if os.path.exists(errlog):
    os.remove(errlog)
env = os.environ.copy()
env["CATSMOOTH_DIAG"] = DIAG
env["CATSMOOTH_STATS"] = STATS
env["CATSMOOTH_DATA"] = DATA
if os.path.exists(STATS):
    os.remove(STATS)
proc = subprocess.Popen([EXE, "--preset", "smooth"], cwd=os.path.dirname(EXE), env=env,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3.0)
pids = app_pids()
print("launched pid", proc.pid, "app pids", pids, "alive", proc.poll() is None, flush=True)
app_pid = pids[0] if pids else proc.pid

new_consoles = [c for c in visible_consoles() if c not in consoles_before]
print("CHECK no black console window:", "PASS" if not new_consoles else f"FAIL {new_consoles}", flush=True)
hot = cursor_hotspot()
print("CHECK red-dot cursor active (hotspot 16,16):", "PASS" if hot == (16, 16) else f"FAIL {hot}", flush=True)
kids = node_children(app_pid)
print("worker node pids:", kids, flush=True)
ov = [(h, cls, vis) for h, cls, vis in windows_of(app_pid) if cls == "CatCursorSmoothOverlay"]
if ov:
    h = ov[0][0]
    ex = u.GetWindowLongPtrW(h, -20) & 0xFFFFFFFF
    need = 0x00080000 | 0x00000020 | 0x00000080 | 0x00000008 | 0x08000000
    print("CHECK native atomic overlay window (layered|transparent|tool|topmost|noactivate):",
          "PASS" if ov[0][2] and (ex & need) == need else f"FAIL style={ex:#x} vis={ov[0][2]}", flush=True)
else:
    print("CHECK native atomic overlay window (layered|transparent|tool|topmost|noactivate): FAIL not found", flush=True)

# second launch must be a no-op
before = sorted(app_pids())
second = subprocess.run([EXE], cwd=os.path.dirname(EXE), timeout=10)
time.sleep(1.0)
after = sorted(app_pids())
print("CHECK single instance:", "PASS" if second.returncode == 0 and before == after else f"FAIL rc={second.returncode} {before}->{after}", flush=True)


def cur():
    pt = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def mouse(flags, dx=0, dy=0, data=0):
    u.mouse_event(flags, dx, dy, data, 0)


def grab(name, cx, cy, w=470, h=310):
    for _ in range(6):
        app.processEvents()
        time.sleep(0.01)
    img = screen.grabWindow(0, int(cx - w / 2), int(cy - h / 2), w, h).toImage()
    img = img.convertToFormat(QImage.Format.Format_RGB32)
    arr = np.frombuffer(ctypes.string_at(int(img.constBits()), w * h * 4), dtype=np.uint8).reshape(h, w, 4)
    dark = int(((arr[:, :, 0] < 40) & (arr[:, :, 1] < 40) & (arr[:, :, 2] < 40)).sum())
    b, g, r = arr[:, :, 0].astype(int), arr[:, :, 1].astype(int), arr[:, :, 2].astype(int)
    yellow = int(((r > 190) & (g > 140) & (b < 110)).sum())
    img.save(name, "PNG")
    print(f"  {name}: dark_px={dark} yellow_px={yellow}", flush=True)
    return dark, yellow


grab("exe_idle.png", 500, 700)
# wake up
mouse(0x0001, 24, 0)
time.sleep(0.7)

stop = False


def sweep():
    for _ in range(80):
        if stop:
            break
        mouse(0x0001, 8, 0)
        time.sleep(0.010)


th = threading.Thread(target=sweep)
th.start()
time.sleep(0.55)
cx, cy = cur()
mid_x = cx
grab("exe_run.png", cx, cy)
# ghost regression: while the cat is sprinting and its overlay hops, the screen must
# only ever show ONE cat (an atomic UpdateLayeredWindow presents move+pixels together)
ghost_hits = 0
ghost_grabs = 0
for gi in range(14):
    pt = wintypes.POINT()
    u.GetCursorPos(ctypes.byref(pt))
    img = screen.grabWindow(0, max(0, pt.x - 400), max(0, pt.y - 250), 800, 500).toImage()
    img = img.convertToFormat(QImage.Format.Format_RGB32)
    arr = np.frombuffer(ctypes.string_at(int(img.constBits()), 800 * 500 * 4), dtype=np.uint8).reshape(500, 800, 4)
    gc, gr, gdark = dark_column_clusters(arr)
    ghost_grabs += 1
    if gc >= 2 or gr >= 2:
        ghost_hits += 1
        img.save(f"exe_ghost_{gi}.png", "PNG")
    time.sleep(0.02)
print(f"CHECK no ghost cat copy while overlay follows running cat (grabs={ghost_grabs}, multi-blob frames={ghost_hits}):",
      "PASS" if ghost_grabs >= 10 and ghost_hits == 0 else f"FAIL hits={ghost_hits}", flush=True)

stop = True
th.join()
time.sleep(0.9)
cx, cy = cur()

# drag the yarn ball
mouse(0x0002, 0, 0)
time.sleep(0.05)
for _ in range(26):
    mouse(0x0001, 4, 0)
    time.sleep(0.016)
cx, cy = cur()
time.sleep(0.35)
d_drag, y_drag = grab("exe_drag.png", cx, cy)
mouse(0x0004, 0, 0)
time.sleep(0.25)
d_rel, y_rel = grab("exe_release.png", cx, cy)
time.sleep(1.2)
d_after, y_after = grab("exe_after.png", cx, cy)
print("CHECK yarn ball appears on drag:", "PASS" if y_drag > 200 and y_rel > 200 else f"FAIL {y_drag}/{y_rel}", flush=True)
print("CHECK yarn fades after release:", "PASS" if y_after < 100 else f"FAIL {y_after}", flush=True)
hot2 = cursor_hotspot()
print("CHECK red-dot cursor back after release:", "PASS" if hot2 == (16, 16) else f"FAIL {hot2}", flush=True)
print("CHECK host alive after gestures:", "PASS" if proc.poll() is None else "FAIL", flush=True)

# analyse diag: chasing + run gait + within 500px window
rows = [json.loads(l) for l in open(DIAG, encoding="utf-8")] if os.path.exists(DIAG) else []
run_rows = [r for r in rows if r["gait"] == "run" and r["cursor"][0] > 520]
moved = [r for r in run_rows if abs(r["x"] - 523) > 50]
lags = [abs(r["cursor"][0] - r["x"]) for r in rows if r["cursor"][0] > 560]
print(f"CHECK cat runs after pointer (run rows={len(run_rows)}, moved rows={len(moved)}, max lag={max(lags) if lags else -1:.0f}px):",
      "PASS" if len(run_rows) >= 3 and len(moved) >= 3 and (not lags or max(lags) < 250) else "FAIL", flush=True)
print("CHECK no startup errors:", "PASS" if not os.path.exists(errlog) else "FAIL " + open(errlog, encoding="utf-8").read()[:300], flush=True)

# worker crash recovery
kids = node_children(app_pid)
if kids:
    rows_before = len(rows)
    psutil.Process(kids[0]).kill()
    time.sleep(2.0)
    kids2 = node_children(app_pid)
    time.sleep(0.8)
    rows2 = [json.loads(l) for l in open(DIAG, encoding="utf-8")]
    hot3 = cursor_hotspot()
    print("CHECK auto-restart after worker death:", "PASS" if kids2 and kids2 != kids and proc.poll() is None and len(rows2) > rows_before and hot3 == (16, 16) else f"FAIL old={kids} new={kids2} rows={rows_before}->{len(rows2)} hot={hot3}", flush=True)

# graceful exit via WM_CLOSE (what the tray 退出 menu does)
for h, cls, vis in windows_of(app_pid):
    u.PostMessageW(h, 0x0010, 0, 0)
for _ in range(40):
    time.sleep(0.1)
    if proc.poll() is not None:
        break
# let the system flush the restored cursor + nudge the mouse so the hotspot refreshes
time.sleep(0.3)
mouse(0x0001, 2, 0)
time.sleep(0.5)
hot4 = cursor_hotspot()
left_pids = app_pids()
print("CHECK exits cleanly:", "PASS" if proc.poll() is not None and not left_pids else f"FAIL poll={proc.poll()} pids={left_pids}", flush=True)
print("CHECK cursor restored to normal arrow after exit:", "PASS" if hot4 in ((0, 0), (6, 0)) else f"FAIL {hot4}", flush=True)

# --- clean FPS run (no diag state() calls that distort timing) ---
if os.path.exists(STATS):
    os.remove(STATS)
env2 = os.environ.copy()
env2["CATSMOOTH_STATS"] = STATS
env2["CATSMOOTH_DATA"] = DATA
t_run = time.time()
proc2 = subprocess.Popen([EXE, "--preset", "smooth"], cwd=os.path.dirname(EXE), env=env2,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
time.sleep(3.0)
u.SetCursorPos(400, 700)
x = 400
dx = 16
while time.time() < t_run + 3.0 + 8.0:
    x += dx
    if x > 2000 or x < 300:
        dx = -dx
    mouse(0x0001, dx, 0)
    time.sleep(0.004)
pids2 = app_pids()
for pid in pids2:
    for h, cls, vis in windows_of(pid):
        u.PostMessageW(h, 0x0010, 0, 0)
for _ in range(50):
    time.sleep(0.1)
    if proc2.poll() is not None and not app_pids():
        break
fps_msgs = []
if os.path.exists(STATS):
    for line in open(STATS, encoding="utf-8"):
        d = json.loads(line)
        if d.get("kind") == "fps":
            fps_msgs.append(d["fps"])
fps_vals = [float(m.split()[1]) for m in fps_msgs if len(m.split()) > 1]
ok_fps = bool(fps_vals) and max(fps_vals) >= 110.0
print(f"CHECK smooth high fps in packaged exe (target 120): {'PASS' if ok_fps else 'FAIL'} {fps_msgs}", flush=True)

bd.close()
print("EXE E2E DONE")
