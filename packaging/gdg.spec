# PyInstaller recipe for Gaday DevGuide (the gdg package): a separate program with its own installer.
# Build with:  python scripts/build_gdg.py   (or  pyinstaller packaging/gdg.spec --noconfirm)
#
# It takes only the parts of Gaday AI it uses (the window look, the Ollama client, the document reader); Gaday AI's
# licence, conversations, harness (all but its Windows job object, which makes Ollama close with DevGuide), PC control
# and phone pairing are left out.
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent          # noqa: F821  (SPECPATH is provided by PyInstaller)
IS_WIN = sys.platform == "win32"
NAME = os.environ.get("GDG_EXE_BASE") or "Gaday DevGuide"


def safe(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return []


hiddenimports = (
    collect_submodules("gdg")
    + ["app.ui.appearance", "app.ui.backdrop", "app.ui.scrollbars", "app.ui.wheel_guard", "app.storage.paths",
       "app.backend.engines", "app.harness.winjob", "app.backend.hardware", "app.backend.ollama_installer", "app.backend.model_catalog", "app.backend.documents",
       "PIL.Image", "pypdfium2", "pypdfium2_raw"]
    + ["tree_sitter", "dnfile", "pefile"] + collect_submodules("dulwich") + sorted({m for m, _a, _l in __import__("gdg.syntax", fromlist=["GRAMMARS"]).GRAMMARS.values()})
    + collect_submodules("pygments.lexers")        # code blocks in answers: lexers are looked up by name
    + collect_submodules("pygments.styles")
)
datas = (
    collect_data_files("docx")                     # python-docx's template (reading Word manuals)
    + collect_data_files("pypdf")
    + collect_data_files("certifi")                # HTTPS certificates (installing Ollama)
    + safe(collect_data_files, "pypdfium2_raw")
    + safe(collect_data_files, "pypdfium2")
    + [(str(ROOT / "assets" / name), "assets") for name in ("gdg_logo.png", "gdg.png", "gdg.ico", "logo.png")]
    + [(str(ROOT / "app" / "i18n" / name), "app/i18n") for name in ("ru.json", "qtbase_ru.qm", "ko.json", "qtbase_ko.qm")]
    + [(str(ROOT / "THIRD_PARTY_NOTICES.md"), ".")]
)
excludes = [
    "tkinter", "pytest", "pydoc_data", "test", "IPython", "notebook", "PIL.ImageTk", "matplotlib", "scipy", "pandas",
    "anthropic", "sounddevice", "comtypes", "segno", "openpyxl",
    "app.licensing", "app.ui.controller", "app.ui.main_window", "app.ui.chat_view", "app.pc",
    *[f"app.harness.{m}" for m in ("adapter", "aliases", "auto_allow", "commands", "lint", "log", "loop", "policy", "pyenv",
                                   "runner", "session", "tools", "workspace")],
    "app.remote", "app.agency", "app.voice", "app.storage.db",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore", "PySide6.QtQuick", "PySide6.QtQml",
]

a = Analysis(                                                    # noqa: F821
    [str(ROOT / "packaging" / "gdg_launcher.py")],
    pathex=[str(ROOT)],
    binaries=safe(__import__("PyInstaller.utils.hooks", fromlist=["x"]).collect_dynamic_libs, "pypdfium2_raw"),
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)                                                # noqa: F821

exe = EXE(                                                       # noqa: F821
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    console=False,
    icon=str(ROOT / "assets" / "gdg.ico") if IS_WIN else None,
    version=os.environ.get("GDG_VERSION_FILE") or None,
    upx=False,
)
coll = COLLECT(                                                  # noqa: F821
    exe, a.binaries, a.datas,
    strip=False, upx=False,
    name=NAME,
)
