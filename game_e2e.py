"""Integration test for 游戏模式 (dev host by default, packaged exe with --exe).

A separate process opens a borderless fullscreen window, which the running app
should detect as "a game in the foreground" and react to according to the
chosen mode (猫猫睡大觉 / 猫猫神隐)."""
import ctypes
import json
import os
import shutil
import subprocess
import sys
import time
from ctypes import wintypes

import psutil

ROOT = os.path.dirname(os.path.abspath(__file__))
EXE = os.path.join(ROOT, "CatCursorSmooth-Fixed", "CatCursorSmooth.exe")
USE_EXE = "--exe" in sys.argv
DATA = os.path.join(ROOT, "_e2e_data")
BIN = os.path.join(ROOT, "_e2e_bin")
DIAG = os.path.join(ROOT, "_e2e_diag.jsonl")

u = ctypes.windll.user32
u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
u.IsWindowVisible.argtypes = [wintypes.HWND]
u.IsWindowVisible.restype = wintypes.BOOL
u.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
u.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
u.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
u.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                          wintypes.DWORD, ctypes.c_void_p]

class _PT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor():
    pt = _PT()
    u.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


fails = []


def check(name, ok, detail=""):
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    if not ok:
        fails.append(name)


def rows():
    if not os.path.exists(DIAG):
        return []
    out = []
    for line in open(DIAG, encoding="utf-8"):
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def overlay_visible(pid):
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid:
            cls = ctypes.create_unicode_buffer(128)
            u.GetClassNameW(h, cls, 128)
            if cls.value == "CatCursorSmoothOverlay":
                found.append(bool(u.IsWindowVisible(h)))
        return True

    u.EnumWindows(proc(cb), 0)
    return any(found)


def start_host(mode):
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(DATA, "settings.json"), "w", encoding="utf-8") as f:
        json.dump({"game_mode": mode, "preset": "smooth"}, f)
    if os.path.exists(DIAG):
        os.remove(DIAG)
    env = os.environ.copy()
    env["CATSMOOTH_DATA"] = DATA
    env["CATSMOOTH_DIAG"] = DIAG
    env["CATSMOOTH_MUTEX"] = "Local\\CatCursorSmooth_GameE2E"
    cmd = [EXE] if USE_EXE else [sys.executable, os.path.join(ROOT, "host.py"), "--no-hide"]
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(60):
        if len(rows()) >= 3:
            break
        time.sleep(0.25)
    return proc


def stop_host(proc):
    try:
        parent = psutil.Process(proc.pid)
        for child in parent.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        parent.kill()
    except psutil.Error:
        pass
    try:
        proc.wait(timeout=4)
    except Exception:
        pass


def prepare_game_exe():
    """A copy of python.exe installed under ...\\steamapps\\common\\FakeGame\\ so
    the windowed game is recognised by its game-folder install path."""
    d = os.path.join(BIN, "steamapps", "common", "FakeGame")
    os.makedirs(d, exist_ok=True)
    exe = os.path.join(d, "python.exe")
    shutil.copyfile(sys.executable, exe)
    return exe


def start_game(windowed=False):
    exe = prepare_game_exe() if windowed else sys.executable
    args = [os.path.join(ROOT, "_fake_game.py")] + (["--windowed"] if windowed else [])
    g = subprocess.Popen([exe] + args, cwd=ROOT, stdout=subprocess.PIPE,
                         stderr=subprocess.DEVNULL, text=True)
    line = g.stdout.readline().strip() if g.stdout else ""
    time.sleep(0.5)
    if not line:
        print("WARN: fake game printed nothing", flush=True)
    return g


def stop_game(g):
    try:
        psutil.Process(g.pid).kill()
    except psutil.Error:
        pass
    try:
        g.wait(timeout=3)
    except Exception:
        pass
    time.sleep(0.3)


def wait_for(pred, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        rs = rows()
        if rs and pred(rs[-1]):
            return rs[-1]
        time.sleep(0.2)
    rs = rows()
    return rs[-1] if rs else {}


def main():
    if os.path.exists(DATA):
        shutil.rmtree(DATA, ignore_errors=True)
    host = None
    game = None
    try:
        # ---------- 猫猫睡大觉（窗口化游戏，不占满屏幕也要生效） ----------
        host = start_host("nap")
        u.SetCursorPos(900, 700)
        time.sleep(1.6)
        r0 = rows()[-1]
        check("nap: starts as a normal chasing cat (mode on, no game yet)",
              r0.get("game") is None and r0.get("nap") is None, str(r0.get("game")))
        game = start_game(windowed=True)
        r = wait_for(lambda x: x.get("game") == "nap" and x.get("state") == "sleep", 14)
        check("nap: windowed game (not fullscreen) triggers nap mode", r.get("game") == "nap",
              str({k: r.get(k) for k in ("game", "state", "x", "y")}))
        check("nap: cat ran to the bottom-right spot and fell asleep",
              r.get("state") == "sleep" and (r.get("x") or 0) > 2200 and (r.get("y") or 0) > 1150,
              f"x={r.get('x')} y={r.get('y')} state={r.get('state')}")
        # Regression: re-entering nap after switching back into a game used to
        # trigger the original controller's pointer-jump dash (up to 9000 px/s),
        # blinking the cat to the right side.  The diag rows sampled during the
        # run phase must show a steady multi-second run with small per-row steps.
        run_rows = [row for row in rows()
                    if row.get("game") == "nap"
                    and (row.get("nap") or {}).get("phase") == "run"]
        if len(run_rows) >= 3:
            run_span = run_rows[-1]["t"] - run_rows[0]["t"]
            max_step = max(((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5
                           for a, b in zip(run_rows, run_rows[1:]))
            start_x = run_rows[0]["x"]
        else:
            run_span, max_step, start_x = 0.0, 9999.0, 0.0
        check("nap: actually runs over smoothly instead of dashing",
              run_span >= 1.2 and max_step < 100 and start_x < 1500,
              f"run={run_span:.2f}s max_step={max_step:.1f}px rows={len(run_rows)}")

        # drag the sleeping cat: the cat must follow the real pointer delta
        cx, cy = float(r["x"]), float(r["y"])
        u.SetCursorPos(int(round(cx)), int(round(cy)))
        time.sleep(0.3)
        c0 = cursor()
        u.mouse_event(0x0002, 0, 0, 0, None)
        time.sleep(0.2)
        for _ in range(25):
            u.mouse_event(0x0001, -16, -12, 0, None)
            time.sleep(0.016)
        time.sleep(0.3)
        c1 = cursor()
        u.mouse_event(0x0004, 0, 0, 0, None)
        time.sleep(0.5)
        r2 = rows()[-1]
        dx, dy = r2["x"] - cx, r2["y"] - cy
        want_x, want_y = c1[0] - c0[0], c1[1] - c0[1]
        check("nap: click on the sleeping cat does not leave game mode",
              r2.get("game") == "nap", str(r2.get("game")))
        check("nap: dragging the sleeping cat moves it with the pointer",
              abs(dx - want_x) < 14 and abs(dy - want_y) < 14 and r2.get("state") == "sleep",
              f"cat=({dx:.0f},{dy:.0f}) pointer=({want_x},{want_y}) state={r2.get('state')}")
        time.sleep(0.8)
        r3 = rows()[-1]
        check("nap: stays asleep at the dropped spot", r3.get("state") == "sleep"
              and abs(r3["x"] - r2["x"]) < 2 and abs(r3["y"] - r2["y"]) < 2,
              f"x={r3.get('x')} y={r3.get('y')} state={r3.get('state')}")
        try:
            saved = json.load(open(os.path.join(DATA, "settings.json"), encoding="utf-8"))
        except Exception:
            saved = {}
        check("nap: dropped spot is remembered", abs(saved.get("nap_x", -1) - r3["x"]) < 3
              and abs(saved.get("nap_y", -1) - r3["y"]) < 3,
              f"nap=({saved.get('nap_x')},{saved.get('nap_y')})")

        # close the game -> the cat wakes where it was dropped and runs over to
        # the pointer (it used to be destroyed and respawn right at the pointer)
        drop_x, drop_y = float(r3["x"]), float(r3["y"])
        mark = len(rows())
        stop_game(game)
        game = None
        u.SetCursorPos(800, 650)
        r4 = wait_for(lambda x: x.get("game") is None and x.get("nap") is None, 8)
        wake_rows = [row for row in rows()[mark:]
                     if row.get("game") is None and row.get("nap") is not None]
        if len(wake_rows) >= 3:
            wake_span = wake_rows[-1]["t"] - wake_rows[0]["t"]
            wake_max = max(((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5
                           for a, b in zip(wake_rows, wake_rows[1:]))
            wake_rate = max(((b["x"] - a["x"]) ** 2 + (b["y"] - a["y"]) ** 2) ** 0.5
                            / max(1e-3, b["t"] - a["t"])
                            for a, b in zip(wake_rows, wake_rows[1:]))
            w0x, w0y = wake_rows[0]["x"], wake_rows[0]["y"]
        else:
            wake_span, wake_max, wake_rate, w0x, w0y = 0.0, 9999.0, 9999.0, 0.0, 0.0
        check("nap: leaving the game keeps the cat at the dropped spot (no teleport)",
              bool(wake_rows) and (wake_rows[0].get("nap") or {}).get("phase") == "wake"
              and abs(w0x - drop_x) < 70 and abs(w0y - drop_y) < 70,
              f"dropped=({drop_x:.0f},{drop_y:.0f}) first=({w0x:.0f},{w0y:.0f}) rows={len(wake_rows)}")
        check("nap: wakes and runs over to the pointer smoothly, no dash",
              wake_span >= 1.2 and wake_max < 160 and wake_rate < 1500,
              f"wake={wake_span:.2f}s max_step={wake_max:.1f}px rate={wake_rate:.0f}px/s rows={len(wake_rows)}")
        time.sleep(1.2)
        r4 = rows()[-1]
        check("nap: back to normal chase after the game closes",
              r4.get("game") is None and r4.get("nap") is None
              and abs(r4["x"] - 800) < 140 and abs(r4["y"] - 650) < 140,
              f"game={r4.get('game')} x={r4['x']} y={r4['y']}")
        stop_host(host)
        host = None

        # ---------- 猫猫神隐（全屏游戏，未知进程名也靠全屏兜底生效） ----------
        host = start_host("hide")
        u.SetCursorPos(900, 700)
        time.sleep(1.6)
        check("hide: overlay visible before the game starts", overlay_visible(host.pid))
        game = start_game()
        deadline = time.time() + 7
        while time.time() < deadline and overlay_visible(host.pid):
            time.sleep(0.15)
        time.sleep(0.4)
        check("hide: fullscreen game triggers hide mode", not overlay_visible(host.pid))
        check("hide: overlay window hidden while the game runs", not overlay_visible(host.pid))
        n_before = len(rows())
        time.sleep(1.5)
        n_after = len(rows())
        check("hide: rendering stops while hidden (no wasted frames)", n_after - n_before <= 1,
              f"rows {n_before}->{n_after}")
        stop_game(game)
        game = None
        u.SetCursorPos(750, 620)
        r5 = wait_for(lambda x: x.get("game") is None, 6)
        time.sleep(1.5)
        r5 = rows()[-1]
        check("hide: overlay comes back when the game closes",
              overlay_visible(host.pid) and r5.get("game") is None
              and abs(r5["x"] - 750) < 160 and abs(r5["y"] - 620) < 160,
              f"game={r5.get('game')} x={r5.get('x')} y={r5.get('y')}")
        stop_host(host)
        host = None
    finally:
        if game is not None:
            stop_game(game)
        if host is not None:
            stop_host(host)
        shutil.rmtree(DATA, ignore_errors=True)
        shutil.rmtree(BIN, ignore_errors=True)
        if os.path.exists(DIAG):
            os.remove(DIAG)
    print("\nGAME E2E:", "ALL PASS" if not fails else f"{len(fails)} FAILED: {fails}", flush=True)
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
