"""Run Python's garbage collector on the GUI thread only (0.26).

Python's cyclic collector runs in whichever thread happens to allocate when a threshold is crossed: a worker
thread talking to Ollama, a web search, a voice request. If the cycle it collects holds a Qt widget, Qt destroys
that widget from the wrong thread, and the process can crash with a segmentation fault ("Gaday stopped working").

The guard switches automatic collection off and collects from a QTimer on the GUI thread instead, a generation at
a time, as soon as the same thresholds are crossed. Memory use is unchanged in practice; only the thread differs.
"""
from __future__ import annotations

import gc
import time

from PySide6.QtCore import QObject, QTimer

_guard: "GcGuard | None" = None


class GcGuard(QObject):
    def __init__(self, interval_ms: int = 500, parent=None):
        super().__init__(parent)
        self.threshold = gc.get_threshold()
        self.timer = QTimer(self)
        self.timer.setInterval(interval_ms)
        self.timer.timeout.connect(self.check)
        self.hold_until = 0.0                # 0.80.12: no collection while an animation runs (pause())
        gc.disable()
        self.timer.start()

    def check(self) -> int:
        """Collect the oldest generation whose count passed its threshold; returns the generation or -1."""
        if time.monotonic() < self.hold_until:   # an animation is running: collect at the next tick after it
            return -1
        c0, c1, c2 = gc.get_count()
        t0, t1, t2 = self.threshold
        gen = 2 if c2 > t2 else 1 if c1 > t1 else 0 if c0 > t0 else -1
        if gen >= 0:
            gc.collect(gen)
        return gen

    def stop(self) -> None:
        self.timer.stop()
        gc.enable()


def install(parent=None) -> GcGuard:
    """Install once per process (call on the GUI thread after the QApplication exists)."""
    global _guard
    if _guard is None:
        _guard = GcGuard(parent=parent)
    return _guard


def pause(ms: int) -> None:
    """0.80.12: hold collections for ``ms`` (a full collection can take a few hundred ms and would stop an animation,
    such as the sidebar sliding, halfway)."""
    if _guard is not None:
        _guard.hold_until = max(_guard.hold_until, time.monotonic() + ms / 1000)


def uninstall() -> None:
    global _guard
    if _guard is not None:
        _guard.stop()
        _guard = None
