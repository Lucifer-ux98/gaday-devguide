"""0.56: no flashing black windows on Windows.

Gaday.exe is a windowed program, so every console program it starts (nvidia-smi, PowerShell, Ollama, Python
helpers, ``cmd /c ver`` inside Python's own ``platform`` module, tools that libraries start) would open a console
window of its own for a moment. Gaday's own calls pass ``CREATE_NO_WINDOW``; :func:`install` makes it the default for
every other ``subprocess`` call in this process too (only when the caller asked for no creation flags of its own, and
GUI programs such as Notepad or an installer still show their windows: the flag only stops a *console* being made)."""
from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
_FLAGS_POS = 13                     # creationflags is Popen's 14th parameter after self


def no_window() -> int:
    """creationflags for a hidden console program (0 elsewhere)."""
    return CREATE_NO_WINDOW if sys.platform == "win32" else 0


def hidden(**kw) -> dict:
    """Keyword arguments for subprocess calls with the console hidden: ``subprocess.run(cmd, **hidden(timeout=5))``."""
    if sys.platform == "win32":
        kw["creationflags"] = kw.get("creationflags", 0) | CREATE_NO_WINDOW
    return kw


def install(platform: str | None = None) -> bool:
    """Make hidden consoles the default for this process. Returns True when installed (Windows only)."""
    if (platform or sys.platform) != "win32" or getattr(subprocess.Popen, "_gaday_hidden", False):
        return False
    original = subprocess.Popen.__init__

    def __init__(self, *args, **kw):
        if len(args) <= _FLAGS_POS and not kw.get("creationflags"):
            kw["creationflags"] = CREATE_NO_WINDOW
        original(self, *args, **kw)

    subprocess.Popen.__init__ = __init__
    subprocess.Popen._gaday_hidden = True
    subprocess.Popen._gaday_original_init = original
    return True


def uninstall() -> None:
    """For tests."""
    if getattr(subprocess.Popen, "_gaday_hidden", False):
        subprocess.Popen.__init__ = subprocess.Popen._gaday_original_init
        del subprocess.Popen._gaday_hidden
        del subprocess.Popen._gaday_original_init
