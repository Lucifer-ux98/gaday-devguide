"""Ollama for Gaday DevGuide, the way Gaday AI handles it (copied from the owner's Dev Guide, vendor/devguide).

* Opening: if Ollama is not running, DevGuide starts the Ollama installed on this PC itself, hidden (``ollama serve``
  through Gaday's EngineManager, in a Windows job, with the lean-memory settings: flash attention and a q8_0 cache, so
  the same graphics card fits a longer context).
* Closing: the models DevGuide loaded are unloaded at once, so the graphics memory is free; and the Ollama DevGuide
  started is stopped. An Ollama it did not start (your own, or Gaday AI's) is never stopped.
* While Gaday AI is open, closing DevGuide leaves Ollama and its models alone: Gaday AI is using them.
"""
from __future__ import annotations

import logging
import os
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger("gdg.ollama")

OLLAMA = "ollama"
LEAN_ENV = {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}       # the same as Gaday AI's default


def lean_env() -> dict:
    env = dict(os.environ)
    for k, v in LEAN_ENV.items():
        env.setdefault(k, v)                       # values you set yourself in Windows win
    return env


def gaday_lock_path() -> Path | None:
    try:
        from app.storage.paths import app_data_dir
        return Path(app_data_dir()) / "gaday.lock"
    except Exception:
        return None


def gaday_running(lock_path: Path | None = None, pid_alive: Callable[[int], bool] | None = None) -> bool:
    """Gaday AI is open: its single-instance lock names a process that is still alive. The lock is only read, never
    taken, so a Gaday starting at that moment is not disturbed."""
    lock_path = lock_path if lock_path is not None else gaday_lock_path()
    if lock_path is None or not lock_path.exists():
        return False
    pid = lock_pid(lock_path)
    if not pid:
        return False
    if pid_alive is None:
        def pid_alive(p: int) -> bool:
            try:
                import psutil
                if not psutil.pid_exists(p):
                    return False
                name = psutil.Process(p).name().lower()
                return "gaday" in name or "python" in name
            except Exception:
                return False
    return pid_alive(int(pid))


def lock_pid(lock_path: Path) -> int:
    """The process id written in a Qt lock file (Qt's own reader first; its answer is (pid, host, app), or with a
    leading ok flag in some versions; then the file's first line)."""
    try:
        from PySide6.QtCore import QLockFile
        info = QLockFile(str(lock_path)).getLockInfo()
        nums = [x for x in (info if isinstance(info, tuple) else ()) if isinstance(x, int) and not isinstance(x, bool)]
        if nums and nums[0] > 0:
            return nums[0]
    except Exception:
        pass
    try:
        first = lock_path.read_text(encoding="utf-8", errors="ignore").splitlines()[0].strip()
        return int(first) if first.isdigit() else 0
    except (OSError, IndexError, ValueError):
        return 0


class OllamaLife:
    def __init__(self, client, engines=None, *, gaday_open: Callable[[], bool] = gaday_running):
        self.client = client
        if engines is None:
            from app.backend.engines import EngineManager
            engines = EngineManager()
        self.engines = engines
        self.gaday_open = gaday_open
        self.started_here = False
        self.used: set[str] = set()                # models DevGuide asked for

    def ensure(self, wait_seconds: float = 30.0) -> bool:
        """Ollama answers; started hidden by the Dev Guide if it was not running."""
        if self.client.is_reachable():
            return True
        self.client.launcher = lambda argv: self.engines.launch(OLLAMA, argv, env=lean_env())
        ok = self.client.start_service(wait_seconds=wait_seconds)
        self.started_here = bool(self.engines.started(OLLAMA))
        if self.started_here:
            log.info("DevGuide started Ollama")
        return ok

    def use(self, *models: str) -> None:
        self.used.update(m for m in models if m)

    def close(self) -> dict:
        """Unload DevGuide's models and stop the Ollama it started, unless Gaday AI is open."""
        out = {"unloaded": [], "stopped": False, "left_for_gaday": False}
        try:
            if self.gaday_open():
                out["left_for_gaday"] = True
                return out
        except Exception:
            pass
        if self.started_here or self.used:
            try:
                loaded = {m.name for m in self.client.running_models()}
            except Exception:
                loaded = set()
            for m in sorted(self.used):
                if m in loaded or (m + ":latest") in loaded:
                    try:
                        self.client.unload_model(m)
                        out["unloaded"].append(m)
                    except Exception:
                        log.warning("could not unload %s", m)
        if self.started_here:
            try:
                self.engines.stop_all()
                out["stopped"] = True
            except Exception:
                log.exception("could not stop Ollama")
        return out
