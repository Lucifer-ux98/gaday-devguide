"""Gaday DevGuide keeps a project up to date: when its files change it reads again only what changed (gdg/watch.py),
never in the middle of an answer, and not at all when "Update when files change" is unticked."""
from __future__ import annotations

import time
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from tests.fake_ollama import make_model


def pump(until=None, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.02)
    return until is None


class Life:
    def __init__(self, client):
        self.client = client

    def ensure(self):
        return True

    def use(self, *models):
        pass

    def close(self):
        return {}


@pytest.fixture
def gw(qapp, fake, client, tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    fake.models.clear()
    fake.models["gemma4:26b"] = make_model("gemma4:26b", capabilities=("completion", "tools"), size=17_000_000_000)
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "shop.py").write_text("def total(items):\n    return sum(items)\n", encoding="utf-8")
    from gdg.shell import Settings
    from gdg.window import DevGuideWindow
    w = DevGuideWindow(client, settings=Settings(), life=Life(client), pick_folder=lambda: str(root),
                       confirm=lambda *a: False)
    w.watch.timer.setInterval(150)                       # quick in tests (2.5 s in the app)
    w.resize(1100, 760)
    w.show()
    assert pump(lambda: w.ready)
    w.learn_folder()
    assert pump(lambda: w.project is not None and w.project.learned and not w.busy, 60)
    pump(timeout=0.3)
    yield w, root, fake
    w.close()
    pump(timeout=0.2)


def _knows(w, name: str) -> bool:
    from gdg.learn import open_index
    ix = open_index(w.project)
    try:
        return bool(ix.definitions(name))
    finally:
        ix.close()


def test_a_learnt_project_is_watched(gw):
    w, root, _fake = gw
    assert w.auto_box.isChecked() and w.watch.watching() >= 2          # the folder and src/
    assert str(root / "src") in w.watch.watcher.directories()


def test_a_changed_file_is_read_again_by_itself(gw):
    w, root, _fake = gw
    assert not _knows(w, "refund")
    (root / "src" / "shop.py").write_text("def total(items):\n    return sum(items)\n\n\ndef refund(x):\n    return -x\n",
                                          encoding="utf-8")
    assert pump(lambda: "Updated: 1 file read again." in w.progress.text(), 20)
    assert _knows(w, "refund")


def test_a_new_folder_is_watched_too(gw):
    w, root, _fake = gw
    (root / "lib").mkdir()
    (root / "lib" / "tax.py").write_text("def vat(x):\n    return x * 0.2\n", encoding="utf-8")
    assert pump(lambda: _knows(w, "vat"), 20)
    pump(lambda: str(root / "lib") in w.watch.watcher.directories(), 5)
    assert str(root / "lib") in w.watch.watcher.directories()
    (root / "lib" / "tax.py").write_text("def vat(x):\n    return x * 0.2\n\n\ndef gst(x):\n    return x\n",
                                         encoding="utf-8")
    assert pump(lambda: _knows(w, "gst"), 20)


def test_nothing_changes_during_an_answer(gw):
    w, root, fake = gw
    fake.token_delay = 0.25
    fake.reply_for = lambda model, msgs: ["Tax ", "is ", "added ", "in ", "`src/shop.py`."]
    w.ask("Where is tax added?")
    assert w.busy == "answering"
    (root / "src" / "shop.py").write_text("def total(items):\n    return sum(items)\n\n\ndef during(x):\n    return x\n",
                                          encoding="utf-8")
    pump(timeout=0.6)                                                # the change is noticed while it answers
    assert w._refresh_pending and w.busy == "answering"
    assert pump(lambda: not w.busy and _knows(w, "during"), 30)     # read once the answer is done
    assert w.chat[-1]["role"] == "assistant"


def test_unticking_stops_it(gw):
    w, root, _fake = gw
    w.auto_box.setChecked(False)
    assert w.watch.watching() == 0 and w.db.get_setting("auto_refresh") is False
    (root / "src" / "shop.py").write_text("def total(items):\n    return 0\n\n\ndef ignored(x):\n    return x\n",
                                          encoding="utf-8")
    pump(timeout=1.0)
    assert not w.busy and not _knows(w, "ignored")
    w.auto_box.setChecked(True)
    assert w.watch.watching() >= 2


def test_saving_without_changes_costs_nothing(gw, monkeypatch):
    w, root, _fake = gw
    from gdg import learn as L
    calls = []
    real = L.project_map
    monkeypatch.setattr(L, "project_map", lambda *a, **k: calls.append(1) or real(*a, **k))
    (root / "notes.tmp").write_text("x")                              # a file DevGuide does not read
    assert pump(lambda: "Up to date." in w.progress.text(), 20)
    assert calls == []                                               # no new map, no new vectors


def test_which_folders_are_watched(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    from gdg.watch import folders_to_watch
    root = tmp_path / "p"
    for d in ("src/a/b", ".git/objects", "node_modules/x", "build", "docs"):
        (root / d).mkdir(parents=True)
    dirs, cut = folders_to_watch(root)
    names = {Path(d).relative_to(root).as_posix() for d in dirs}
    assert names == {".", "src", "src/a", "src/a/b", "docs"} and not cut
    dirs, cut = folders_to_watch(root, max_dirs=3)
    assert len(dirs) == 3 and cut                                    # shallow folders first
    assert {Path(d).relative_to(root).as_posix() for d in dirs} == {".", "docs", "src"}
