"""Per-user application data location (never the install folder)."""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "Gaday"          # Gaday AI's folder (%APPDATA%\Gaday)


def _dir_name() -> str:
    return APP_DIR_NAME


def app_data_dir() -> Path:
    """Return (and create) the user data directory.

    Override with GADAY_DATA_DIR. On Windows this is %APPDATA%\\Gaday;
    elsewhere (dev/CI) it follows XDG.
    """
    override = os.environ.get("GADAY_DATA_DIR")
    if override:
        base = Path(override)
    elif sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / _dir_name()
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / _dir_name()
    base.mkdir(parents=True, exist_ok=True)
    return base


def database_path() -> Path:
    return app_data_dir() / "gaday.db"


def backups_dir() -> Path:
    p = app_data_dir() / "backups"
    p.mkdir(parents=True, exist_ok=True)
    return p


def logs_dir() -> Path:
    p = app_data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def attachments_dir() -> Path:
    p = app_data_dir() / "attachments"
    p.mkdir(parents=True, exist_ok=True)
    return p
