"""Where Gaday DevGuide keeps its own files: %LOCALAPPDATA%\\Gaday DevGuide (GDG_DATA_DIR overrides it, for tests).
Nothing is ever written into a project it learns."""
from __future__ import annotations

import os
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("GDG_DATA_DIR")
    if env:
        p = Path(env)
    else:
        base = os.environ.get("LOCALAPPDATA")
        p = (Path(base) / "Gaday DevGuide") if base else (Path.home() / ".local" / "share" / "gaday-devguide")
    p.mkdir(parents=True, exist_ok=True)
    return p


def projects_dir() -> Path:
    p = data_dir() / "projects"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p
