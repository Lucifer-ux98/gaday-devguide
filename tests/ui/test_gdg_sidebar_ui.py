"""Gaday DevGuide's sidebar hides and shows as in Gaday AI: ‹ / › or Ctrl+B, a slide, remembered between sessions,
and folded away by itself in a narrow window (until the window is wide again or the person chooses)."""
from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tests.fake_ollama import make_model


def pump(until=None, timeout=5.0):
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

    def ensure(self):
        return True

    def use(self, *models):
        pass

    def close(self):
        return {}


@pytest.fixture
def make(qapp, fake, client, tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    fake.models.clear()
    fake.models["gemma4:26b"] = make_model("gemma4:26b", capabilities=("completion", "tools"))
    from gdg.shell import Settings
    from gdg.window import DevGuideWindow
    made = []

    def new(width=1200):
        w = DevGuideWindow(client, settings=Settings(), life=Life(client), start=False)
        w.resize(width, 760)
        w.show()
        pump(timeout=0.3)
        made.append(w)
        return w
    yield new
    for w in made:
        w.close()
    pump(timeout=0.1)


def _settled(w):
    return w._side_anim is None


def test_it_starts_shown_and_hides_with_the_button(make):
    from gdg.window import SIDEBAR_W
    w = make()
    assert w.side_clip.width() == SIDEBAR_W and w.sidebar.isVisible() and w.side_toggle.text() == "‹"
    w.side_toggle.click()
    assert pump(lambda: _settled(w))
    assert w.side_clip.width() == 0 and not w.sidebar.isVisible() and w.side_toggle.text() == "›"
    w.side_toggle.click()
    assert pump(lambda: _settled(w))
    assert w.side_clip.width() == SIDEBAR_W and w.sidebar.isVisible()
    assert w.sidebar.geometry().x() == 0 and w.sidebar.width() == SIDEBAR_W     # its own full width, never squeezed


def test_ctrl_b_and_it_slides(make):
    w = make()
    w.activateWindow()
    QTest.keyClick(w, Qt.Key.Key_B, Qt.KeyboardModifier.ControlModifier)
    widths = []
    pump(lambda: widths.append(w.side_clip.width()) or _settled(w))
    assert w.side_clip.width() == 0
    assert any(0 < x < 272 for x in widths)                             # it slid, not jumped


def test_the_choice_is_remembered(make):
    w = make()
    w.toggle_sidebar()
    assert pump(lambda: _settled(w))
    assert w.db.get_setting("sidebar_open") is False
    w2 = make()
    assert w2.side_clip.width() == 0 and w2.side_toggle.text() == "›"


def test_a_narrow_window_folds_it_and_a_wide_one_brings_it_back(make):
    from gdg.window import NARROW_W, SIDEBAR_W
    w = make()
    w.resize(NARROW_W - 100, 700)
    assert pump(lambda: _settled(w) and w.side_clip.width() == 0)
    assert w.db.get_setting("sidebar_open", True) is True                # folded by width: not a choice
    w.resize(NARROW_W + 200, 700)
    assert pump(lambda: _settled(w) and w.side_clip.width() == SIDEBAR_W)


def test_a_choice_in_a_narrow_window_wins(make):
    from gdg.window import NARROW_W, SIDEBAR_W
    w = make()
    w.resize(NARROW_W - 100, 700)
    assert pump(lambda: _settled(w) and w.side_clip.width() == 0)
    w.toggle_sidebar()                                                 # shown on purpose
    assert pump(lambda: _settled(w) and w.side_clip.width() == SIDEBAR_W)
    w.toggle_sidebar()                                                 # hidden on purpose
    assert pump(lambda: _settled(w))
    w.resize(NARROW_W + 200, 700)
    pump(timeout=0.5)
    assert w.side_clip.width() == 0                                    # widening does not undo a choice


def test_the_button_is_clickable_in_the_title_area(make):
    w = make()
    assert w.side_toggle in w.caption_widgets
    c = w.side_toggle.mapTo(w, w.side_toggle.rect().center())
    assert w._interactive_at(c.x(), c.y())
