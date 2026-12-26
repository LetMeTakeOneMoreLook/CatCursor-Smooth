"""Detect whether a game is running in the foreground (for "game mode").

Coverage ("只要是游戏都生效")
----------------------------
A game is recognised by any of:
  * a known game platform launcher is an ancestor of the foreground process
    (Steam, Epic, WeGame, Battle.net, EA, Ubisoft, GOG, Riot, ...) - this catches
    every store game, windowed or fullscreen;
  * the executable lives in a game directory (\\steamapps\\common\\, \\Epic Games\\,
    \\XboxGames\\, \\WindowsApps\\, \\Riot Games\\, \\Games\\, ...) or is a known
    game / emulator executable, including Unreal's "*-Shipping.exe" builds;
  * the foreground window covers its whole monitor and is not the shell, a
    browser or a media player (catches unknown indie games in borderless mode).

Anti-cheat friendliness
-----------------------
Detection is passive and read-only: GetForegroundWindow / GetWindowRect /
MonitorFromWindow, a Toolhelp process list for parent pids, and
OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION) + QueryFullProcessImageNameW
to read the executable name (the same access Task Manager uses).  It never
reads or writes game memory, never installs hooks, never injects input and
never opens the game process with VM_READ / VM_WRITE rights.
"""
from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
try:
    dwmapi = ctypes.WinDLL("dwmapi")
except Exception:  # pragma: no cover - very old Windows
    dwmapi = None

GWL_EXSTYLE = -20
GA_ROOT = 2
MONITOR_DEFAULTTONEAREST = 2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
DWMWA_CLOAKED = 14
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

# Shell / system surfaces that legitimately cover the whole screen.
SHELL_CLASSES = {
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "windows.ui.core.corewindow", "multitaskingviewframe", "foregroundstaging",
    "applicationmanager_desktopshellwindow", "syslistview32", "shelltabwindowclass",
}
# Fullscreen apps that are not games: shell + system, browsers, media players,
# and our own processes.
NOT_GAME_EXES = {
    "explorer.exe", "catcursorsmooth.exe", "node.exe",
    "consent.exe", "lockapp.exe", "startmenuexperiencehost.exe", "searchhost.exe",
    "shellexperiencehost.exe",
    "chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe",
    "iexplore.exe", "360se.exe", "360chrome.exe", "qqbrowser.exe", "sogouexplorer.exe",
    "vlc.exe", "mpv.exe", "potplayermini.exe", "potplayermini64.exe", "potplayer.exe",
    "mpc-hc.exe", "mpc-hc64.exe", "mpc-be.exe", "mpc-be64.exe", "wmplayer.exe",
    "music.ui.exe", "video.ui.exe", "photos.exe",
}
# Processes whose descendants are games (the store/launcher that started them).
KNOWN_GAME_LAUNCHERS = {
    "steam.exe", "epicgameslauncher.exe", "wegame.exe", "tcls.exe",
    "battle.net.exe", "origin.exe", "eaapp.exe", "eadesktop.exe",
    "uplay.exe", "ubisoftconnect.exe", "upc.exe",
    "riotclientservices.exe", "leagueclient.exe", "leagueclientux.exe", "riotclientux.exe",
    "goggalaxy.exe", "galaxyclient.exe", "xboxpcapp.exe", "gamingapp.exe",
    "microsoftgamingapp.exe", "hoyoplay.exe", "hyp.exe",
    "minecraftlauncher.exe", "modrinth app.exe", "curseforge.exe",
}
# Executables that are games/emulators by themselves (windowed or not).
KNOWN_GAME_EXES = {
    # emulators / console front-ends
    "rpcs3.exe", "pcsx2.exe", "pcsx2-qt.exe", "pcsx2-qtx64.exe", "pcsx2-qtx64-avx2.exe",
    "yuzu.exe", "ryujinx.exe", "cemu.exe", "dolphin.exe", "dolphinqt.exe",
    "retroarch.exe", "ppssppwindows.exe", "ppssppwindows64.exe", "ppsspp.exe",
    "xemu.exe", "xenia.exe", "xenia_canary.exe", "citra.exe", "citra-qt.exe",
    "melonds.exe", "azahar.exe", "vita3k.exe", "shadps4.exe", "flycast.exe",
    "duckstation-qt-x64-release.exe", "duckstation-qt-x64-releaseltcg.exe",
    "dosbox.exe", "dosbox-x.exe", "scummvm.exe", "mame.exe",
    # popular titles (covers installs outside the usual folders)
    "league of legends.exe", "valorant.exe", "valorant-win64-shipping.exe",
    "dota2.exe", "cs2.exe", "csgo.exe", "overwatch.exe", "r5apex.exe", "r5apex_dx12.exe",
    "tslgame.exe", "pubg.exe", "gta5.exe", "gtav.exe", "rdr2.exe", "eldenring.exe",
    "cyberpunk2077.exe", "bg3.exe", "bg3_dx11.exe", "witcher3.exe", "skyrimse.exe",
    "fallout4.exe", "genshinimpact.exe", "yuanshen.exe", "starrail.exe",
    "zenlesszonezero.exe", "yysls.exe", "narakabladepoint.exe",
    "terraria.exe", "tmodloader.exe", "stardew valley.exe", "among us.exe",
    "hollow_knight.exe", "hades.exe", "hades2.exe", "deadcells.exe",
    "slaythespire.exe", "cuphead.exe", "rocketleague.exe", "fall guys.exe",
    "rustclient.exe", "rust.exe", "hl2.exe", "left4dead2.exe",
}
# Directories that only hold games.
GAME_PATH_HINTS = (
    "\\steamapps\\common\\", "\\steamapps\\workshop\\", "\\steam library\\",
    "\\epic games\\", "\\gog games\\", "\\gog galaxy\\games\\",
    "\\ubisoft game launcher\\games\\", "\\origin games\\", "\\ea games\\",
    "\\battle.net\\", "\\wegameapps\\", "\\xboxgames\\", "\\windowsapps\\",
    "\\riot games\\", "\\minecraft\\", "\\games\\", "\\game\\",
)
# Unreal Engine packaged builds end with this suffix (shipping = game build).
GAME_EXE_SUFFIXES = ("-win64-shipping.exe", "-win32-shipping.exe", "-shipping.exe")


class RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", RECT),
                ("rcWork", RECT), ("dwFlags", wintypes.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetForegroundWindow.argtypes = []
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.MonitorFromWindow.restype = wintypes.HMONITOR
user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32FirstW.restype = wintypes.BOOL
kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
kernel32.Process32NextW.restype = wintypes.BOOL
if dwmapi is not None:
    dwmapi.DwmGetWindowAttribute.argtypes = [
        wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
    ]
    dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long


def exe_is_game(name: str, extra_excluded: tuple[str, ...] = ()) -> bool:
    """True when this executable name is not on the non-game deny list."""
    n = (name or "").strip().lower()
    if not n:
        return False
    if n in NOT_GAME_EXES or n in extra_excluded:
        return False
    return True


def is_game_process(exe: str, path: str = "") -> bool:
    """Pure classifier: does this executable look like a game/emulator?"""
    n = (exe or "").strip().lower()
    p = (path or "").replace("/", "\\").lower()
    if not n:
        return False
    if not exe_is_game(n):
        return False
    if n in KNOWN_GAME_EXES:
        return True
    if any(n.endswith(sfx) for sfx in GAME_EXE_SUFFIXES):
        return True
    if p and any(h in p for h in GAME_PATH_HINTS):
        return True
    return False


_snapshot_cache: tuple[float, dict[int, tuple[int, str]]] = (0.0, {})


def _process_table(max_age: float = 1.5) -> dict[int, tuple[int, str]]:
    """pid -> (parent pid, exe name) via a Toolhelp snapshot (no handles opened)."""
    global _snapshot_cache
    now = time.monotonic()
    ts, table = _snapshot_cache
    if table and 0.0 <= now - ts < max_age:
        return table
    table = {}
    try:
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap and snap != INVALID_HANDLE_VALUE:
            try:
                pe = PROCESSENTRY32W()
                pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)
                ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
                while ok:
                    table[int(pe.th32ProcessID)] = (
                        int(pe.th32ParentProcessID), pe.szExeFile.lower())
                    ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
            finally:
                kernel32.CloseHandle(snap)
    except Exception:
        pass
    if table:
        _snapshot_cache = (now, table)
    return table


_path_cache: dict[int, str] = {}


def _exe_path(pid: int) -> str:
    """Full image path with PROCESS_QUERY_LIMITED_INFORMATION (read-only, least privilege).

    Cached per pid so a running game's process handle is opened at most once.
    """
    pid = int(pid)
    cached = _path_cache.get(pid)
    if cached is not None:
        return cached
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        size = wintypes.DWORD(len(buf))
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            path = buf.value.replace("/", "\\").lower()
            if len(_path_cache) > 128:
                _path_cache.clear()
            _path_cache[pid] = path
            return path
        return ""
    finally:
        kernel32.CloseHandle(h)


def _exe_name(pid: int, path: str = "") -> str:
    p = path or _exe_path(pid)
    if p:
        return p.rsplit("\\", 1)[-1]
    return _process_table().get(int(pid), (0, ""))[1]


def _has_launcher_ancestor(pid: int) -> bool:
    """True when a store/emulator launcher started this process."""
    table = _process_table()
    cur = int(pid)
    for _ in range(8):
        info = table.get(cur)
        if info is None:
            return False
        ppid = info[0]
        if ppid in (0, cur) or ppid not in table:
            return False
        if table[ppid][1] in KNOWN_GAME_LAUNCHERS:
            return True
        cur = ppid
    return False


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value.lower()


def _window_pid(hwnd) -> int:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _covers_monitor(hwnd) -> bool:
    """True if the window rectangle covers the whole monitor it sits on."""
    r = RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return False
    hmon = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
    if not hmon:
        return False
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        return False
    m = mi.rcMonitor
    if m.right <= m.left or m.bottom <= m.top:
        return False
    tol = 2
    return (r.left <= m.left + tol and r.top <= m.top + tol
            and r.right >= m.right - tol and r.bottom >= m.bottom - tol)


def _is_cloaked(hwnd) -> bool:
    if dwmapi is None:
        return False
    val = wintypes.DWORD(0)
    hr = dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(val),
                                      ctypes.sizeof(val))
    return hr == 0 and val.value != 0


def game_active(self_pid: int | None = None,
                extra_excluded: tuple[str, ...] = ()) -> bool:
    """True when the foreground window belongs to a game (any window mode)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    if not user32.IsWindowVisible(root) or user32.IsIconic(root):
        return False
    if _class_name(root) in SHELL_CLASSES:
        return False
    pid = _window_pid(root)
    me = os.getpid() if self_pid is None else int(self_pid)
    if pid == me:
        return False
    path = _exe_path(pid)
    exe = _exe_name(pid, path)
    if not exe_is_game(exe, extra_excluded):
        return False
    if is_game_process(exe, path):
        return True
    if _has_launcher_ancestor(pid):
        return True
    if _is_cloaked(root):
        return False
    return _covers_monitor(root)


# Backwards-compatible alias (older tests / callers).
game_is_fullscreen = game_active


def foreground_info() -> dict:
    """Diagnostic snapshot of the current foreground window (for tests/logs)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return {"hwnd": 0}
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    pid = _window_pid(root)
    path = _exe_path(pid)
    exe = _exe_name(pid, path)
    return {
        "hwnd": int(root), "class": _class_name(root), "pid": pid, "exe": exe,
        "path": path, "game_proc": is_game_process(exe, path),
        "launcher": _has_launcher_ancestor(pid),
        "fullscreen": _covers_monitor(root),
        "visible": bool(user32.IsWindowVisible(root)),
    }
