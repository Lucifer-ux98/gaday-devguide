"""Gaday DevGuide → Ollama and models (the gear next to the model box): as in Gaday AI, install or start Ollama, see the
models it has, remove one, and download new ones.

Model names are never written into DevGuide: the suggestions come from ollama.com's own lists (Gaday AI's
``ModelCatalog``), each one checked in Ollama's registry for its exact download size, and a typed name is checked the
same way before anything is downloaded. A download happens only when the person presses Download and confirms it
(size and free disk space are shown first); removing a model asks first too. Everything else runs on this PC.
"""
from __future__ import annotations

import logging
import os
import shutil
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from app.i18n import skip as i18n_skip
from app.i18n import tr
from app.ui.frameless import FramelessDialog
from app.ui.widgets import button, label, set_prop

log = logging.getLogger("gdg.models")

# what each kind of suggestion asks ollama.com for (Gaday AI's catalog categories), and the search for embeddings
KINDS = (("coding", "For code"), ("general", "General"), ("reasoning", "Reasoning"), ("embedding", "Search by meaning"))
FIT_TEXT = {"GPU_FULL": ("Fits your graphics card", "ok"), "PARTIAL_OFFLOAD": ("Partly on the graphics card, slower", "warn"),
            "CPU_ONLY": ("Runs on the processor, slow", "warn"), "TOO_LARGE": ("Probably too large for this PC", "danger")}


def models_dir() -> Path:
    env = os.environ.get("OLLAMA_MODELS")
    return Path(env) if env else Path.home() / ".ollama" / "models"


def free_disk_bytes(path: Path | None = None) -> int | None:
    p = path or models_dir()
    while not p.exists() and p != p.parent:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def fmt_bytes(n: int | None) -> str:
    if not n:
        return "?"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit in ("GB", "TB") else f"{n:.0f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


class _Bridge(QObject):
    """Results from worker threads, delivered on the UI thread."""
    status = Signal(dict)          # Ollama's state and the installed models
    suggested = Signal(str, list)  # kind, [(name, bytes, fit level name, note)]
    failed = Signal(str, str)      # where, message
    checked = Signal(str, object)  # a typed name that exists, its download size (bytes: over 2 GB, so not an int)
    progress = Signal(float, str)  # 0..1 (or -1), text
    pulled = Signal(str)
    pull_failed = Signal(str, bool)  # message, cancelled
    removed = Signal(str)


class ModelsDialog(FramelessDialog):
    """``host`` is DevGuide's window: its Ollama client, OllamaLife, confirm(), install_ollama() and start()."""

    def __init__(self, host, catalog=None, hardware=None, parent=None):
        super().__init__(tr("Ollama and models"), parent or host)
        self.host, self.client = host, host.client
        self._catalog, self._hw = catalog, hardware
        self._cancel: threading.Event | None = None
        self._pulling = ""
        self.b = _Bridge(self)
        self.b.status.connect(self._show_status)
        self.b.suggested.connect(self._show_suggestions)
        self.b.failed.connect(self._show_failure)
        self.b.checked.connect(self._show_checked)
        self.b.progress.connect(self._show_progress)
        self.b.pulled.connect(self._done)
        self.b.pull_failed.connect(self._pull_failed)
        self.b.removed.connect(lambda n: (self._say(tr("{} was removed.").replace("{}", n)), self.refresh(),
                                          self.host.start()))
        self.resize(620, 720)
        lay = self.body
        # -- Ollama
        lay.addWidget(label("OLLAMA", "section"))
        self.ollama_state = label("", "muted", wrap=True)
        lay.addWidget(self.ollama_state)
        row = QHBoxLayout()
        self.install_btn = button("Install Ollama…", tip="Download Ollama's official installer, check its signature "
                                  "and install it (asks first)")
        self.install_btn.clicked.connect(self._install)
        self.start_btn = button("Start Ollama")
        self.start_btn.clicked.connect(self._start_ollama)
        row.addWidget(self.install_btn)
        row.addWidget(self.start_btn)
        row.addStretch(1)
        lay.addLayout(row)
        # -- installed
        lay.addWidget(label("INSTALLED MODELS", "section"))
        self.installed_box = QVBoxLayout()
        self.installed_box.setSpacing(4)
        lay.addLayout(self.installed_box)
        # -- download
        lay.addWidget(label("DOWNLOAD A MODEL", "section"))
        lay.addWidget(label("Suggestions from ollama.com for this PC, with their exact download size. Nothing is "
                            "downloaded until you press Download.", "faint", wrap=True))
        chips = QHBoxLayout()
        self.kind_btns = {}
        for key, text in KINDS:
            b = button(text, "chip")
            b.clicked.connect(lambda _=False, k=key: self.suggest(k))
            chips.addWidget(b)
            self.kind_btns[key] = b
        chips.addStretch(1)
        lay.addLayout(chips)
        self.sugg_note = label("", "faint", wrap=True)
        lay.addWidget(self.sugg_note)
        self.sugg_widget = QWidget()
        self.sugg_box = QVBoxLayout(self.sugg_widget)
        self.sugg_box.setContentsMargins(0, 0, 0, 0)
        self.sugg_box.setSpacing(4)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.sugg_widget)
        scroll.setMinimumHeight(170)
        lay.addWidget(scroll, 1)
        manual = QHBoxLayout()
        self.entry = QLineEdit()
        self.entry.setPlaceholderText(tr("Or type a model name from ollama.com, for example name:tag"))
        self.entry.returnPressed.connect(self.check_typed)
        i18n_skip(self.entry)
        manual.addWidget(self.entry, 1)
        self.check_btn = button("Check size")
        self.check_btn.clicked.connect(self.check_typed)
        manual.addWidget(self.check_btn)
        lay.addLayout(manual)
        # -- the download in progress
        self.dl = QWidget()
        dl = QVBoxLayout(self.dl)
        dl.setContentsMargins(0, 4, 0, 0)
        self.dl_title = label("", "h3")
        i18n_skip(self.dl_title)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(8)
        self.bar.setTextVisible(False)
        drow = QHBoxLayout()
        self.dl_status = label("", "muted")
        self.cancel_btn = button("Cancel", "ghost")
        self.cancel_btn.clicked.connect(self.cancel)
        drow.addWidget(self.dl_status, 1)
        drow.addWidget(self.cancel_btn)
        dl.addWidget(self.dl_title)
        dl.addWidget(self.bar)
        dl.addLayout(drow)
        self.dl.hide()
        lay.addWidget(self.dl)
        self.msg = label("", "muted", wrap=True)
        lay.addWidget(self.msg)
        self.refresh()
        self.suggest("coding")

    # ------------------------------------------------------------------ helpers
    def _say(self, text: str, role: str = "muted") -> None:
        self.msg.setText(text)
        set_prop(self.msg, "role", role)

    def _thread(self, fn, name: str) -> None:
        threading.Thread(target=fn, daemon=True, name=name).start()

    def catalog(self):
        if self._catalog is None:
            from app.backend.model_catalog import ModelCatalog
            self._catalog = ModelCatalog()
        return self._catalog

    def hardware(self):
        if self._hw is None:
            from app.backend.hardware import detect_hardware
            self._hw = detect_hardware()
        return self._hw

    # ------------------------------------------------------------------ Ollama and what it has
    def refresh(self) -> None:
        def work():
            info = {"reachable": False, "version": "", "models": [], "installed": False}
            try:
                st = self.client.status()                   # one look: installed, running, the version, the models
                info["installed"] = bool(st.executable)
                info["reachable"] = st.version is not None and st.state.name in ("READY", "NO_MODELS")
                info["version"] = st.version or ""
                info["models"] = [(m.name, m.size) for m in (st.models or [])]
            except Exception as e:
                log.exception("reading Ollama")
                info["error"] = str(e)
            self.b.status.emit(info)
        self._thread(work, "gdg-models-status")

    def _show_status(self, info: dict) -> None:
        up = info.get("reachable")
        self.ollama_state.setText(
            (tr("Ollama is running") + (f" · {tr('version')} {info['version']}" if info.get("version") else "") +
             f" · {tr('models are kept in')} {models_dir()}") if up else
            tr("Installed, but not running.") if info.get("installed") else
            tr("Ollama is not installed on this PC. DevGuide answers with the language models in Ollama."))
        self.install_btn.setVisible(not up and not info.get("installed"))
        self.start_btn.setVisible(not up and bool(info.get("installed")))
        while self.installed_box.count():
            it = self.installed_box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        models = info.get("models") or []
        embed = set()
        try:
            from .guide import GuideModels
            gm = GuideModels(self.client)
            names = [n for n, _s in models]
            embed = {n for n in names if n not in gm.chat_models(names)}
        except Exception:
            pass
        if up and not models:
            self.installed_box.addWidget(label("No models yet: download one below.", "faint", wrap=True))
        for name, size in models:
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            n = label(name, "")
            i18n_skip(n)
            h.addWidget(n, 1)
            h.addWidget(label(tr("search by meaning") if name in embed else tr("answers"), "faint"))
            h.addWidget(label(fmt_bytes(size), "faint"))
            rm = button("Remove…", "ghost")
            rm.setAccessibleName(f"Remove {name}")
            rm.clicked.connect(lambda _=False, nm=name: self.remove(nm))
            h.addWidget(rm)
            self.installed_box.addWidget(row)
        self._installed = {n for n, _s in models}

    def _install(self) -> None:
        self.host.install_ollama()
        self.refresh()

    def _start_ollama(self) -> None:
        self.start_btn.setEnabled(False)
        self._say(tr("Starting Ollama…"))

        def work():
            ok = False
            try:
                ok = self.host.life.ensure()
            except Exception:
                log.exception("starting Ollama")
            if not ok:
                self.b.failed.emit("start", tr("Ollama would not start. Try starting it from the Start menu."))
            else:
                self.host.start()                         # the model box lists its models
            self.refresh()
        self._thread(work, "gdg-start-ollama")

    def remove(self, name: str) -> None:
        if not self.host.confirm(tr("Remove this model?"), tr("Ollama deletes {} from this PC. You can download it "
                                                               "again later.").replace("{}", name), tr("Remove"),
                                 tr("Keep")):
            return

        def work():
            try:
                self.client.delete_model(name)
                self.b.removed.emit(name)
            except Exception as e:
                self.b.failed.emit("remove", str(e))
        self._thread(work, "gdg-remove")

    # ------------------------------------------------------------------ suggestions
    def suggest(self, kind: str) -> None:
        for k, b in self.kind_btns.items():
            set_prop(b, "active", k == kind)
        self.sugg_note.setText(tr("Asking ollama.com…"))
        self._clear(self.sugg_box)

        def work():
            try:
                cat = self.catalog()
                if kind == "embedding":
                    rows = []
                    for name in cat.search("", "embedding", limit=6):
                        try:
                            e = cat.resolve(name)
                            rows.append((e.model.short, e.download_bytes, "", ""))
                        except Exception:
                            continue
                else:
                    recs = cat.recommend(self.hardware(), kind, models=6)
                    rows = [(r.entry.model.short, r.entry.download_bytes, r.fit.level.name, r.reason) for r in recs]
                self.b.suggested.emit(kind, rows)
            except Exception as e:
                self.b.failed.emit("suggest", str(e))
        self._thread(work, "gdg-suggest")

    def _clear(self, box) -> None:
        while box.count():
            it = box.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _row(self, name: str, size: int, level: str = "", note: str = "") -> QWidget:
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        n = label(name, "")
        i18n_skip(n)
        h.addWidget(n, 1)
        if level in FIT_TEXT:
            text, role = FIT_TEXT[level]
            fit = label(text, "faint")
            set_prop(fit, "role", role)
            fit.setToolTip(note)
            h.addWidget(fit)
        h.addWidget(label(fmt_bytes(size), "faint"))
        have = name in getattr(self, "_installed", set())
        dl = button("Installed" if have else "Download", "ghost" if have else "primary")
        dl.setEnabled(not have)
        dl.setAccessibleName(f"Download {name}")
        dl.clicked.connect(lambda _=False: self.download(name, size))
        h.addWidget(dl)
        return row

    def _show_suggestions(self, kind: str, rows: list) -> None:
        self._clear(self.sugg_box)
        self.sugg_note.setText("" if rows else tr("ollama.com suggested nothing for this PC just now."))
        for name, size, level, note in rows:
            self.sugg_box.addWidget(self._row(name, size, level, note))
        self.sugg_box.addStretch(1)

    def _show_failure(self, where: str, msg: str) -> None:
        if where == "suggest":
            self.sugg_note.setText(tr("ollama.com could not be reached ({}). You can still type a model name below.")
                                   .replace("{}", msg))
        else:
            self._say(msg, "danger")
        self.start_btn.setEnabled(True)
        self.check_btn.setEnabled(True)

    # ------------------------------------------------------------------ a typed name
    def check_typed(self) -> None:
        text = self.entry.text().strip()
        if not text:
            return
        try:
            from app.backend.model_catalog import parse_model_id
            mid = parse_model_id(text)
        except ValueError as e:
            self._say(str(e), "danger")
            return
        self.check_btn.setEnabled(False)
        self._say(tr("Checking {} in Ollama's registry…").replace("{}", mid.short))

        def work():
            try:
                if mid.is_cloud:
                    raise ValueError(tr("{} runs on Ollama's servers, not on this PC.").replace("{}", mid.short))
                e = self.catalog().resolve(mid)
                self.b.checked.emit(e.model.short, e.download_bytes)
            except Exception as e:
                self.b.failed.emit("check", str(e))
        self._thread(work, "gdg-check")

    def _show_checked(self, name: str, size: int) -> None:
        self.check_btn.setEnabled(True)
        self._say(tr("{} exists: {} to download.").replace("{}", name, 1).replace("{}", fmt_bytes(size), 1), "ok")
        self._clear(self.sugg_box)
        self.sugg_box.addWidget(self._row(name, size))
        self.sugg_box.addStretch(1)

    # ------------------------------------------------------------------ download
    def download(self, name: str, size: int) -> None:
        if self._cancel is not None:
            self._say(tr("One download at a time. Wait for it to finish or cancel it first."), "warn")
            return
        if not self.client.is_reachable():
            self._say(tr("Start Ollama first."), "warn")
            return
        free = free_disk_bytes()
        if free is not None and size and free < size * 1.1:
            self._say(tr("Not enough free disk space for {} ({} needed, {} free).").replace("{}", name, 1)
                      .replace("{}", fmt_bytes(size), 1).replace("{}", fmt_bytes(free), 1), "danger")
            return
        text = tr("Download {}?").replace("{}", name) + "\n\n" + tr("Download size") + f": {fmt_bytes(size)}"
        if free is not None:
            text += "\n" + tr("Free disk space") + f": {fmt_bytes(free)}"
        text += "\n\n" + tr("Ollama stores the model on this PC and it runs here. You can cancel at any time.")
        if not self.host.confirm(tr("Download a model"), text, tr("Download"), tr("Not now")):
            return
        self._pulling = name
        self._cancel = cancel = threading.Event()
        self.dl_title.setText(tr("Downloading {}").replace("{}", name))
        self.dl_status.setText(tr("Starting…"))
        self.bar.setValue(0)
        self.dl.show()

        def work():
            try:
                def prog(p):
                    f = p.overall_fraction
                    self.b.progress.emit(-1.0 if f is None else float(f),
                                         f"{f:.0%} · {fmt_bytes(p.overall_completed)} / {fmt_bytes(p.overall_total)}"
                                         if f is not None else (p.status or ""))
                s = self.client.pull_and_verify(name, cancel, on_progress=prog)
                self.b.pulled.emit(s.name)
            except Exception as e:
                from app.backend.errors import GenerationCancelled
                self.b.pull_failed.emit(str(e), isinstance(e, GenerationCancelled) or cancel.is_set())
        self._thread(work, "gdg-pull")

    def cancel(self) -> None:
        if self._cancel is not None:
            self._cancel.set()

    def _show_progress(self, frac: float, text: str) -> None:
        if frac >= 0:
            self.bar.setValue(int(frac * 1000))
        self.dl_status.setText(text)

    def _done(self, name: str) -> None:
        self._cancel = None
        self.dl.hide()
        self._say(tr("{} is installed. DevGuide can use it now.").replace("{}", name), "ok")
        self.refresh()
        self.host.start()                                 # the model box lists it

    def _pull_failed(self, msg: str, cancelled: bool) -> None:
        self._cancel = None
        self.dl.hide()
        self._say(tr("Download cancelled. What was downloaded is kept, so downloading it again goes on from there.")
                  if cancelled else tr("The download failed: {}").replace("{}", msg), "muted" if cancelled else "danger")

    def reject(self) -> None:                             # closing does not stop a download: it goes on in Ollama
        super().reject()
