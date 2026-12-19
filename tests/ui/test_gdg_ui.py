"""Gaday DevGuide's window: starting Ollama and picking an installed model, learning a folder, asking (with the
answer's file links), running out of memory, and closing (Ollama is stopped by its OllamaLife)."""
from __future__ import annotations

import time

import pytest
from PySide6.QtWidgets import QApplication

from tests.fake_ollama import make_model


def pump(until=None, timeout=20.0):
    end = time.time() + timeout
    while time.time() < end:
        QApplication.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.01)
    return until is None


class Life:
    def __init__(self, client):
        self.client = client
        self.used: list = []
        self.closed = 0

    def ensure(self):
        return True

    def use(self, *models):
        self.used.append(models)

    def close(self):
        self.closed += 1
        return {}


@pytest.fixture
def gdg(qapp, fake, client, tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    fake.models.clear()
    fake.models["gemma4:26b"] = make_model("gemma4:26b", capabilities=("completion", "tools"), size=17_000_000_000)
    fake.models["gemma4:e4b"] = make_model("gemma4:e4b", capabilities=("completion", "tools"), size=9_000_000_000)
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "shop.py").write_text("TAX_RATE = 0.2\n\n\nclass Cart:\n    def total(self, items):\n"
                                          "        return sum(items) * (1 + TAX_RATE)\n", encoding="utf-8")
    (root / "README.md").write_text("# Shop\n", encoding="utf-8")
    from gdg import window as W
    from gdg.shell import Settings
    life = Life(client)
    informed = []
    monkeypatch.setattr(W.frameless, "inform", lambda *a, **k: informed.append(a[1]))
    w = W.DevGuideWindow(client, settings=Settings(), life=life, pick_folder=lambda: str(root),
                         confirm=lambda *a: False)
    w.resize(1200, 800)
    w.show()
    assert pump(lambda: w.ready)

    class E:
        pass
    e = E()
    e.w, e.life, e.root, e.fake, e.informed, e.tmp = w, life, root, fake, informed, tmp_path
    yield e
    w.close()
    pump(timeout=0.2)


def test_it_starts_with_the_best_installed_model(gdg):
    w = gdg.w
    assert w.model == "gemma4:26b"
    assert [w.model_box.itemData(i) for i in range(w.model_box.count())] == ["gemma4:26b", "gemma4:e4b"]
    assert "Ready" in w.status.text()
    assert w.project is None and w.pages.currentIndex() == 0


def test_learn_a_folder_then_ask_about_it(gdg):
    w, fake = gdg.w, gdg.fake
    w.learn_folder()
    assert pump(lambda: w.project is not None and w.project.learned and not w.busy, 60)
    assert w.project.name == "shop" and w.project.files >= 2
    assert w.pages.currentIndex() == 1
    fake.reply_for = lambda model, msgs: ["Tax is added in ", "`src/shop.py` by `Cart.total` (TAX_RATE)."]
    w.input.setPlainText("Where is tax added?")
    w.send_or_stop()
    assert pump(lambda: not w.busy, 60)
    assert [m["role"] for m in w.chat] == ["user", "assistant"]
    answer = w.chat[-1]["content"]
    assert "Cart.total" in answer and "(gdg:src/shop.py?line=1)" in answer
    assert gdg.life.used and gdg.life.used[-1][0] == "gemma4:26b"
    # the conversation is kept with the project
    from gdg.projects import load_chat
    assert load_chat(w.project)[-1]["content"] == answer
    w.new_conversation()
    assert w.chat == [] and load_chat(w.project) == []


def test_not_enough_memory_names_smaller_installed_models(gdg):
    w, fake = gdg.w, gdg.fake
    w.learn_folder()
    assert pump(lambda: w.project is not None and w.project.learned and not w.busy, 60)
    fake.chat_errors["gemma4:26b"] = (500, "model requires more system memory (19.0 GiB) than is available (7.5 GiB)")
    w.ask("Where is tax?")
    assert pump(lambda: not w.busy, 60)
    text = w.chat[-1]["content"]
    assert "Not enough memory" in text and "gemma4:e4b" in text
    sizes = [b.get("options", {}).get("num_ctx") for b in fake.chat_log if b["model"] == "gemma4:26b"]
    assert sizes[0] > sizes[-1] and sizes[-1] == 4096                     # it tried with less before giving up


def test_a_drive_or_a_file_that_is_not_a_program_is_refused(gdg):
    w = gdg.w
    import os
    w._learn_new("folder", os.path.abspath(os.sep))
    txt = gdg.tmp / "notes.txt"
    txt.write_text("x")
    w._learn_new("program", str(txt))
    assert w.store.items == [] and gdg.informed == ["Pick a project folder", "Pick a program"]


def test_closing_hands_ollama_back(gdg):
    gdg.w.close()
    pump(timeout=0.3)
    assert gdg.life.closed == 1


def test_the_window_uses_the_devguide_logo(gdg):
    from gdg import brand
    assert brand.logo_path().name == "gdg_logo.png" and brand.logo_path().is_file()
    assert brand.ico_path().is_file()
    assert not QApplication.windowIcon().isNull() or not gdg.w.windowIcon().isNull()


def test_the_greeting_is_written_again_once_learnt(gdg):
    w = gdg.w
    w.learn_folder()
    assert "Learning it first" in w.hello_view.toPlainText() or w.project.learned
    assert pump(lambda: w.project is not None and w.project.learned and not w.busy, 60)
    pump(timeout=0.2)
    text = w.hello_view.toPlainText()
    assert "Learning it first" not in text and "How is this project organised" in text


def test_a_prompt_that_never_fits_says_so_plainly(gdg):
    w, fake = gdg.w, gdg.fake
    w.learn_folder()
    assert pump(lambda: w.project is not None and w.project.learned and not w.busy, 60)
    fake.chat_errors["gemma4:26b"] = (400, "the prompt is longer than the context length currently available to the "
                                           "model; shorten the prompt, adjust the context length in settings, or use a "
                                           "model with a longer context length")
    w.ask("Where is tax?")
    assert pump(lambda: not w.busy, 60)
    text = w.chat[-1]["content"]
    assert "The question did not fit." in text and "Ctrl+L" in text and "Something went wrong" not in text
    tries = [b for b in fake.chat_log if b["model"] == "gemma4:26b"]
    assert len(tries) == 4                                              # the first try and three with less
    assert len(str(tries[-1]["messages"])) < len(str(tries[0]["messages"]))
