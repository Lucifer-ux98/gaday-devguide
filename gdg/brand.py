"""Gaday DevGuide's logo: assets/gdg_logo.png (the window, the sidebar, the welcome page) and
assets/gdg.ico (the .exe, the taskbar, the installer). Found next to the program when it is installed, and in the
project's assets folder when it runs from source; Gaday AI's logo stands in if they are missing."""
from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap


def _find(name: str) -> Path | None:
    for r in (Path(getattr(sys, "_MEIPASS", "")), Path(sys.executable).resolve().parent, Path(__file__).resolve().parents[1]):
        p = r / "assets" / name
        if str(r) and p.is_file():
            return p
    return None


def logo_path() -> Path | None:
    return _find("gdg_logo.png") or _find("logo.png")


def ico_path() -> Path | None:
    return _find("gdg.ico")


def pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    px = max(1, round(size * dpr))
    p = logo_path()
    img = QImage(str(p)) if p else QImage()
    if img.isNull():
        pm = QPixmap(px, px)
        pm.fill(Qt.GlobalColor.transparent)
    else:
        pm = QPixmap.fromImage(img.scaled(px, px, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
    pm.setDevicePixelRatio(dpr)
    return pm


def app_icon() -> QIcon:
    ico = ico_path()
    if ico:
        return QIcon(str(ico))
    icon = QIcon()
    for s in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(pixmap(s))
    return icon
