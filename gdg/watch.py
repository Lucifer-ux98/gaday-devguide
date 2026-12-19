"""Keeping a project up to date: Qt's file system watcher on the project's folders, and a short wait after the last
change (editors save in several steps) before DevGuide reads again only what changed.

At most MAX_DIRS folders are watched (Windows keeps a handle per folder; the deepest are left out first), and the
MAX_FILES files changed most recently (folders report new, deleted and renamed files; an edit in place is reported
only for a watched file on some systems). "Learn again" still reads everything. Folders DevGuide never reads (.git, node_modules, build output …) are
not watched, so a build or a commit does not wake it.
"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from .index import SKIP_DIRS
from .paths import data_dir

MAX_DIRS = 2000
MAX_FILES = 4000                # the files themselves (an edit in place changes no folder on Linux); newest first
MAX_DEPTH = 8
QUIET_MS = 2500                 # this long without another change, then read again


def folders_to_watch(root: Path, max_dirs: int = MAX_DIRS, max_depth: int = MAX_DEPTH) -> tuple[list[str], bool]:
    """The project's folders, shallow ones first; (folders, cut short)."""
    root = Path(root)
    skip_own = str(data_dir().resolve()).lower()
    out: list[str] = []
    level = [root]
    depth = 0
    while level and depth <= max_depth:
        nxt = []
        for d in level:
            if str(d.resolve()).lower().startswith(skip_own):
                continue                                   # DevGuide's own data (its index changes as it learns)
            out.append(str(d))
            if len(out) >= max_dirs:
                return out, True
            try:
                with os.scandir(d) as it:
                    for e in it:
                        if e.is_dir(follow_symlinks=False) and e.name.lower() not in SKIP_DIRS \
                                and not e.name.startswith("."):
                            nxt.append(Path(e.path))
            except OSError:
                continue
        level = sorted(nxt)
        depth += 1
    return out, bool(level)


class FolderWatch(QObject):
    """``changed`` once the project's files have been quiet for ``quiet_ms`` after a change."""
    changed = Signal()

    def __init__(self, parent=None, quiet_ms: int = QUIET_MS):
        super().__init__(parent)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._poke)
        self.watcher.fileChanged.connect(self._poke)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(quiet_ms)
        self.timer.timeout.connect(self.changed.emit)
        self.root: Path | None = None
        self.cut_short = False

    def watch(self, folder: Path | None, files: list[Path] | None = None) -> int:
        """Watch this folder (and ``files``, such as a program's .exe); None stops watching. Returns the number of
        folders watched."""
        self.stop()
        if folder is None or not Path(folder).is_dir():
            return 0
        self.root = Path(folder)
        dirs, self.cut_short = folders_to_watch(self.root)
        if dirs:
            self.watcher.addPaths(dirs)
        extra = [str(f) for f in (files or [])[:MAX_FILES] if Path(f).is_file()]
        if extra:
            self.watcher.addPaths(extra)
        return len(dirs)

    def stop(self) -> None:
        self.timer.stop()
        for paths in (self.watcher.directories(), self.watcher.files()):
            if paths:
                self.watcher.removePaths(paths)
        self.root = None

    def watching(self) -> int:
        return len(self.watcher.directories())

    def _poke(self, _path: str) -> None:
        self.timer.start()                                  # restarts: waits until the changes stop
