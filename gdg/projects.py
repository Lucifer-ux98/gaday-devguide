"""The projects Gaday DevGuide has learnt: a folder (a code project) or a program (an .exe and the folder it is in).

Each project keeps its own index (``projects/<id>/index.db``) and its conversation (``projects/<id>/chat.json``);
the list is ``projects.json``. Learning again reads only what changed. Nothing is written into the project itself.
"""
from __future__ import annotations

import json
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .paths import data_dir, projects_dir

KINDS = ("folder", "program")


@dataclass
class Project:
    id: str
    kind: str                         # "folder" | "program"
    path: str                         # the folder, or the .exe
    name: str
    added: float = 0.0
    learned: float = 0.0              # 0: not learnt yet (or stopped before the end)
    files: int = 0
    passages: int = 0
    languages: list = field(default_factory=list)      # [[".py", 120], …]
    summary: dict = field(default_factory=dict)        # a program's: title, version, company, made_with …
    note: str = ""                    # what went wrong last time, or "read up to N files"

    @property
    def folder(self) -> Path:
        p = Path(self.path)
        return p.parent if self.kind == "program" else p

    @property
    def dir(self) -> Path:
        d = projects_dir() / self.id
        d.mkdir(parents=True, exist_ok=True)
        return d

    @property
    def index_path(self) -> Path:
        return self.dir / "index.db"

    def exists(self) -> bool:
        p = Path(self.path)
        return p.is_file() if self.kind == "program" else p.is_dir()


class ProjectStore:
    def __init__(self, path: Path | None = None):
        self.path = path or (data_dir() / "projects.json")
        self._lock = threading.RLock()
        self.items: list[Project] = []
        self.load()

    def load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raw = []
        out = []
        for d in raw if isinstance(raw, list) else []:
            try:
                if d.get("kind") in KINDS:
                    out.append(Project(**{k: v for k, v in d.items() if k in Project.__dataclass_fields__}))
            except TypeError:
                continue
        self.items = out

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps([asdict(p) for p in self.items], ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, pid: str) -> Project | None:
        return next((p for p in self.items if p.id == pid), None)

    def find(self, kind: str, path: str) -> Project | None:
        key = str(Path(path).resolve()).lower()
        return next((p for p in self.items if p.kind == kind and str(Path(p.path).resolve()).lower() == key), None)

    def add(self, kind: str, path: str) -> Project:
        """The project for this folder or program (the one already known, or a new one, first in the list)."""
        if kind not in KINDS:
            raise ValueError(kind)
        path = str(Path(path).resolve())
        old = self.find(kind, path)
        if old is not None:
            return old
        name = Path(path).name if kind == "folder" else Path(path).stem
        p = Project(uuid.uuid4().hex[:12], kind, path, name or path, added=time.time())
        with self._lock:
            self.items.insert(0, p)
            self.save()
        return p

    def update(self, p: Project) -> None:
        with self._lock:
            for i, q in enumerate(self.items):
                if q.id == p.id:
                    self.items[i] = p
            self.save()

    def rename(self, pid: str, name: str) -> None:
        p = self.get(pid)
        if p is not None and name.strip():
            p.name = name.strip()[:120]
            self.update(p)

    def forget(self, pid: str) -> None:
        """Remove the project and everything DevGuide kept about it (its index and conversation; never the project)."""
        with self._lock:
            p = self.get(pid)
            self.items = [q for q in self.items if q.id != pid]
            self.save()
        if p is not None:
            shutil.rmtree(projects_dir() / p.id, ignore_errors=True)


# ------------------------------------------------------------------------------------------------ conversations
def load_chat(p: Project) -> list[dict]:
    try:
        raw = json.loads((p.dir / "chat.json").read_text(encoding="utf-8"))
        return [m for m in raw if isinstance(m, dict) and m.get("role") in ("user", "assistant")]
    except (OSError, ValueError):
        return []


def save_chat(p: Project, messages: list[dict]) -> None:
    f = p.dir / "chat.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(messages[-400:], ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)
