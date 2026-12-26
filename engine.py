"""Runs the original CatCursor JS artwork on Node/V8 and replays Canvas 2D onto QPainter."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Iterable

from PyQt6.QtGui import QPainter

from canvas_bridge import Canvas2D

try:  # ~3x faster than stdlib json on the ~55 KB frame payload
    import orjson as _orjson
    _loads = _orjson.loads
except Exception:  # pragma: no cover - fallback keeps dev runs working
    _loads = json.loads

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))


class CatEngine:
    def __init__(self, width: int, height: int, on_status: Callable[[str], None] | None = None):
        self.width, self.height = width, height
        self.on_status = on_status or (lambda msg: None)
        self.canvas = Canvas2D()
        self._queued_oks = 0
        self._frame_pending = False
        self._cmds: list[str] = []        # side-channel lines written with the next frame
        self.last_cmds: list = []
        self.last_yarn_rect: tuple[int, int, int, int] | None = None
        bundled_node = ROOT / "node.exe"
        if not bundled_node.exists():
            bundled_node = ROOT.parent / "node.exe"
        node = str(bundled_node) if bundled_node.exists() else (shutil.which("node") or "node")
        # CREATE_NO_WINDOW: node.exe is a console app; without this Windows pops a
        # black console window for the worker and closing it kills the cat.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
        self.proc = subprocess.Popen(
            [node, str(ROOT / "node_bridge.js")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", bufsize=1,
            creationflags=flags, close_fds=True, cwd=str(ROOT),
        )
        try:
            self._line(f"v {int(width)} {int(height)}")
        except Exception:
            self.close()
            raise

    def _read(self, expected: str) -> str:
        while True:
            line = self.proc.stdout.readline()
            if not line:
                err = self.proc.stderr.read() if self.proc.stderr else ""
                raise RuntimeError("V8 worker exited: " + err[:800])
            line = line.rstrip("\n")
            if line.startswith("STATUS "):
                self.on_status(line[7:])
            elif line.startswith("ERR "):
                raise RuntimeError("V8 worker error: " + line[4:])
            elif line.startswith(expected + " "):
                return line[len(expected) + 1:]
            elif line == expected:
                return ""

    def _line(self, text: str) -> str:
        assert self.proc.stdin is not None
        self._drain_frame()
        self._cmds.clear()
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()
        return self._read("OK")

    @property
    def frame_pending(self) -> bool:
        """True while a request was sent and its FRAME has not been consumed yet."""
        return self._frame_pending

    def _drain_frame(self) -> None:
        """Discard an in-flight frame response (used before side-channel commands)."""
        if not self._frame_pending:
            return
        for _ in range(self._queued_oks):
            self._read("OK")
        raw = self._read("FRAME")
        self._queued_oks = 0
        self._frame_pending = False
        # Keep the polygon cache in sync even though this frame is not replayed:
        # the worker only sends a payload the first time its id is used.
        try:
            parts = raw.split(" ", 3)
            if len(parts) == 4:
                self.canvas.learn(_loads(parts[3]))
        except Exception:
            pass

    def set_viewport(self, width: int, height: int) -> None:
        self.width, self.height = width, height
        self._line(f"v {int(width)} {int(height)}")

    def set_bounds(self, width: int, height: int) -> None:
        self._line(f"b {int(width)} {int(height)}")

    def input(self, x: float, y: float, coat: str, scale: float,
              action: str = "", dx: int = 0, dy: int = 0) -> None:
        self._line(f"i {x} {y} {coat} {scale} {action or '-'} {dx} {dy}")

    def set_preset(self, preset: str) -> None:
        self._line(f"p {preset}")

    def stop_cat(self) -> None:
        self._line("stop")

    def queue_command(self, text: str) -> None:
        """Queue a side-channel worker command; it is flushed with the next frame.

        Used by game-mode dragging, where a request must ride along with the
        pipelined frame instead of draining it (a blocking _line() here would
        stall the V8/Qt overlap).
        """
        self._cmds.append(text)

    def start_nap(self, x: float, y: float) -> None:
        self._line("nap %.1f %.1f" % (float(x), float(y)))

    def end_nap(self) -> None:
        self._line("napend")

    def trace(self) -> list:
        assert self.proc.stdin is not None
        self._drain_frame()
        self.proc.stdin.write("trace\n")
        self.proc.stdin.flush()
        return json.loads(self._read("TRACE") or "[]")

    def state(self) -> dict:
        assert self.proc.stdin is not None
        self._drain_frame()
        self.proc.stdin.write("s\n")
        self.proc.stdin.flush()
        data = ""
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError("V8 worker exited")
            line = line.rstrip("\n")
            if line.startswith("STATE "):
                data = line[6:]
            elif line.startswith("STATUS "):
                self.on_status(line[7:])
            elif line.startswith("ERR "):
                raise RuntimeError("V8 worker error: " + line[4:])
            elif line == "OK":
                return json.loads(data or "{}")

    def write_frame(self, now_ms: float, inputs: Iterable[tuple] = ()) -> None:
        """Send pending inputs + one tick request; do NOT wait for the frame.

        Call complete_frame() to consume the result. Splitting write from read
        lets the host overlap V8's tick with Qt's replay of the previous frame
        (pipelined rendering): each frame costs max(V8, Qt) instead of V8 + Qt.
        """
        assert self.proc.stdin is not None
        lines = []
        count = 0
        for item in inputs:
            x, y, coat, scale = item[:4]
            action = (item[4] if len(item) > 4 else "") or "-"
            dx = item[5] if len(item) > 5 else 0
            dy = item[6] if len(item) > 6 else 0
            lines.append(f"i {x} {y} {coat} {scale} {action} {dx} {dy}")
            count += 1
        if self._cmds:
            lines.extend(self._cmds)
            self._cmds.clear()
        lines.append(f"t {float(now_ms)}")
        if self._frame_pending:  # previous result never consumed: drop it first
            self._drain_frame()
        self.proc.stdin.write("\n".join(lines) + "\n")
        self.proc.stdin.flush()
        self._queued_oks = count
        self._frame_pending = True

    def read_frame(self) -> tuple[float, float, list]:
        """Read the FRAME requested by write_frame(); returns (x, y, cmds)."""
        if not self._frame_pending:
            raise RuntimeError("read_frame called without a pending request")
        for _ in range(self._queued_oks):
            self._read("OK")
        self._queued_oks = 0
        self._frame_pending = False
        px, py, yr_s, raw = self._read("FRAME").split(" ", 3)
        cmds = _loads(raw)
        self.last_cmds = cmds
        if yr_s and yr_s != "-":
            try:
                self.last_yarn_rect = tuple(int(v) for v in yr_s.split(","))  # type: ignore[assignment]
            except ValueError:
                self.last_yarn_rect = None
        else:
            self.last_yarn_rect = None
        return float(px), float(py), cmds

    def draw_frame(self, painter: QPainter, cmds: list,
                   offset: tuple[float, float] = (0.0, 0.0)) -> None:
        self.canvas.begin_frame(painter, offset[0], offset[1])
        self.canvas.execute(cmds)

    def complete_frame(self, painter: QPainter, offset: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
        """Wait for the FRAME requested by write_frame() and replay it onto painter."""
        px, py, cmds = self.read_frame()
        self.draw_frame(painter, cmds, offset)
        return px, py

    def render(self, painter: QPainter, now_ms: float,
               inputs: Iterable[tuple] = (),
               offset: tuple[float, float] = (0.0, 0.0)) -> tuple[float, float]:
        """Synchronous single-frame render (write + wait + replay)."""
        self.write_frame(now_ms, inputs)
        return self.complete_frame(painter, offset)

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.terminate()
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
