"""Gaday runs its two engines for the person (0.21; voice engine 0.27): Ollama (the language models) and Gaday's own voice
engine (app/voice/engine/server.py: OmniVoice, Whisper, Parakeet, NLLB).

  * When Gaday opens and Ollama is installed but not running, Gaday starts ``ollama serve`` in the background (no window).
  * The first time voice is needed (Speak, Hands-free, Read aloud, Dictation), Gaday starts its voice engine (no window).
  * When Gaday closes, it stops exactly the engines it started, with everything they started. An Ollama the person
    started themselves is never touched; the voice engine is always Gaday's own and always stops with it.
  * If Gaday crashes, Windows still ends them: each engine Gaday starts is put in a Job Object with KILL_ON_JOB_CLOSE.

Settings → Engines turns starting and stopping Ollama off.

Everything that touches Windows (job objects, window handles) is injectable, so the logic is tested on any OS.
"""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Callable

log = logging.getLogger("gaday.engines")

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NEW_CONSOLE = 0x00000010
STARTF_USESHOWWINDOW = 0x00000001
SW_HIDE, SW_SHOW, SW_SHOWMINNOACTIVE = 0, 5, 7
WM_CLOSE = 0x0010

OLLAMA, VOICE = "ollama", "voice"
LABELS = {OLLAMA: "Ollama", VOICE: "Gaday voice engine"}


# ------------------------------------------------------------------------------------------- Windows windows
class Win32Windows:
    """Top-level windows of a set of processes: find, hide, show, ask to close. A no-op off Windows."""

    def __init__(self):
        self.ok = sys.platform == "win32"
        if self.ok:
            import ctypes
            from ctypes import wintypes
            self.ct, self.wt = ctypes, wintypes
            self.u = ctypes.WinDLL("user32", use_last_error=True)                   # type: ignore[attr-defined]
            self.proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            self.u.EnumWindows.argtypes = [self.proc, wintypes.LPARAM]
            self.u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            self.u.GetWindowThreadProcessId.restype = wintypes.DWORD
            self.u.IsWindowVisible.argtypes = [wintypes.HWND]
            self.u.GetWindow.argtypes = [wintypes.HWND, ctypes.c_uint]
            self.u.GetWindow.restype = wintypes.HWND
            self.u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            self.u.PostMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, wintypes.WPARAM, wintypes.LPARAM]

    def windows_of(self, pids: set[int], visible_only: bool = True) -> list[int]:
        if not self.ok or not pids:
            return []
        found: list[int] = []

        def cb(hwnd, _lp):
            pid = self.wt.DWORD()
            self.u.GetWindowThreadProcessId(hwnd, self.ct.byref(pid))
            if pid.value in pids and self.u.GetWindow(hwnd, 4) in (None, 0) and (not visible_only or self.u.IsWindowVisible(hwnd)):
                found.append(int(hwnd))                                           # GW_OWNER == 4: only real top-level windows
            return True
        self.u.EnumWindows(self.proc(cb), 0)
        return found

    def show(self, hwnd: int, cmd: int) -> None:
        if self.ok:
            self.u.ShowWindow(hwnd, cmd)

    def close(self, hwnd: int) -> None:
        if self.ok:
            self.u.PostMessageW(hwnd, WM_CLOSE, 0, 0)


def process_tree(pid: int) -> set[int]:
    try:
        import psutil
        p = psutil.Process(pid)
        return {pid} | {c.pid for c in p.children(recursive=True)}
    except Exception:
        return {pid}


def started_from(folder: str, since: float) -> set[int]:
    """Processes whose program lives in ``folder`` and that began after ``since``. Some installers start apps through a
    small launcher that starts the real program and exits at once; this finds the real one."""
    try:
        import os
        import psutil
    except ImportError:                                                        # pragma: no cover
        return set()
    root = os.path.normcase(os.path.abspath(folder)) + os.sep
    out = set()
    for p in psutil.process_iter(["exe", "create_time"]):
        try:
            exe, ct = p.info.get("exe"), p.info.get("create_time") or 0
            if exe and ct >= since - 1 and os.path.normcase(os.path.abspath(exe)).startswith(root):
                out.add(p.pid)
        except Exception:
            continue
    return out


def _alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except Exception:
        return False


def kill_pids(pids: set[int]) -> None:
    """End these processes (and anything they started since). Already-ended ones are skipped."""
    try:
        import psutil
    except ImportError:                                                        # pragma: no cover - psutil is a dependency
        return
    procs = []
    for pid in pids:
        try:
            p = psutil.Process(pid)
            procs += p.children(recursive=True) + [p]
        except psutil.Error:
            pass
    for p in procs:
        try:
            p.kill()
        except psutil.Error:
            pass
    psutil.wait_procs(procs, timeout=5)


# --------------------------------------------------------------------------------------------------- manager
@dataclass
class Running:
    name: str
    proc: subprocess.Popen
    job: object | None
    hidden: bool
    hidden_windows: list[int] = field(default_factory=list)
    folder: str = ""
    since: float = 0.0


class EngineManager:
    """Starts engines on request, remembers the ones it started, and stops exactly those."""

    def __init__(self, *, popen: Callable = subprocess.Popen, job_factory: Callable | None = None,
                 windows: Win32Windows | None = None, tree: Callable[[int], set[int]] = process_tree,
                 killer: Callable[[set[int]], None] = kill_pids, platform: str = sys.platform,
                 startupinfo: Callable | None = None, finder: Callable[[str, float], set[int]] = started_from):
        self.popen, self.tree, self.killer, self.platform, self.finder = popen, tree, killer, platform, finder
        self.startupinfo = startupinfo or getattr(subprocess, "STARTUPINFO", None)
        if job_factory is None:
            from app.harness.winjob import Job
            job_factory = lambda: Job(memory_mb=0, max_processes=0)               # no limits, only KILL_ON_JOB_CLOSE
        self.job_factory = job_factory
        self.windows = windows or Win32Windows()
        self.running: dict[str, Running] = {}
        self._lock = threading.Lock()
        self.closing = threading.Event()       # set when Gaday closes: every wait ends at once, nothing new starts

    # -- starting ---------------------------------------------------------------------------------------------
    def launch(self, name: str, argv: list[str], *, gui: bool = False, hide: bool = True, env: dict | None = None,
               cwd: str | None = None, output=None, hidden_console: bool = False) -> bool:
        """Start ``argv`` for engine ``name``. A console engine (Ollama, the voice engine) gets no window at all; a GUI
        engine is started hidden when ``hide`` (its windows are also hidden as they appear, see ``hide_windows``).
        Returns False if the program could not be started."""
        if self.closing.is_set():
            return False
        with self._lock:
            old = self.running.get(name)
            if old is not None and old.proc.poll() is None:
                return True
            kw: dict = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
            if output is not None:                                                 # 0.70: a log file (intel programs)
                kw["stdout"], kw["stderr"] = output, subprocess.STDOUT
            if cwd is not None:
                kw["cwd"] = cwd
            if env is not None:                                                    # e.g. Ollama's memory settings (0.34)
                kw["env"] = env
            if self.platform == "win32" and hidden_console:
                # 0.70: a console of its own that is never shown; the programs it starts (OSIRIS's Node workers) share
                # it, so none of them opens a console window of its own either
                kw["creationflags"] = CREATE_NEW_PROCESS_GROUP | CREATE_NEW_CONSOLE
                if self.startupinfo is not None:
                    si = self.startupinfo()
                    si.dwFlags |= STARTF_USESHOWWINDOW
                    si.wShowWindow = SW_HIDE
                    kw["startupinfo"] = si
            elif self.platform == "win32":
                kw["creationflags"] = CREATE_NEW_PROCESS_GROUP | (0 if gui else CREATE_NO_WINDOW)
                if (hide or not gui) and self.startupinfo is not None:          # 0.59: console engines too, so a
                    # helper that would open its own console starts hidden as well
                    si = self.startupinfo()
                    si.dwFlags |= STARTF_USESHOWWINDOW
                    si.wShowWindow = SW_HIDE                                       # most apps honour this; others are
                    kw["startupinfo"] = si                                         # hidden as their windows appear
            else:
                kw["start_new_session"] = True
            since = time.time()
            try:
                proc = self.popen(argv, **kw)
            except OSError as e:
                log.warning("could not start %s: %s", name, e)
                return False
            job = None
            try:
                job = self.job_factory()
                if not (getattr(job, "available", False) and job.assign(proc.pid)):
                    if job is not None and hasattr(job, "close"):
                        job.close()
                    job = None
            except Exception:
                job = None
            import os
            self.running[name] = Running(name, proc, job, hidden=gui and hide,
                                         folder=os.path.dirname(os.path.abspath(argv[0])) if gui else "", since=since)
            log.info("started %s (pid %s, %s)", LABELS.get(name, name), proc.pid, "hidden" if gui and hide else "visible")
            return True

    def started(self, name: str) -> bool:
        r = self.running.get(name)
        return r is not None and r.proc.poll() is None

    def wait_until(self, ready: Callable[[], bool], seconds: float, name: str | None = None, step: float = 0.5) -> bool:
        """Poll ``ready`` until it is true; meanwhile keep a hidden engine's new windows hidden. Stops early if the
        engine Gaday started has exited."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.closing.is_set():
                return False
            if name:
                self.hide_windows(name)
            if ready():
                if name:
                    self.hide_windows(name)
                return True
            r = self.running.get(name) if name else None
            if r is not None and r.proc.poll() not in (None, 0) and not ready():
                # a failure; exit code 0 is often a launcher that has handed over to the real program, so keep waiting
                log.warning("%s exited while starting (code %s)", name, r.proc.returncode)
                return False
            time.sleep(step)
        return False

    def pids(self, r: Running) -> set[int]:
        """Everything that belongs to an engine Gaday started: the process tree, plus (for apps) processes from the
        app's own folder that began after Gaday started it (in case it went through a launcher)."""
        out = self.tree(r.proc.pid) if r.proc.poll() is None else set()
        if r.folder:
            try:
                for pid in self.finder(r.folder, r.since):
                    out |= self.tree(pid)
            except Exception:
                log.exception("could not look for %s's processes", r.name)
        return out

    # -- windows ----------------------------------------------------------------------------------------------
    def hide_windows(self, name: str) -> int:
        r = self.running.get(name)
        if r is None or not r.hidden:
            return 0
        n = 0
        for h in self.windows.windows_of(self.pids(r)):
            self.windows.show(h, SW_HIDE)
            if h not in r.hidden_windows:
                r.hidden_windows.append(h)
            n += 1
        return n

    def show_windows(self, name: str) -> bool:
        """Bring back the windows of an engine Gaday started hidden."""
        r = self.running.get(name)
        if r is None:
            return False
        r.hidden = False
        hwnds = r.hidden_windows or self.windows.windows_of(self.pids(r), visible_only=False)
        for h in hwnds:
            self.windows.show(h, SW_SHOW)
        r.hidden_windows = []
        return bool(hwnds)

    # -- stopping ---------------------------------------------------------------------------------------------
    def stop(self, name: str, grace: float = 3.0) -> bool:
        with self._lock:
            r = self.running.pop(name, None)
        if r is None:
            return False
        pid = r.proc.pid
        pids = self.pids(r)
        if pids:
            # a GUI engine is first asked to close like a person would (so it can save its settings), then ended
            hwnds = self.windows.windows_of(pids, visible_only=False)
            for h in hwnds:
                self.windows.close(h)
            if hwnds:
                end = time.monotonic() + grace
                while time.monotonic() < end and any(_alive(p) for p in pids):
                    time.sleep(0.1)
        if r.job is not None:
            try:
                r.job.terminate()
                r.job.close()
            except Exception:
                log.exception("job close failed for %s", name)
        try:
            own = {pid} if r.proc.poll() is None else set()                    # an ended pid may already be someone else's
            self.killer(pids | own)                                            # second line: anything outside the job
        except Exception:
            log.exception("could not end %s", name)
        log.info("stopped %s", LABELS.get(name, name))
        return True

    def stop_all(self) -> list[str]:
        names = list(self.running)
        for n in names:
            self.stop(n)
        return names
