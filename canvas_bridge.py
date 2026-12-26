"""Minimal Canvas 2D -> QPainter bridge for the original CatCursor artwork.

cat.js / yarn.js only use a small subset of Canvas 2D (paths, colors, alpha,
line styles, transforms, clip). Mapping those onto QPainter lets the exact
original artwork run on V8 without Chromium / WebView2 / QtWebEngine.
"""
from __future__ import annotations

import math
import re
from typing import Optional

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QPainter, QPainterPath, QPen, QPolygonF, QTransform

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_RGBA = re.compile(r"^rgba?\(\s*([\d.]+)\s*,\s*([\d.]+)\s*,\s*([\d.]+)\s*(?:,\s*([\d.]+)\s*)?\)$", re.I)


_COLOR_CACHE: dict[str, tuple[int, int, int, float]] = {}
_BRUSH_CACHE: dict[tuple, QBrush] = {}
_PEN_CACHE: dict[tuple, QPen] = {}


def _parse_color(value, alpha: float) -> Optional[QColor]:
    if not isinstance(value, str) or not value:
        return None
    s = value.strip()
    base = _COLOR_CACHE.get(s)
    if base is None:
        m = _RGBA.match(s)
        if m:
            r, g, b = (int(float(m.group(i))) for i in (1, 2, 3))
            a = float(m.group(4)) if m.group(4) else 1.0
        else:
            col = QColor(s)
            if not col.isValid():
                return None
            r, g, b = col.red(), col.green(), col.blue()
            a = col.alphaF()
        base = (max(0, min(255, r)), max(0, min(255, g)), max(0, min(255, b)), a)
        _COLOR_CACHE[s] = base
    a = max(0.0, min(1.0, base[3] * alpha))
    if a <= 0.001:
        return None
    return QColor(base[0], base[1], base[2], int(a * 255 + 0.5))


def _brush(value, alpha: float) -> Optional[QBrush]:
    key = (value, alpha)
    brush = _BRUSH_CACHE.get(key)
    if brush is None:
        col = _parse_color(value, alpha)
        if col is None:
            return None
        brush = QBrush(col)
        if len(_BRUSH_CACHE) > 1024:
            _BRUSH_CACHE.clear()
        _BRUSH_CACHE[key] = brush
    return brush


def _pen(value, alpha: float, width: float, cap: str, join: str) -> Optional[QPen]:
    key = (value, alpha, width, cap, join)
    pen = _PEN_CACHE.get(key)
    if pen is None:
        col = _parse_color(value, alpha)
        if col is None:
            return None
        pen = QPen(col, max(0.1, float(width)))
        pen.setCapStyle(
            Qt.PenCapStyle.RoundCap if cap == "round"
            else Qt.PenCapStyle.SquareCap if cap == "square"
            else Qt.PenCapStyle.FlatCap
        )
        pen.setJoinStyle(
            Qt.PenJoinStyle.RoundJoin if join == "round"
            else Qt.PenJoinStyle.BevelJoin if join == "bevel"
            else Qt.PenJoinStyle.MiterJoin
        )
        if len(_PEN_CACHE) > 512:
            _PEN_CACHE.clear()
        _PEN_CACHE[key] = pen
    return pen


def _mul(A, B):
    """Canvas matrix multiplication: new = current * transform."""
    a1, b1, c1, d1, e1, f1 = A
    a2, b2, c2, d2, e2, f2 = B
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _to_qt(A):
    return QTransform(A[0], A[1], 0.0, A[2], A[3], 0.0, A[4], A[5], 1.0)


class Canvas2D:
    """Draws Canvas 2D path commands onto a QPainter."""

    def __init__(self) -> None:
        self.painter: Optional[QPainter] = None
        self.mat = IDENTITY
        self.path = QPainterPath()
        self.stack: list[tuple] = []
        # id -> QPolygonF for the worker's deduplicated "p" payloads (see node_bridge.js)
        self.poly_cache: dict[int, QPolygonF] = {}
        self.poly_misses = 0   # id-only references whose payload never arrived (should stay 0)

    def learn(self, cmds: list) -> None:
        """Cache inline polygon payloads from a frame that is being discarded
        (an in-flight frame drained before a side-channel command).  Without
        this, later id-only references to those polygons would miss the cache."""
        pcache = self.poly_cache
        QPF = QPointF
        for c in cmds:
            if c[0] == "p":
                n = len(c)
                if n & 1 and n > 3:
                    pts = c[3:]
                    pcache[c[2]] = QPolygonF([QPF(pts[i], pts[i + 1]) for i in range(0, len(pts), 2)])

    def begin_frame(self, painter: QPainter, ox: float = 0.0, oy: float = 0.0) -> None:
        self.painter = painter
        self.mat = (1.0, 0.0, 0.0, 1.0, -float(ox), -float(oy))
        self.path = QPainterPath()
        self.stack = []
        self._apply_transform()
        # Do NOT call painter.setClipping(False) here: the host clips the frame
        # to the region it is about to clear/commit (cat footprint + yarn ball
        # box).  Disabling clipping painted the yarn ball outside that region,
        # where its pixels were never wiped -> frozen leftovers on screen.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    def _apply_transform(self) -> None:
        if self.painter is not None:
            self.painter.setTransform(_to_qt(self.mat), False)

    # --- state ---
    def save(self) -> None:
        self.stack.append(self.mat)
        if self.painter is not None:
            self.painter.save()

    def restore(self) -> None:
        if self.stack:
            self.mat = self.stack.pop()
        if self.painter is not None:
            self.painter.restore()

    def translate(self, x: float, y: float) -> None:
        self.mat = _mul(self.mat, (1.0, 0.0, 0.0, 1.0, float(x), float(y)))
        self._apply_transform()

    def rotate(self, angle: float) -> None:
        c, s = math.cos(angle), math.sin(angle)
        self.mat = _mul(self.mat, (c, s, -s, c, 0.0, 0.0))
        self._apply_transform()

    def scale(self, x: float, y: float) -> None:
        self.mat = _mul(self.mat, (float(x), 0.0, 0.0, float(y), 0.0, 0.0))
        self._apply_transform()

    def transform(self, a: float, b: float, c: float, d: float, e: float, f: float) -> None:
        self.mat = _mul(self.mat, (float(a), float(b), float(c), float(d), float(e), float(f)))
        self._apply_transform()

    def set_transform(self, a: float, b: float, c: float, d: float, e: float, f: float) -> None:
        self.mat = (float(a), float(b), float(c), float(d), float(e), float(f))
        self._apply_transform()

    def reset_transform(self) -> None:
        self.mat = IDENTITY
        self._apply_transform()

    # --- paths ---
    def begin_path(self) -> None:
        self.path = QPainterPath()

    def close_path(self) -> None:
        self.path.closeSubpath()

    def move_to(self, x: float, y: float) -> None:
        self.path.moveTo(float(x), float(y))

    def line_to(self, x: float, y: float) -> None:
        self.path.lineTo(float(x), float(y))

    def quad_to(self, cx: float, cy: float, x: float, y: float) -> None:
        self.path.quadTo(QPointF(cx, cy), QPointF(x, y))

    def bezier_to(self, c1x: float, c1y: float, c2x: float, c2y: float, x: float, y: float) -> None:
        self.path.cubicTo(QPointF(c1x, c1y), QPointF(c2x, c2y), QPointF(x, y))

    def rect(self, x: float, y: float, w: float, h: float) -> None:
        self.path.addRect(float(x), float(y), float(w), float(h))

    def arc(self, cx: float, cy: float, r: float, a0: float, a1: float, ccw: bool = False) -> None:
        r = max(0.0, float(r))
        if r < 1e-6:
            return
        a0, a1 = float(a0), float(a1)
        delta = a1 - a0
        if abs(delta) >= 2 * math.pi - 1e-9:
            a1 = a0 + (2 * math.pi if not ccw else -2 * math.pi)
            delta = a1 - a0
        elif not ccw and delta < 0:
            delta += 2 * math.pi
        elif ccw and delta > 0:
            delta -= 2 * math.pi
        steps = max(4, int(math.ceil(abs(delta) / (math.pi / 24))))
        for i in range(steps + 1):
            ang = a0 + delta * i / steps
            px = cx + r * math.cos(ang)
            py = cy + r * math.sin(ang)
            if i == 0 and self.path.isEmpty():
                self.path.moveTo(px, py)
            else:
                self.path.lineTo(px, py)

    def ellipse(self, cx: float, cy: float, rx: float, ry: float,
                rot: float, a0: float, a1: float, ccw: bool = False) -> None:
        rx, ry = max(0.0, float(rx)), max(0.0, float(ry))
        if rx < 1e-6 or ry < 1e-6:
            return
        a0, a1 = float(a0), float(a1)
        delta = a1 - a0
        if abs(delta) >= 2 * math.pi - 1e-9:
            a1 = a0 + (2 * math.pi if not ccw else -2 * math.pi)
            delta = a1 - a0
        elif not ccw and delta < 0:
            delta += 2 * math.pi
        elif ccw and delta > 0:
            delta -= 2 * math.pi
        cr, sr = math.cos(rot), math.sin(rot)
        steps = max(6, int(math.ceil(abs(delta) / (math.pi / 24))))
        for i in range(steps + 1):
            ang = a0 + delta * i / steps
            ux, uy = rx * math.cos(ang), ry * math.sin(ang)
            px = cx + ux * cr - uy * sr
            py = cy + ux * sr + uy * cr
            if i == 0 and self.path.isEmpty():
                self.path.moveTo(px, py)
            else:
                self.path.lineTo(px, py)

    # --- painting ---
    def fill(self, color, alpha: float, fill_rule: str = "nonzero") -> None:
        if self.painter is None or self.path.isEmpty():
            return
        brush = _brush(color, float(alpha))
        if brush is None:
            return
        self.path.setFillRule(
            Qt.FillRule.OddEvenFill if fill_rule == "evenodd"
            else Qt.FillRule.WindingFill
        )
        self.painter.fillPath(self.path, brush)

    def stroke(self, color, alpha: float, width: float, cap: str, join: str) -> None:
        if self.painter is None or self.path.isEmpty():
            return
        pen = _pen(color, float(alpha), width, cap, join)
        if pen is None:
            return
        self.painter.strokePath(self.path, pen)

    def clip(self, fill_rule: str = "nonzero") -> None:
        if self.painter is not None:
            self.path.setFillRule(
                Qt.FillRule.OddEvenFill if fill_rule == "evenodd"
                else Qt.FillRule.WindingFill
            )
            self.painter.setClipPath(self.path, Qt.ClipOperation.IntersectClip)

    def clear_rect(self, x: float, y: float, w: float, h: float) -> None:
        # The overlay is cleared once per frame by Qt; no-op here.
        pass

    def execute(self, cmds: list) -> None:
        """Replay one frame of serialized Canvas 2D commands from the V8 worker.

        This is the hottest loop in the app (runs every frame at 120+ fps), so it
        avoids per-command method calls and closures: hot ops (curve, polygon,
        line, fill, stroke) are handled inline on local variables, and only rare
        ops (transforms, save/restore, clip, beginPath) call helper methods.
        """
        if self.painter is None:
            return
        path = self.path
        poly: list[QPointF] = []
        npoly = 0
        pcache = self.poly_cache
        QPF = QPointF
        addPolygon = path.addPolygon

        def flush(close: bool = False) -> None:
            nonlocal poly, npoly
            if npoly > 1:
                addPolygon(QPolygonF(poly))
                if close:
                    path.closeSubpath()
            elif npoly == 1:
                # A lone moveTo before curves/arcs must still set the subpath start,
                # otherwise quadTo/arc start from a stale point and draw a huge stray line.
                path.moveTo(poly[0])
            poly = []
            npoly = 0

        for c in cmds:
            op = c[0]
            if op == "q":
                if npoly:
                    flush()
                # 'q' carries one or more merged quads: [a, b, x, y, a, b, x, y, ...]
                for i in range(1, len(c), 4):
                    path.quadTo(c[i], c[i + 1], c[i + 2], c[i + 3])
            elif op == "p":
                if npoly:
                    flush()
                n = len(c)
                if n == 3:
                    qp = pcache.get(c[2])
                    if qp is None:
                        self.poly_misses += 1
                        continue
                elif n & 1:
                    pts = c[3:]
                    qp = QPolygonF([QPF(pts[i], pts[i + 1]) for i in range(0, len(pts), 2)])
                    pcache[c[2]] = qp
                else:
                    pts = c[2:]
                    qp = QPolygonF([QPF(pts[i], pts[i + 1]) for i in range(0, len(pts), 2)])
                addPolygon(qp)
                if c[1]:
                    path.closeSubpath()
            elif op == "l":
                poly.append(QPF(c[1], c[2]))
                npoly += 1
            elif op == "m":
                if npoly:
                    flush()
                poly = [QPF(c[1], c[2])]
                npoly = 1
            elif op == "f":
                if npoly:
                    flush()
                self.fill(c[1], c[2], c[3])
            elif op == "k":
                if npoly:
                    flush()
                self.stroke(c[1], c[2], c[3], c[4], c[5])
            elif op == "B":
                if npoly:
                    flush()
                self.begin_path()
                path = self.path
                addPolygon = path.addPolygon
            elif op == "C":
                if npoly:
                    flush(True)
            elif op == "S":
                if npoly:
                    flush()
                self.save()
            elif op == "R":
                if npoly:
                    flush()
                self.restore()
            elif op == "b":
                if npoly:
                    flush()
                path.cubicTo(c[1], c[2], c[3], c[4], c[5], c[6])
            elif op == "t":
                if npoly:
                    flush()
                self.translate(c[1], c[2])
            elif op == "r":
                if npoly:
                    flush()
                self.rotate(c[1])
            elif op == "z":
                if npoly:
                    flush()
                self.scale(c[1], c[2])
            elif op == "x":
                if npoly:
                    flush()
                self.transform(*c[1:7])
            elif op == "X":
                if npoly:
                    flush()
                self.set_transform(*c[1:7])
            elif op == "Y":
                if npoly:
                    flush()
                self.reset_transform()
            elif op == "a":
                if npoly:
                    flush()
                self.arc(c[1], c[2], c[3], c[4], c[5], c[6])
            elif op == "e":
                if npoly:
                    flush()
                self.ellipse(c[1], c[2], c[3], c[4], c[5], c[6], c[7], c[8])
            elif op == "g":
                if npoly:
                    flush()
                self.rect(c[1], c[2], c[3], c[4])
            elif op == "P":
                if npoly:
                    flush()
                self.clip(c[1])
        if npoly:
            flush()
