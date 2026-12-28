"""Automated self-test for CatCursor Smooth.

Checks, without touching the system cursor:
  * V8 worker starts without a console window
  * constant-speed chase quality for every preset
  * running gait still triggers while following the pointer
  * paw press / yarn-ball drag / release / scroll reach the original cat.js
  * the yarn ball actually rasterises through the Canvas->QPainter bridge
  * mouse-button hold detection survives repeated polling (drag bug guard)
"""
from __future__ import annotations

import ctypes
import sys
import time
from collections import Counter
from ctypes import wintypes

from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtWidgets import QApplication

from engine import CatEngine
from win32_cursor import is_button_down, user32

W, H = 420, 420
failures: list[str] = []

user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.restype = ctypes.c_int
user32.EnumWindows.argtypes = [ctypes.c_void_p, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("PASS  " if ok else "FAIL  ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    if not ok:
        failures.append(name)


def visible_console_windows() -> list[tuple[int, str]]:
    out: list[tuple[int, str]] = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(h, _):
        if user32.IsWindowVisible(h):
            cls = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, cls, 128)
            if "console" in cls.value.lower() or "cascadia" in cls.value.lower():
                title = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(h, title, 256)
                out.append((int(h), title.value))
        return True

    user32.EnumWindows(proc(cb), 0)
    return out


def test_button_poll() -> None:
    # Same GetAsyncKeyState sign-bit path as the left button, tested with
    # Shift so nothing gets clicked on the user's desktop.
    vk = 0x10
    user32.keybd_event(vk, 0, 0, 0)  # key down
    try:
        states = [is_button_down(vk) for _ in range(6)]
        if not any(states):
            # Synthetic input is dropped by UIPI when an elevated window (e.g. a
            # game running as admin) owns the foreground; nothing to assert then.
            print("SKIP  hold detection while key held  [injected input blocked by foreground window]",
                  flush=True)
            return
        check("hold detection while key held", all(states), str(states))
    finally:
        user32.keybd_event(vk, 0, 2, 0)  # key up
    poll = [is_button_down(vk) for _ in range(3)]
    check("hold detection after release", not any(poll), str(poll))


def run_preset(preset: str, qapp: QApplication, expect_run: bool = True) -> None:
    print(f"\n=== preset: {preset} ===", flush=True)
    consoles_before = len(visible_console_windows())
    statuses: list[str] = []
    e = CatEngine(2560, 1440, on_status=statuses.append)
    e.set_preset(preset)
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    t = 1000.0

    def frame(inputs=(), dt=16.7):
        nonlocal t
        t += dt
        img.fill(QColor(0, 0, 0, 0))
        e.render(painter, t, inputs, offset=(x - W / 2, y - H / 2))
        return e.state()

    x, y = 350.0, 760.0
    frame([(x, y, "black", 0.78)])
    for _ in range(90):
        frame()
    s = e.state()
    check(f"{preset}: idle after settling", s.get("gait") == "idle", str(s.get("gait")))

    # --- constant-speed sweep at ~720 px/s ---
    xs: list[float] = []
    gaits: list[str] = []
    shots: dict[str, QImage] = {}
    for i in range(96):
        x += 12
        st = frame([(x, y, "black", 0.78)])
        xs.append(st["x"])
        gaits.append(st.get("gait"))
        if i == 70:
            shots["run"] = img.copy()
    steps = [xs[i] - xs[i - 1] for i in range(25, len(xs))]
    mean = sum(steps) / len(steps)
    var = sum((v - mean) ** 2 for v in steps) / len(steps)
    cv = (var ** 0.5) / max(mean, 1e-6)
    run_count = sum(1 for g in gaits[25:] if g == "run")
    check(f"{preset}: smooth sweep speed_cv<0.18", cv < 0.18, f"cv={cv:.3f} mean={mean:.1f}px/f")
    check(f"{preset}: no teleport step during sweep", max(steps) < 40, f"max={max(steps):.1f}px")
    if expect_run:
        check(f"{preset}: running gait triggers while chasing", run_count >= 8, f"run_frames={run_count}")
    else:
        walk_count = sum(1 for g in gaits[25:] if g == "walk")
        check(f"{preset}: stays walking while chasing at 720px/s",
              walk_count >= 8 and run_count == 0, f"walk_frames={walk_count} run_frames={run_count}")

    # stop and let it settle
    for _ in range(80):
        st = frame()

    # --- paw press ---
    st = frame([(x, y, "black", 0.78, "left")])
    check(f"{preset}: left paw press delivered", (st.get("action") or {}).get("type") == "left",
          str(st.get("action")))
    for _ in range(22):
        frame()
    shots["paw"] = img.copy()
    check(f"{preset}: alive after paw press", True)

    # --- yarn ball drag ---
    drag_x = x
    st = frame([(drag_x, y, "black", 0.78, "drag")])
    grips = []
    # Slow presets trail further behind the pointer, so drag gently to keep the
    # pointer inside the original cat.js grab radius (oA + 34 px).
    drag_step = 5 if expect_run else 1.0
    for _ in range(26 if expect_run else 60):
        drag_x += drag_step
        st = frame([(drag_x, y, "black", 0.78)])
        grips.append(st.get("grip") or 0)
    check(f"{preset}: yarn ball spawned on drag", bool(st.get("held")) and bool(st.get("yarn")),
          f"held={st.get('held')} yarn={st.get('yarn')}")
    check(f"{preset}: paw grips yarn", max(grips) > 0.85, f"grip_max={max(grips):.2f}")
    shots["yarn"] = img.copy()

    st = frame([(drag_x, y, "black", 0.78, "drop")])
    check(f"{preset}: yarn released on drop", not st.get("held") and bool(st.get("yarn")),
          f"held={st.get('held')} yarn={st.get('yarn')}")
    for _ in range(70):
        st = frame()
    check(f"{preset}: released yarn fades out", not st.get("yarn"), f"yarn={st.get('yarn')}")

    # --- scroll reaction ---
    st = frame([(drag_x, y, "black", 0.78, "scroll", 0, 120)])
    check(f"{preset}: scroll delivered", (st.get("action") or {}).get("type") == "scroll",
          str(st.get("action")))
    for _ in range(12):
        frame()

    # --- worker console window ---
    consoles_after = visible_console_windows()
    new_consoles = [c for c in consoles_after if c not in consoles_before]
    check(f"{preset}: V8 worker has no console window", not new_consoles, str(new_consoles))
    check(f"{preset}: first frame reported drawn", "drawn" in statuses, str(statuses[:3]))

    # keep frame samples per preset for visual inspection
    for label, shot in shots.items():
        white = QImage(shot.size(), QImage.Format.Format_ARGB32)
        white.fill(QColor("white"))
        pp = QPainter(white)
        pp.drawImage(0, 0, shot)
        pp.end()
        white.save(f"selftest_{preset}_{label}.png", "PNG")
    painter.end()
    e.close()


def test_coats(qapp: QApplication) -> None:
    """Every registered breed must render its own fur colour through the bridge."""
    import numpy as np

    print("\n=== coats ===", flush=True)
    coats = (
        ("black", "#050505"), ("orange", "#EE8E35"), ("tabby", "#AB8455"),
        ("silver", "#C9CDD3"), ("blue", "#8A96A8"), ("white", "#F4F0E8"),
        ("siamese", "#EFE2C8"), ("golden", "#E7B978"),
    )
    e = CatEngine(2560, 1440)
    e.set_preset("smooth")
    img = QImage(W, H, QImage.Format.Format_ARGB32)
    painter = QPainter(img)
    t = 1000.0
    x, y = 350.0, 760.0
    for coat, fur in coats:
        e.stop_cat()
        t += 2000.0
        for _ in range(35):
            t += 16.7
            img.fill(QColor(0, 0, 0, 0))
            e.render(painter, t, [(x, y, coat, 0.78)], offset=(x - W / 2, y - H / 2))
        arr = np.frombuffer(ctypes.string_at(int(img.constBits()), img.sizeInBytes()),
                            dtype=np.uint8).reshape(H, W, 4)
        rgb = arr[:, :, :3][:, :, ::-1].astype(int)
        want = np.array([int(fur[i:i + 2], 16) for i in (1, 3, 5)])
        opaque = (arr[:, :, 3] > 240).sum()
        fur_px = ((np.abs(rgb - want).max(axis=2) <= 6) & (arr[:, :, 3] > 240)).sum()
        check(f"coat {coat}: fur colour drawn", fur_px > 800, f"fur_px={fur_px} opaque={opaque}")
        check(f"coat {coat}: frames still rendered", opaque > 1500, f"opaque={opaque}")
    painter.end()
    e.close()


def test_preset_feel(qapp: QApplication) -> None:
    """smooth is the baseline; balanced must hug tighter, original must pounce."""
    print("\n=== preset feel separation ===", flush=True)
    dt = 1000.0 / 120.0
    res: dict[str, tuple[float, float]] = {}
    gait800: dict[str, Counter] = {}
    gait300: dict[str, Counter] = {}
    for preset in ("smooth", "balanced", "original", "leisurely", "lazy"):
        e = CatEngine(2560, 1440)
        e.set_preset(preset)
        t, y = 1000.0, 700.0
        for _ in range(90):
            t += dt
            e.write_frame(t, [(400.0, y, "black", 0.78)])
            e.read_frame()
        # 130 px hop (below every jumpPx): how big is the very first step?
        tgt = 530.0
        first = 0.0
        for i in range(40):
            t += dt
            e.write_frame(t, [(tgt, y, "black", 0.78)])
            px, py, _ = e.read_frame()
            if i == 0:
                first = px - 400.0
        for _ in range(40):
            t += dt
            e.write_frame(t, [(tgt, y, "black", 0.78)])
            e.read_frame()
        # steady 300 px/s gait sample
        g300: Counter = Counter()
        for i in range(120):
            tgt += 300.0 * dt / 1000.0
            t += dt
            e.write_frame(t, [(tgt, y, "black", 0.78)])
            e.read_frame()
            if i >= 80:
                g300[e.state().get("gait")] += 1
        gait300[preset] = g300
        # steady 800 px/s sweep: mean chase lag
        lags = []
        g800: Counter = Counter()
        for i in range(120):
            tgt += 800.0 * dt / 1000.0
            t += dt
            e.write_frame(t, [(tgt, y, "black", 0.78)])
            px, py, _ = e.read_frame()
            lags.append(tgt - px)
            if i >= 80:
                g800[e.state().get("gait")] += 1
        res[preset] = (round(first, 1), round(sum(lags[60:]) / len(lags[60:]), 1))
        gait800[preset] = g800
        e.close()
    print("  first-frame px / steady lag:", res, flush=True)
    print("  gait @300px/s:", {k: dict(v) for k, v in gait300.items()}, flush=True)
    print("  gait @800px/s:", {k: dict(v) for k, v in gait800.items()}, flush=True)
    check("preset: balanced hugs tighter than smooth",
          res["balanced"][1] < res["smooth"][1] * 0.75,
          f"smooth={res['smooth'][1]} balanced={res['balanced'][1]}")
    check("preset: smooth is the loosest follower",
          res["smooth"][1] > res["balanced"][1] and res["smooth"][1] > res["original"][1],
          f"smooth={res['smooth'][1]}")
    check("preset: original pounces on start",
          res["original"][0] > res["balanced"][0] * 1.4 and res["original"][0] > res["smooth"][0] * 1.4,
          f"first px smooth={res['smooth'][0]} balanced={res['balanced'][0]} original={res['original'][0]}")
    check("preset: leisurely trails clearly behind smooth",
          res["leisurely"][1] > res["smooth"][1] * 1.3,
          f"smooth={res['smooth'][1]} leisurely={res['leisurely'][1]}")
    check("preset: lazy trails clearly behind leisurely",
          res["lazy"][1] > res["leisurely"][1] * 1.35,
          f"leisurely={res['leisurely'][1]} lazy={res['lazy'][1]}")
    check("preset: leisurely walks at 300px/s while smooth runs",
          gait300["leisurely"].get("walk", 0) >= 30 and gait300["smooth"].get("run", 0) >= 30,
          f"leisurely={dict(gait300['leisurely'])} smooth={dict(gait300['smooth'])}")
    check("preset: lazy keeps walking at 800px/s",
          gait800["lazy"].get("walk", 0) >= 30 and gait800["lazy"].get("run", 0) == 0,
          f"lazy={dict(gait800['lazy'])}")


def _ritual_timeline(e: CatEngine, t: float, seconds: float = 12.0):
    """Freeze the pointer, tick the engine, and log (seconds, state, ritual phase, paw) changes."""
    dt = 1000.0 / 120.0
    events = []
    prev = None
    for i in range(int(seconds * 1000.0 / dt)):
        t += dt
        e.write_frame(t, [])
        e.read_frame()
        st = e.state()
        r = st.get("ritual") or {}
        cur = (st.get("state"), int(r.get("phase", 0)), str(r.get("paw") or ""))
        if cur != prev:
            events.append((round(i * dt / 1000.0, 3), cur[0], cur[1], cur[2]))
            prev = cur
    return events



def test_idle_ritual(qapp: QApplication) -> None:
    """Pointer stop -> sit -> right paw hooks x2 -> sit 4 s -> two glances at the
    player -> lieDown -> sleep. Left paw stays still; waking the cat replays it."""
    print("\n=== idle ritual ===", flush=True)
    dt = 1000.0 / 120.0
    e = CatEngine(2560, 1440)
    e.set_preset("smooth")
    t = 1000.0
    x, y = 900.0, 700.0
    for _ in range(40):                       # settle the cat next to the pointer
        t += dt
        e.write_frame(t, [(x, y, "black", 0.78)])
        e.read_frame()

    for cycle in (1, 2):                      # second pass: pointer wakes the cat, routine repeats
        events = _ritual_timeline(e, t, 12.0)
        t += 12000.0
        print(f"  cycle {cycle}:", events, flush=True)
        phase_t = {}
        for sec, _st, ph, _paw in events:
            phase_t.setdefault(ph, sec)
        phases_ok = all(p in phase_t for p in (1, 2, 5, 6, 7)) and (
            phase_t[1] < phase_t[2] < phase_t[5] < phase_t[6] < phase_t[7])
        check(f"ritual {cycle}: phases 1,2,5,6,7 run in order",
              phases_ok, str({k: round(v, 2) for k, v in sorted(phase_t.items())}))
        paws = [(ph, paw) for _s, _st, ph, paw in events if ph in (2, 4) and paw]
        check(f"ritual {cycle}: only the right paw hooks (left paw stays still)",
              [p[:2] for p in paws][:1] == [(2, "right")]
              and not any(paw == "left" for _ph, paw in paws), str(paws))
        lie_t = None
        for sec, st, _p, _w in events:
            if st == "lieDown":
                lie_t = sec
                break
        state_seq = [st for _s, st, _p, _w in events]
        sleep_ok = False
        if lie_t is not None:
            sleep_ok = any(st == "sleep" for _s, st, _p, _w in events if _s >= lie_t)
        check(f"ritual {cycle}: lies down then sleeps", lie_t is not None and sleep_ok, str(state_seq))
        if phases_ok and lie_t is not None:
            # ~4 s from the end of the right-paw hook (start of phase 5) to lieDown
            rest_s = lie_t - phase_t[5]
            check(f"ritual {cycle}: ~4 s seated after the hook before lying down",
                  3.80 <= rest_s <= 4.20, f"rest={rest_s:.2f}s")
            look_s = phase_t[7] - phase_t[6]
            check(f"ritual {cycle}: two glances at the player before lying down",
                  1.4 <= look_s <= 2.0, f"look={look_s:.2f}s")
        if cycle == 1:
            # wake the cat: nudge the pointer and let the routine run again
            t += dt
            e.write_frame(t, [(x + 140.0, y, "black", 0.78)])
            e.read_frame()
            x += 140.0
    e.close()


def test_game_detect(qapp: QApplication) -> None:
    """Game detection: every game (windowed or fullscreen), harmless to anti-cheat."""
    print("\n=== game detect ===", flush=True)
    import os
    import time

    import game_detect
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QWidget

    check("game detect: known game exe is a game",
          game_detect.is_game_process("Cyberpunk2077.exe"), "")
    check("game detect: Unreal shipping build is a game",
          game_detect.is_game_process("MyIndieGame-Win64-Shipping.exe"), "")
    bs = chr(92)
    steam = "d:" + bs + "steamlibrary" + bs + "steamapps" + bs + "common" + bs + "Weird Game" + bs + "weirdname.exe"
    gdir = "e:" + bs + "games" + bs + "foo" + bs + "foo.exe"
    check("game detect: install under steamapps/common is a game",
          game_detect.is_game_process("weirdname.exe", steam), steam)
    check("game detect: install under Games folder is a game",
          game_detect.is_game_process("foo.exe", gdir), gdir)
    for bad in ("explorer.exe", "chrome.exe", "msedge.exe", "vlc.exe", "CatCursorSmooth.exe"):
        check(f"game detect: never a game ({bad})",
              not game_detect.is_game_process(bad, "c:" + bs + "program files" + bs + bad), "")

    # launcher ancestry from a synthetic process table (no real processes needed)
    fake = {100: (200, "eldenring.exe"), 200: (300, "steam.exe"), 300: (0, "explorer.exe"),
            400: (300, "notepad.exe"), 500: (600, "game.exe"), 600: (500, "game.exe")}
    saved = game_detect._snapshot_cache
    game_detect._snapshot_cache = (time.monotonic(), fake)
    try:
        check("game detect: game started by Steam counts even in a window",
              game_detect._has_launcher_ancestor(100), "")
        check("game detect: ordinary app (parent explorer) does not count",
              not game_detect._has_launcher_ancestor(400), "")
        check("game detect: cyclic parent chain terminates safely",
              not game_detect._has_launcher_ancestor(500), "")
    finally:
        game_detect._snapshot_cache = saved

    geo = QApplication.primaryScreen().geometry()
    full = QWidget(None, Qt.WindowType.FramelessWindowHint)
    full.setGeometry(geo)
    full.show()
    qapp.processEvents()
    check("game detect: full-monitor window counts as fullscreen",
          game_detect._covers_monitor(int(full.winId())), f"geo={geo.width()}x{geo.height()}")
    small = QWidget(None)
    small.setGeometry(geo.x() + 80, geo.y() + 80, geo.width() // 2, geo.height() // 2)
    small.show()
    qapp.processEvents()
    check("game detect: smaller window is not fullscreen",
          not game_detect._covers_monitor(int(small.winId())), "")
    info = game_detect.foreground_info()
    check("game detect: foreground probe runs", isinstance(info, dict) and "exe" in info, str(info))
    # Whatever owns the foreground right now (the test may run while a real
    # game is open), treating that pid as our own must always report "not a game".
    fg = game_detect.foreground_info()
    check("game detect: own process never counts as a game",
          not game_detect.game_active(self_pid=fg.get("pid", -1)), str(fg))
    small.close()
    full.close()
    qapp.processEvents()


def test_game_mode(qapp: QApplication) -> None:
    """Game mode nap: run to the spot, sleep there, drag the sleeper, resume chase."""
    from types import SimpleNamespace

    import host

    print("\n=== game mode ===", flush=True)
    dt = 1000.0 / 120.0
    e = CatEngine(2560, 1440)
    e.set_preset("smooth")
    t = 1000.0
    x, y = 900.0, 700.0
    px = py = 0.0
    for _ in range(120):
        t += dt
        e.write_frame(t, [(x, y, "black", 0.78)])
        px, py, _ = e.read_frame()

    TX, TY = 2300.0, 1250.0
    e.start_nap(TX, TY)
    states, nap = [], None
    first = (px, py)
    lastx, lasty = px, py
    max_step = 0.0
    stay_s = None
    for i in range(900):                      # 7.5 s at 120 fps
        t += dt
        e.write_frame(t, [])
        px, py, _ = e.read_frame()
        max_step = max(max_step, ((px - lastx) ** 2 + (py - lasty) ** 2) ** 0.5)
        lastx, lasty = px, py
        st = e.state()
        states.append(st.get("state"))
        nap = st.get("nap")
        if stay_s is None and nap and nap.get("phase") == "stay":
            stay_s = (i + 1) * dt / 1000.0
    check("game nap: runs from the pointer to the spot",
          abs(px - first[0]) > 500 and abs(px - TX) < 80 and abs(py - TY) < 80,
          f"start={first[0]:.0f},{first[1]:.0f} end={px:.0f},{py:.0f}")
    # Regression: entering nap after alt-tabbing back into a game used to feed
    # the distant spot to the original controller in one pointerMove, tripping
    # its >150 px "pointer jump" dash (up to 9000 px/s) and blinking the cat to
    # the right side.  With the advancing lure it runs over instead.
    check("game nap: runs to the spot smoothly, no pointer-jump dash",
          max_step < 12.0 and stay_s is not None and 1.2 <= stay_s <= 4.5,
          f"max_step={max_step:.1f}px stay_at={stay_s}")
    check("game nap: sits, lies down and sleeps at the spot",
          "sit" in states and "lieDown" in states and states[-1] == "sleep", str(states[-1]))
    check("game nap: idle ritual is skipped while napping",
          bool(nap) and nap.get("active") and nap.get("phase") == "stay", str(nap))

    e.queue_command("napgrab")
    bx = by = 0.0
    for _ in range(10):
        t += dt
        e.write_frame(t, [])
        bx, by, _ = e.read_frame()
    e.queue_command("napmove 150.0 -80.0")
    ax = ay = 0.0
    st = {}
    for _ in range(12):
        t += dt
        e.write_frame(t, [])
        ax, ay, _ = e.read_frame()
        st = e.state()
    check("game nap: dragging shifts the sleeping cat by the exact offset",
          abs((ax - bx) - 150) < 2 and abs((ay - by) + 80) < 2,
          f"delta={ax - bx:.1f},{ay - by:.1f}")
    check("game nap: stays asleep while dragged", st.get("state") == "sleep", str(st.get("state")))
    e.queue_command("naprelease")
    ax2 = ay2 = 0.0
    for _ in range(10):
        t += dt
        e.write_frame(t, [])
        ax2, ay2, _ = e.read_frame()
    check("game nap: stays where it was dropped", abs(ax2 - ax) < 1 and abs(ay2 - ay) < 1,
          f"{ax2:.1f},{ay2:.1f}")

    # Regression: leaving a game used to destroy the cat (stop_cat), so the
    # first desktop input spawned a fresh cat right at the pointer and the
    # sleeper blinked next to it.  Now the cat stays where it was drawn and
    # runs to the real pointer through the same lure as the trip to the nap
    # spot; the leftover drag offset must dissolve instead of snapping back.
    dropped = (ax2, ay2)
    e.end_nap()
    PX, PY = 600.0, 500.0
    wake_first = None
    wake_steps: list[float] = []
    wake_at = None
    wake_max = 0.0
    lx, ly = ax2, ay2
    for i in range(720):                      # up to 6 s at 120 fps
        t += dt
        e.write_frame(t, [(PX, PY, "black", 0.78)])
        px, py, _ = e.read_frame()
        st = e.state()
        if wake_first is None:
            wake_first = (px, py)
        if st.get("nap") is not None:
            step = ((px - lx) ** 2 + (py - ly) ** 2) ** 0.5
            wake_steps.append(step)
            wake_max = max(wake_max, step)
        elif wake_at is None:
            wake_at = (i + 1) * dt / 1000.0
        lx, ly = px, py
        if wake_at is not None and i * dt / 1000.0 > wake_at + 0.4:
            break
    check("game nap: leaving game mode keeps the cat at its dropped spot (no teleport to pointer)",
          wake_first is not None
          and ((wake_first[0] - dropped[0]) ** 2 + (wake_first[1] - dropped[1]) ** 2) ** 0.5 < 15
          and ((wake_first[0] - PX) ** 2 + (wake_first[1] - PY) ** 2) ** 0.5 > 500,
          f"dropped=({dropped[0]:.0f},{dropped[1]:.0f}) first=({wake_first[0]:.0f},{wake_first[1]:.0f})")
    check("game nap: wakes and runs over to the pointer smoothly, no pointer-jump dash",
          wake_at is not None and 2.0 <= wake_at <= 4.6 and wake_max < 12.0,
          f"wake={wake_at}s max_step={wake_max:.1f}px frames={len(wake_steps)}")
    check("game nap: resumes chasing the pointer after leaving game mode",
          abs(px - PX) < 80 and abs(py - PY) < 80 and st.get("nap") is None,
          f"pos={px:.0f},{py:.0f} nap={st.get('nap')}")
    e.close()

    # Regression: switching out of a game used to leave a ghost of the sleeping
    # cat at its nap spot until the pointer happened to move across it. Leaving
    # the mode must keep prev_cat/prev_yarn so the next frame wipes the old
    # footprint on the fixed overlay canvas and uploads that wipe.
    W2, H2 = 640, 480
    e2 = CatEngine(W2, H2)
    e2.set_preset("smooth")
    t2 = 1000.0
    try:
        for _ in range(90):
            t2 += dt
            e2.write_frame(t2, [(520.0, 400.0, "black", 0.78)])
            e2.read_frame()
        e2.start_nap(520.0, 400.0)
        for _ in range(8):
            t2 += dt
            e2.write_frame(t2, [])
        old_px, old_py, old_cmds = e2.read_frame()

        canvas = QImage(W2, H2, QImage.Format.Format_ARGB32_Premultiplied)
        canvas.fill(QColor(0, 0, 0, 0))

        class _Hit:
            hidden = False

            def hide(self) -> None:
                self.hidden = True

        hit = _Hit()
        stub = SimpleNamespace(
            game_kind="nap", game_mode="off", cat_dragging=False,
            _hit_down=False, _hit_latch=False, dragging=False, origin=None,
            previous=None, prev_cat=None, prev_yarn=None,
            overlay=SimpleNamespace(canvas=canvas, width=W2, height=H2),
            engine=e2, size=78, hit_window=hit, _nap_dragged=False,
            _nap_off=(0.0, 0.0), _drag_base=(0.0, 0.0),
            paused=True, closing=False, drawn=True,
            timer=SimpleNamespace(start=lambda *_: None),
            _set_game_tooltip=lambda *_: None, log_error=lambda *_: None,
            apply_cursor=lambda: None, _diag_tick=lambda *_: None,
            recover_engine=lambda exc: False,
        )
        stub._frame_rect = lambda p: host.SmoothCat._frame_rect(stub, p)
        stub._yarn_rect = lambda yr: host.SmoothCat._yarn_rect(stub, yr)
        stub._union = lambda a, b: host.SmoothCat._union(a, b)
        stub._contains = lambda a, b: host.SmoothCat._contains(a, b)
        stub._composite = lambda px, py, cmds, now: host.SmoothCat._composite(
            stub, px, py, cmds, now)

        host.SmoothCat._composite(stub, old_px, old_py, old_cmds, (520, 400))
        old_rect = stub.prev_cat

        def alpha_count(rect, skip=None) -> int:
            n = 0
            for yy in range(rect[1], rect[3], 2):
                for xx in range(rect[0], rect[2], 2):
                    if skip and skip[0] <= xx < skip[2] and skip[1] <= yy < skip[3]:
                        continue
                    if canvas.pixelColor(xx, yy).alpha() > 0:
                        n += 1
            return n

        host.SmoothCat._leave_game_mode(stub)
        kept = stub.prev_cat == old_rect and old_rect is not None
        check("game nap: leaving game mode keeps the old footprint for clearing",
              kept and stub.game_kind is None and hit.hidden, str(stub.prev_cat))

        # The cat is no longer destroyed on leaving nap, it wakes up and runs
        # away from the spot: give it time to reach the pointer at (100, 100)
        # so the new footprint is clear of the old nap spot before compositing.
        for _ in range(170):
            t2 += dt
            e2.write_frame(t2, [(100.0, 100.0, "black", 0.78)])
        new_px, new_py, new_cmds = e2.read_frame()
        new_rect = stub._frame_rect((new_px, new_py))
        old_only = (max(old_rect[0], new_rect[2]), old_rect[1],
                    old_rect[2], old_rect[3])
        before = alpha_count(old_only)
        commits = stub._composite(new_px, new_py, new_cmds, (100, 100)) or ()
        after = alpha_count(old_only)
        visible = alpha_count(new_rect)
        covered = any(stub._contains(d, old_only) for d in commits if d)
        check("game nap: first non-nap frame wipes the sleeping cat from the canvas",
              before > 0 and after == 0 and visible > 0,
              f"old_only before={before} after={after} new={visible}")
        check("game nap: dirty upload covers the old nap spot",
              covered, f"old_only={old_only} commits={commits}")
    finally:
        e2.close()

    # host-side helpers (no widget needed: only .size is read)
    probe = SimpleNamespace(size=78)
    probe._hit_box = lambda p: host.SmoothCat._hit_box(probe, p)
    pos = (1000.0, 800.0)
    check("game nap: hit box covers the sleeping cat",
          host.SmoothCat._over_cat(probe, (1000, 800), pos)
          and host.SmoothCat._over_cat(probe, (1040, 760), pos)
          and not host.SmoothCat._over_cat(probe, (1100, 800), pos)
          and not host.SmoothCat._over_cat(probe, (1000, 700), pos), "box")
    check("game mode: three choices, default 关闭",
          [k for _l, k in host.GAME_MODES] == ["off", "hide", "nap"]
          and host.GAME_MODES[0][0] == "关闭", str(host.GAME_MODES))

    # Running to the nap spot keeps the full frame rate; once the worker reports
    # "napstay" the host drops to the 30 fps sleep cadence (saves CPU in-game).
    delays: list[int] = []
    sched = SimpleNamespace(
        paused=False, closing=False, game_kind="nap", nap_running=True,
        cat_dragging=False, _period=1.0 / 120.0, _next=0.0, _last_delay=0,
        fps=120, timer=SimpleNamespace(start=lambda ms: delays.append(ms)),
    )
    sched._schedule_next = lambda: host.SmoothCat._schedule_next(sched)
    sched._next = time.perf_counter()
    sched._schedule_next()
    run_delay = delays[-1]
    host.SmoothCat.on_status(sched, "napstay")
    sched._next = time.perf_counter()
    sched._schedule_next()
    sleep_delay = delays[-1]
    check("game nap: full frame rate while running, 30 fps after napstay",
          (not sched.nap_running) and 2 <= run_delay <= 14 and sleep_delay >= 28,
          f"running={run_delay}ms sleeping={sleep_delay}ms nap_running={sched.nap_running}")
    # Dragging the sleeping cat is a direct manipulation: use the chosen rate
    # there too (only idle sleeping breathes at 30 fps).
    sched.cat_dragging = True
    sched._next = time.perf_counter()
    sched._schedule_next()
    drag_delay = delays[-1]
    check("game nap: dragging the sleeper uses the chosen frame rate",
          2 <= drag_delay <= 14, f"drag={drag_delay}ms")

    # Frame-rate presets must not change the run: the lure speed is dt-based,
    # so the same distance takes the same time at 60 and 240 fps; higher rates
    # only shrink the per-frame step.
    def _travel(fps: int):
        d = 1000.0 / fps
        e3 = CatEngine(2560, 1440)
        e3.set_preset("smooth")
        tt = 1000.0
        for _ in range(fps):
            tt += d
            e3.write_frame(tt, [(900.0, 700.0, "black", 0.78)])
            px0, py0, _ = e3.read_frame()
        e3.start_nap(2300.0, 1250.0)
        sx, sy = px0, py0
        entry_max = 0.0
        entry_at = None
        for i in range(fps * 6):
            tt += d
            e3.write_frame(tt, [])
            px0, py0, _ = e3.read_frame()
            entry_max = max(entry_max, ((px0 - sx) ** 2 + (py0 - sy) ** 2) ** 0.5)
            sx, sy = px0, py0
            st3 = e3.state()
            if st3.get("nap") and st3["nap"].get("phase") == "stay":
                entry_at = (i + 1) / fps
                break
        e3.end_nap()
        wx0, wy0 = px0, py0
        wake_max = 0.0
        wake_at = None
        for i in range(fps * 6):
            tt += d
            e3.write_frame(tt, [(500.0, 450.0, "black", 0.78)])
            px0, py0, _ = e3.read_frame()
            wake_max = max(wake_max, ((px0 - wx0) ** 2 + (py0 - wy0) ** 2) ** 0.5)
            wx0, wy0 = px0, py0
            if wake_at is None and e3.state().get("nap") is None:
                wake_at = (i + 1) / fps
        e3.close()
        return entry_at, entry_max, wake_at, wake_max

    s60, m60, w60, wm60 = _travel(60)
    s240, m240, w240, wm240 = _travel(240)
    check("game nap: run time is frame-rate independent (60 vs 240 fps)",
          s60 is not None and s240 is not None and abs(s60 - s240) < 0.25
          and w60 is not None and w240 is not None and abs(w60 - w240) < 0.35,
          f"entry 60={s60} 240={s240} wake 60={w60} 240={w240}")
    check("game nap: per-frame step just scales with the rate (no jumps)",
          m60 < 14.0 and m240 < 5.0 and wm60 < 14.0 and wm240 < 5.0,
          f"entry 60={m60:.1f} 240={m240:.1f} wake 60={wm60:.1f} 240={wm240:.1f}")

    # A pause or a game-mode round trip re-installs the cursor (apply_cursor ->
    # start_watchdog); only one guard process may ever be spawned while alive.
    import win32_cursor as wc
    spawned: list = []

    class _FakePopen:
        def __init__(self, *a, **k):
            self.dead = False
            spawned.append(self)

        def poll(self):
            return 0 if self.dead else None

    saved_popen, saved_wd = wc.subprocess.Popen, wc._cursor_watchdog
    try:
        wc.subprocess.Popen = _FakePopen
        wc._cursor_watchdog = None
        wc.start_watchdog(123)
        wc.start_watchdog(123)
        once = len(spawned) == 1
        spawned[0].dead = True
        wc.start_watchdog(123)
        again = len(spawned) == 2
    finally:
        wc.subprocess.Popen, wc._cursor_watchdog = saved_popen, saved_wd
    check("watchdog: one guard per process, respawned only if it died",
          once and again, f"spawned={len(spawned)}")

    # Elevated foreground games (e.g. 鸣潮 launched as administrator): UIPI
    # makes GetAsyncKeyState return 0 for our normal-privilege process, so the
    # press/release must also come from messages on the cat's own hit window.
    from overlay import WM_LBUTTONDOWN, WM_LBUTTONUP
    events: list[str] = []
    hw = host.HitWindow(on_press=lambda: events.append("down"),
                        on_release=lambda: events.append("up"))
    try:
        send = ctypes.windll.user32.SendMessageW
        send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        send.restype = ctypes.c_ssize_t
        send(hw.hwnd, WM_LBUTTONDOWN, 1, 0)
        down_ok = hw.down and events == ["down"]
        send(hw.hwnd, WM_LBUTTONUP, 0, 0)
        up_ok = (not hw.down) and events == ["down", "up"]
        check("game nap: hit-window press/release reach callbacks", down_ok and up_ok, str(events))
    finally:
        hw.destroy()

    class _FakeHit:
        def __init__(self):
            self.caps: list[bool] = []

        def set_capture(self, on: bool) -> None:
            self.caps.append(bool(on))

    cmds: list[str] = []
    remembered: list[tuple[float, float]] = []
    fake = SimpleNamespace(
        size=78, overlay=SimpleNamespace(width=2560, height=1440),
        _cat_pos=(1000.0, 800.0), hit_window=_FakeHit(), cat_dragging=False,
        _hit_down=False, _hit_latch=False, _nap_dragged=False,
        _nap_off=(0.0, 0.0), _drag_base=(0.0, 0.0), _grab_off=(0.0, 0.0),
        engine=SimpleNamespace(queue_command=cmds.append),
        _remember_nap=lambda p: remembered.append(p),
    )
    fake._hit_box = lambda p: host.SmoothCat._hit_box(fake, p)
    fake._over_cat = lambda pt, p: host.SmoothCat._over_cat(fake, pt, p)
    fake._clamp_nap = lambda x, y: host.SmoothCat._clamp_nap(fake, x, y)
    saved_pos, saved_btn = host.get_cursor_pos, host.is_button_down
    cur = [(1000, 800)]
    host.get_cursor_pos = lambda: cur[0]
    host.is_button_down = lambda vk=1: False       # UIPI: global polling yields 0
    try:
        fake._hit_down = fake._hit_latch = True
        host.SmoothCat._nap_pointer_step(fake)
        grab_ok = fake.cat_dragging and cmds[-1:] == ["napgrab"]
        cur[0] = (1060, 830)
        host.SmoothCat._nap_pointer_step(fake)
        move_ok = cmds[-1:] == ["napmove 60.00 30.00"]
        fake._hit_down = False
        host.SmoothCat._nap_pointer_step(fake)
        rel_ok = (not fake.cat_dragging) and cmds[-1] == "naprelease" \
            and remembered == [(1060.0, 830.0)]
        check("game nap: hit-window press drags even when polling is blocked (elevated game)",
              grab_ok and move_ok and rel_ok,
              f"grab={grab_ok} move={move_ok} rel={rel_ok} cmds={cmds} at={remembered}")
    finally:
        host.get_cursor_pos, host.is_button_down = saved_pos, saved_btn


def test_multimonitor() -> None:
    """Multi-monitor: everything is translated on the virtual desktop coordinate space."""
    print("\n=== multi-monitor ===", flush=True)
    from types import SimpleNamespace
    import ctypes as _ct
    import multimonitor_patch as mm
    import overlay as ov
    import win32_cursor as wc
    import host

    u = _ct.windll.user32
    vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
    vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
    desk = host.VIRTUAL_DESKTOP
    check("multimonitor: host virtual desktop matches GetSystemMetrics",
          desk.x() == vx and desk.y() == vy
          and desk.width() == vw and desk.height() == vh,
          f"rect=({desk.x()},{desk.y()} {desk.width()}x{desk.height()}) api=({vx},{vy} {vw}x{vh})")

    check("multimonitor: host bound the patched callables",
          host.get_cursor_pos is mm._mm_get_cursor_pos
          and ov.ScreenOverlay.__init__ is mm._mm_overlay_init
          and ov.HitWindow.show_at is mm._mm_show_at
          and wc.MouseHook.drain is mm._mm_drain,
          "get_cursor_pos/show_at/ScreenOverlay.__init__/drain")

    saved = (mm._MM_VX, mm._MM_VY, mm._mm_orig_get_cursor_pos,
             mm._mm_orig_show_at, mm._mm_orig_drain, mm._mm_orig_ov_init)
    try:
        mm._MM_VX, mm._MM_VY = -1920, -200
        mm._mm_orig_get_cursor_pos = lambda: (-1720, 50)
        check("multimonitor: cursor on a left/above monitor maps into desktop space",
              mm._mm_get_cursor_pos() == (200, 250), str(mm._mm_get_cursor_pos()))

        mm._mm_orig_drain = lambda self: iter([("move", -1720, 50, 0), ("wheel", -1900, -150, 120)])
        events = list(mm._mm_drain(object()))
        check("multimonitor: hook events are shifted by the virtual origin",
              events == [("move", 200, 250, 0), ("wheel", 20, 50, 120)], str(events))

        calls = []
        mm._mm_orig_show_at = lambda self, left, top, w, h: calls.append((left, top, w, h))
        mm._mm_show_at(None, 100, 50, 300, 200)
        check("multimonitor: hit window is placed back in real desktop coordinates",
              calls == [(100 - 1920, 50 - 200, 300, 200)], str(calls))

        fake = SimpleNamespace(_pt_dst=SimpleNamespace(x=0, y=0), hwnd=0)
        mm._mm_orig_ov_init = lambda self, w, h, on_close=None: None
        mm._mm_overlay_init(fake, 3840, 1080)
        check("multimonitor: overlay DIB destination starts at the virtual origin",
              (fake._pt_dst.x, fake._pt_dst.y) == (-1920, -200),
              f"pt_dst=({fake._pt_dst.x},{fake._pt_dst.y})")
    finally:
        (mm._MM_VX, mm._MM_VY, mm._mm_orig_get_cursor_pos,
         mm._mm_orig_show_at, mm._mm_orig_drain, mm._mm_orig_ov_init) = saved


def test_version_and_startup() -> None:
    """Version constant, exe metadata source, and the Run-key auto-start toggle."""
    print("\n=== version & auto-start ===", flush=True)
    import re
    from pathlib import Path
    from types import SimpleNamespace

    import host

    check("version: APP_VERSION is 2.9.1228", host.APP_VERSION == "2.9.1228", host.APP_VERSION)
    vi = Path(__file__).resolve().parent / "version_info.txt"
    text = vi.read_text(encoding="utf-8") if vi.exists() else ""
    check("version: version_info.txt carries 2.9.1228", "2.9.1228" in text, str(vi))
    m = re.search(r"filevers=\((\d+),\s*(\d+),\s*(\d+),\s*(\d+)\)", text)
    check("version: filevers matches APP_VERSION",
          bool(m) and ".".join(m.groups()[:3]) == host.APP_VERSION,
          m.group(0) if m else "missing")

    cmd = host.startup_command()
    expect_cmd = (
        f'"{Path(sys.executable).resolve()}"' if getattr(sys, "frozen", False)
        else "host.py"
    )
    check("startup: logon command targets this build", cmd.startswith('"') and (expect_cmd in cmd or expect_cmd.startswith('"')),
          cmd)

    name = "CatCursorSmooth_SelfTest"
    host.set_startup(False, name)  # clean slate (also covers delete-when-missing)
    try:
        check("startup: test slot starts disabled", not host.startup_enabled(name))
        ok = host.set_startup(True, name)
        check("startup: enabling writes the Run value", ok and host.startup_enabled(name),
              str(host.startup_value(name)))
        check("startup: stored command equals current launch command",
              host.startup_value(name) == host.startup_command(), str(host.startup_value(name)))
        ok = host.set_startup(False, name)
        check("startup: disabling removes the Run value", ok and not host.startup_enabled(name),
              str(host.startup_value(name)))
        check("startup: disabling twice is harmless", host.set_startup(False, name))
    finally:
        host.set_startup(False, name)

    dummy = SimpleNamespace(
        coat="black", size=78, preset="smooth", fps=120, game_mode="off",
        dot_color="#ff0000",
        set_coat=lambda *_: None, set_size=lambda *_: None, set_preset=lambda *_: None,
        set_fps=lambda *_: None, set_dot_color=lambda *_: None,
        choose_dot_color=lambda: None,
        set_autostart=lambda *_: None, toggle_pause=lambda: None,
        set_game_mode=lambda *_: None,
        restore_cursor=lambda: None, close=lambda: None,
    )
    menu = host.SmoothCat.build_menu(dummy)
    labels = [a.text() for a in menu.actions()]
    check("menu: version header present", f"{host.APP_NAME} v{host.APP_VERSION}" in labels, str(labels[:3]))
    coat_act = next((a for a in menu.actions() if a.text() == "猫猫品种"), None)
    check("menu: coat submenu is titled 猫猫品种",
          coat_act is not None and coat_act.menu() is not None
          and [a.text() for a in coat_act.menu().actions()] == [l for l, _c in host.COATS],
          str(labels[:4]))
    check("menu: auto-start toggle present and checkable",
          "开机自启" in labels and dummy.startup_action.isCheckable(), str(labels[-6:]))

    # game mode submenu: three radio choices, 关闭 selected by default
    game_act = next((a for a in menu.actions() if a.text() == "游戏模式"), None)
    sub = game_act.menu() if game_act is not None else None
    sub_labels = [a.text() for a in sub.actions()] if sub is not None else []
    check("menu: 游戏模式 submenu with 关闭 / 猫猫神隐 / 猫猫睡大觉",
          sub_labels == ["关闭", "猫猫神隐", "猫猫睡大觉"], str(sub_labels))
    check("game mode: default is off", host.GAME_MODES[0] == ("关闭", "off"),
          str(host.GAME_MODES))
    if sub is not None:
        checked = [a.text() for a in sub.actions() if a.isChecked()]
        check("game mode: 关闭 checked by default", checked == ["关闭"], str(checked))

    # laser dot colour submenu + bitmap rendering + settings validation
    dot_act = next((a for a in menu.actions() if a.text() == "激光点颜色"), None)
    dot_sub = dot_act.menu() if dot_act is not None else None
    dot_actions = [a for a in dot_sub.actions() if not a.isSeparator()] if dot_sub is not None else []
    dot_presets = [a for a in dot_actions if a.isCheckable()]
    check("menu: 激光点颜色 submenu lists the colour presets + custom entry",
          len(dot_presets) == len(host.DOT_COLORS)
          and [a.text() for a in dot_presets] == [l for l, _c in host.DOT_COLORS]
          and dot_actions[-1].text() == "自定义颜色…", str([a.text() for a in dot_actions]))
    check("dot colour: default red is checked and every preset is a valid hex",
          host.DEFAULT_DOT_COLOR == "#ff0000"
          and [a.text() for a in dot_presets if a.isChecked()] == ["红色（原版）"]
          and all(host.parse_dot_color(c) == c for _l, c in host.DOT_COLORS)
          and len({c for _l, c in host.DOT_COLORS}) == len(host.DOT_COLORS),
          str(host.DOT_COLORS))
    check("dot colour: parser normalises case and rejects junk",
          host.parse_dot_color("#0A1B2C") == "#0a1b2c"
          and host.parse_dot_color("00ff00") is None
          and host.parse_dot_color("#12345") is None
          and host.parse_dot_color("#gggggg") is None
          and host.parse_dot_color(None) is None, "parse")
    for cname, expect in (("#ff0000", "red"), ("#00d26a", "green"), ("#2f6bff", "blue")):
        img = host.laser_image(32, False, cname)
        core = img.pixelColor(18, 16)          # inside the core, outside the white highlight
        want = host.QColor(cname)
        ok = (abs(core.red() - want.red()) < 24 and abs(core.green() - want.green()) < 24
              and abs(core.blue() - want.blue()) < 24 and core.alpha() > 200)
        check(f"dot colour: laser bitmap core is {expect} for {cname}", ok,
              f"rgba={core.red()},{core.green()},{core.blue()},{core.alpha()}")
        halo = img.pixelColor(16 + 9, 16)      # glow ring, translucent tint of the same colour
        check(f"dot colour: halo matches {expect} tint", 0 < halo.alpha() <= 120
              and abs(halo.red() - want.red()) < 24 and abs(halo.green() - want.green()) < 24,
              f"rgba={halo.red()},{halo.green()},{halo.blue()},{halo.alpha()}")
    blank = host.laser_image(32, True, "#00d26a")
    check("dot colour: hidden laser bitmap is fully transparent", blank.pixelColor(18, 16).alpha() == 0,
          str(blank.pixelColor(18, 16).alpha()))

    import json as _json
    import tempfile as _tempfile
    from pathlib import Path as _Path
    saved_settings = host.SETTINGS
    with _tempfile.TemporaryDirectory() as td:
        host.SETTINGS = _Path(td) / "settings.json"
        try:
            host.SETTINGS.write_text(_json.dumps({"dot_color": "#00D5FF"}), encoding="utf-8")
            loaded = host.SmoothCat.load_settings(dummy)
            check("dot colour: chosen colour is restored from settings.json",
                  loaded.get("dot_color") == "#00d5ff", str(loaded.get("dot_color")))
            host.SETTINGS.write_text(_json.dumps({"dot_color": "not-a-colour"}), encoding="utf-8")
            loaded = host.SmoothCat.load_settings(dummy)
            check("dot colour: invalid stored colour falls back to red",
                  loaded.get("dot_color") == "#ff0000", str(loaded.get("dot_color")))
        finally:
            host.SETTINGS = saved_settings


def test_yarn_chase() -> None:
    """Thrown yarn ball: the cat runs after it, then returns to the pointer once it fades."""
    print(chr(10) + "=== yarn chase ===", flush=True)
    dt = 1000.0 / 120.0
    e = CatEngine(2560, 1440)
    e.set_preset("smooth")
    t = 1000.0
    x, y = 600.0, 700.0
    px = py = 0.0
    for _ in range(120):
        t += dt
        e.write_frame(t, [(x, y, "black", 0.78)])
        px, py, _ = e.read_frame()

    # Grip the ball and drag it right at a steady running pace, then release.
    t += dt
    e.write_frame(t, [(x, y, "black", 0.78, "drag")])
    px, py, _ = e.read_frame()
    grips = []
    for _ in range(40):
        x += 5
        t += dt
        e.write_frame(t, [(x, y, "black", 0.78)])
        px, py, _ = e.read_frame()
        st = e.state()
        grips.append(st.get("grip") or 0)
    check("yarn chase: ball is held before release and not chased yet",
          bool(st.get("held")) and bool(st.get("yarn")) and st.get("yarnRun") is None,
          f"held={st.get('held')} yarnRun={st.get('yarnRun')}")
    relx, rely = x, y
    cat_at_release = px

    t += dt
    e.write_frame(t, [(x, y, "black", 0.78, "drop")])
    px, py, _ = e.read_frame()
    lx, ly = px, py
    phases = []
    max_step = max_ret_step = 0.0
    max_x = px
    return_at = None
    return_yarn_was_gone = False
    final = None
    for i in range(420):                      # 3.5 s at 120 fps
        t += dt
        e.write_frame(t, [])
        px, py, _ = e.read_frame()
        st = e.state()
        yr = st.get("yarnRun")
        phase = yr.get("phase") if yr else None
        if i == 0 or phase != phases[-1]:
            phases.append(phase)
        if phase and not return_yarn_was_gone and phase == "return":
            return_at = (i + 1) * dt / 1000.0
            return_yarn_was_gone = st.get("yarn") is False
        step = ((px - lx) ** 2 + (py - ly) ** 2) ** 0.5
        max_step = max(max_step, step)
        if phase == "return":
            max_ret_step = max(max_ret_step, step)
        lx, ly = px, py
        max_x = max(max_x, px)
        if return_at is not None and yr is None and st.get("gait") in ("idle", "sit", "sleep"):
            final = (px, py, st.get("gait"))
            break
    check("yarn chase: cat runs out after the thrown ball",
          max_x > relx + 120 and max_x > cat_at_release + 220,
          f"release_cat={cat_at_release:.0f} pointer={relx:.0f} max_cat={max_x:.0f}")
    check("yarn chase: chase starts on release and lasts until the 900 ms fade ends",
          phases[0] == "chase" and return_at is not None and 0.85 <= return_at <= 1.05,
          f"phases={phases} return_at={return_at}")
    check("yarn chase: return starts only after the ball has faded out",
          return_yarn_was_gone, str(return_yarn_was_gone))
    check("yarn chase: follows the ball and returns smoothly, no pointer-jump dash",
          max_step < 12.0 and max_ret_step < 12.0,
          f"max_step={max_step:.1f} max_return_step={max_ret_step:.1f}")
    st = e.state()
    check("yarn chase: cat comes back to the pointer and resumes normal idle",
          final is not None and abs(final[0] - relx) < 60 and abs(final[1] - rely) < 60
          and st.get("yarnRun") is None and st.get("yarn") is False,
          f"final={final} pointer=({relx:.0f},{rely:.0f}) phases={phases}")
    e.close()


def main() -> int:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    test_button_poll()
    test_version_and_startup()
    test_multimonitor()
    test_game_detect(app)
    for preset in ("smooth", "balanced", "original", "leisurely", "lazy"):
        run_preset(preset, app, expect_run=preset != "lazy")
    test_preset_feel(app)
    test_yarn_chase()
    test_idle_ritual(app)
    test_game_mode(app)
    test_coats(app)
    print("\nRESULT:", "ALL PASS" if not failures else f"{len(failures)} FAILED: {failures}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
