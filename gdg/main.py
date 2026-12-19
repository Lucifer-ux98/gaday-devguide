"""Start Gaday DevGuide: ``python -m gdg`` from the project folder, or ``Gaday DevGuide.exe`` once installed.

``--ask "question" --project <folder or .exe>`` answers one question in the terminal (learning the project first if
needed) and exits, for a quick check without the window.
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import sys

from . import APP_NAME, __version__
from .paths import logs_dir

APP_MODEL_ID = "Gaday.DevGuide.Desktop"          # Windows' taskbar grouping (the installer's shortcuts use it too)


def setup_logging() -> None:
    root = logging.getLogger()
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in root.handlers):
        return
    h = logging.handlers.RotatingFileHandler(logs_dir() / "devguide.log", maxBytes=2_000_000, backupCount=3,
                                             encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(h)
    root.setLevel(logging.INFO)


def make_client():
    from app.backend.ollama_client import OllamaClient
    return OllamaClient(request_timeout=30.0, stream_read_timeout=600.0)


def style_app(app, settings) -> None:
    """Gaday AI's look: its font, Markdown links in its green, slim scroll bars, the wheel never changes a choice, and
    the language chosen in Appearance."""
    from PySide6.QtGui import QPalette

    from app import i18n
    from app.ui import theme
    i18n.load(i18n.saved_language(settings))
    i18n.install(app)
    app.setFont(theme.ui_font(10))
    pal = app.palette()
    pal.setColor(QPalette.ColorRole.Link, theme.c("mint"))
    pal.setColor(QPalette.ColorRole.LinkVisited, theme.c("mint"))
    app.setPalette(pal)
    for mod, fn in (("app.ui.scrollbars", "install"), ("app.ui.wheel_guard", "install")):
        try:
            m = __import__(mod, fromlist=[fn])
            getattr(m, fn)(app)
        except Exception:
            logging.getLogger("gdg").exception("%s could not be installed", mod)
    from .brand import app_icon
    app.setWindowIcon(app_icon())


def ask_once(question: str, target: str) -> int:
    """The terminal: learn (if needed) and answer one question."""
    from pathlib import Path

    from .guide import Guide, GuideModels
    from .learn import learn, open_index
    from .ollama_life import OllamaLife
    from .projects import ProjectStore
    client = make_client()
    life = OllamaLife(client)
    if not life.ensure():
        print("Ollama is not running and could not be started.")
        return 1
    try:
        models = GuideModels(client)
        model = models.default_model()
        if not model:
            print("No language model is installed in Ollama.")
            return 1
        st = ProjectStore()
        p = st.add("program" if Path(target).suffix.lower() in (".exe", ".dll") else "folder", target)
        if not p.learned:
            p = learn(p, progress=lambda t: print(t, file=sys.stderr))
            st.update(p)
        ix = open_index(p)
        life.use(model)
        g = Guide(client, ix, model, use_tools=models.can_use_tools(model), project=p)
        for ev in g.ask(question):
            if ev.kind == "tool":
                print("  ·", ev.text, file=sys.stderr)
            elif ev.kind == "done":
                print(ev.text)
        ix.close()
        return 0
    finally:
        life.close()


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(prog="gaday-devguide", description=f"{APP_NAME} {__version__}")
    ap.add_argument("--ask", help="answer one question in the terminal")
    ap.add_argument("--project", help="the folder or program for --ask")
    ap.add_argument("--version", action="store_true")
    ap.add_argument("--check", metavar="REPORT", help="check this copy of the program and write a report")
    args = ap.parse_args(argv)
    setup_logging()
    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    if args.check:
        from .selfcheck import run_check
        return run_check(args.check)
    if args.ask:
        if not args.project:
            print("--ask needs --project <folder or .exe>")
            return 2
        return ask_once(args.ask, args.project)
    from PySide6.QtWidgets import QApplication

    from .shell import Settings
    from .window import DevGuideWindow
    if sys.platform == "win32":                       # its own taskbar button and icon, apart from Gaday AI
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_MODEL_ID)
        except Exception:
            pass
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Gaday")
    settings = Settings()
    style_app(app, settings)
    win = DevGuideWindow(make_client(), settings=settings)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
