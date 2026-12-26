"""Fake 'game' window used by game_e2e.py (separate process).

    python _fake_game.py [--windowed]

Windowed mode is used together with a copy of python.exe renamed to a
game-like executable (FakeGame-Win64-Shipping.exe) so the windowed-game
detection path is exercised for real.
"""
import ctypes
import sys

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QApplication, QWidget


class Game(QWidget):
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(18, 28, 38))
        p.end()


windowed = "--windowed" in sys.argv
app = QApplication(sys.argv)
flags = Qt.WindowType.Window if windowed else Qt.WindowType.FramelessWindowHint
g = Game(None, flags)
g.setWindowTitle("FakeGame")
if windowed:
    g.setGeometry(260, 180, 1040, 640)          # ordinary window, NOT fullscreen
    g.show()
else:
    g.setGeometry(app.primaryScreen().geometry())
    g.showFullScreen()
g.raise_()
g.activateWindow()
u = ctypes.windll.user32
u.GetForegroundWindow.restype = ctypes.c_void_p
hwnd = int(g.winId())
# A background-launched process may not call SetForegroundWindow directly;
# a synthetic ALT tap lifts Windows' foreground lock for this call. Retry a
# little: the shell sometimes re-grabs focus right after a window appears.
import time as _time
ok = False
for _try in range(12):
    u.keybd_event(0x12, 0, 0, 0)
    u.SetForegroundWindow(hwnd)
    u.BringWindowToTop(hwnd)
    app.processEvents()
    _time.sleep(0.12)
    u.keybd_event(0x12, 0, 2, 0)
    if int(u.GetForegroundWindow() or 0) == hwnd:
        ok = True
        break
print("fg", ok, flush=True)
print("ready", g.width(), g.height(), flush=True)
sys.exit(app.exec())
