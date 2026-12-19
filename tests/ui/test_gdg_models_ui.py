"""Gaday DevGuide 1.1.0: the gear next to the model box (Ollama and models): Ollama's state, the installed models,
suggestions from the catalog with their sizes, a typed name checked first, downloading only after a yes (then the model
box lists it), cancelling, and removing a model only after a yes."""
from __future__ import annotations

import pytest

from app.backend.hardware import FitEstimate, FitLevel, HardwareProfile
from app.backend.model_catalog import CatalogEntry, ModelId, Recommendation, UnknownModel, parse_model_id
from tests.ui.test_gdg_ui import gdg, pump  # noqa: F401  (the DevGuide window fixture)

GB = 1024 ** 3


class Catalog:
    """Stands in for Gaday AI's ModelCatalog (ollama.com and the registry): names made up for the test."""

    def __init__(self, fail=False):
        self.fail, self.asked = fail, []
        self.sizes = {"testcoder:7b": 5 * GB, "testchat:4b": 3 * GB, "testembed:latest": GB // 2}

    def recommend(self, hw, category="general", *, models=6):
        self.asked.append(category)
        if self.fail:
            from app.backend.model_catalog import CatalogUnavailable
            raise CatalogUnavailable("offline")
        name = "testcoder:7b" if category == "coding" else "testchat:4b"
        return [Recommendation(CatalogEntry(parse_model_id(name), self.sizes[name], self.sizes[name]),
                               FitEstimate(FitLevel.GPU_FULL, self.sizes[name], 1.0, "fits"), "Largest that fits.")]

    def search(self, query="", capability=None, limit=12):
        self.asked.append(capability or query)
        return ["testembed"]

    def resolve(self, mid):
        mid = parse_model_id(mid) if isinstance(mid, str) else mid
        if mid.short not in self.sizes:
            raise UnknownModel(f"'{mid.short}' does not exist in the Ollama registry.")
        return CatalogEntry(mid, self.sizes[mid.short], self.sizes[mid.short])


HW = HardwareProfile(total_ram=32 * GB, available_ram=20 * GB, gpu_name="GPU", vram_total=8 * GB, vram_free=7 * GB)


def open_panel(e, catalog=None, answers=None):
    w = e.w
    w.catalog, w.hardware = catalog or Catalog(), HW
    asked = []

    def confirm(title, text, yes, no):
        asked.append((title, text))
        return (answers or {}).get(title, False)
    w.confirm = confirm
    w.models_btn.click()
    d = w._models_dlg
    assert pump(lambda: "Ollama is running" in d.ollama_state.text())
    return d, asked


def rows_text(box):
    out = []
    for i in range(box.count()):
        wdg = box.itemAt(i).widget()
        if wdg is not None:
            from PySide6.QtWidgets import QLabel
            out.append(" ".join(lb.text() for lb in wdg.findChildren(QLabel)))
    return out


def test_the_gear_shows_ollama_and_the_installed_models(gdg):  # noqa: F811
    d, _ = open_panel(gdg)
    assert gdg.w.models_btn.accessibleName() == "Ollama and models"
    assert pump(lambda: len(rows_text(d.installed_box)) == 2)
    text = " | ".join(rows_text(d.installed_box))
    assert "gemma4:26b" in text and "gemma4:e4b" in text and "GB" in text
    assert not d.install_btn.isVisible() and not d.start_btn.isVisible()
    assert pump(lambda: any("testcoder:7b" in r for r in rows_text(d.sugg_box)))     # coding first
    assert "Fits your graphics card" in " ".join(rows_text(d.sugg_box))
    d.kind_btns["embedding"].click()
    assert pump(lambda: any("testembed:latest" in r for r in rows_text(d.sugg_box)))
    assert "embedding" in gdg.w.catalog.asked


def test_a_download_asks_first_then_the_model_box_lists_it(gdg):  # noqa: F811
    gdg.fake.pull_catalog["testcoder:7b"] = 5 * GB
    d, asked = open_panel(gdg)
    assert pump(lambda: any("testcoder:7b" in r for r in rows_text(d.sugg_box)))
    d.download("testcoder:7b", 5 * GB)                                    # the person says no
    assert asked and asked[-1][0] == "Download a model" and "5.0 GB" in asked[-1][1]
    assert "testcoder:7b" not in gdg.fake.models and d._cancel is None
    gdg.w.confirm = lambda title, text, yes, no: title == "Download a model"
    d.host.confirm = gdg.w.confirm
    d.download("testcoder:7b", 5 * GB)
    assert pump(lambda: "is installed" in d.msg.text(), timeout=20)
    assert "testcoder:7b" in gdg.fake.models
    assert pump(lambda: gdg.w.model_box.findData("testcoder:7b") >= 0)  # DevGuide can answer with it now


def test_a_typed_name_is_checked_before_it_can_be_downloaded(gdg):  # noqa: F811
    d, _ = open_panel(gdg)
    d.entry.setText("not a name!")
    d.check_btn.click()
    assert "not a valid Ollama model identifier" in d.msg.text()
    d.entry.setText("nosuch:1b")
    d.check_btn.click()
    assert pump(lambda: "does not exist" in d.msg.text())
    d.entry.setText("testchat:4b")
    d.check_btn.click()
    assert pump(lambda: "exists" in d.msg.text() and any("testchat:4b" in r for r in rows_text(d.sugg_box)))
    d.entry.setText("something:cloud")
    d.check_btn.click()
    assert pump(lambda: "servers" in d.msg.text())


def test_offline_suggestions_still_leave_typing_a_name(gdg):  # noqa: F811
    d, _ = open_panel(gdg, catalog=Catalog(fail=True))
    assert pump(lambda: "could not be reached" in d.sugg_note.text())


def test_cancelling_a_download_keeps_what_was_downloaded(gdg):  # noqa: F811
    gdg.fake.pull_catalog["testchat:4b"] = 3 * GB
    gdg.fake.pull_delay = 0.3
    d, _ = open_panel(gdg, answers={"Download a model": True})
    d.download("testchat:4b", 3 * GB)
    assert d.dl.isVisible()
    d.download("testcoder:7b", 5 * GB)                                    # one at a time
    assert "One download at a time" in d.msg.text()
    d.cancel()
    assert pump(lambda: "cancelled" in d.msg.text().lower(), timeout=20)
    assert not d.dl.isVisible() and d._cancel is None


def test_removing_a_model_asks_first(gdg):  # noqa: F811
    d, asked = open_panel(gdg)
    d.remove("gemma4:e4b")                                                # no
    assert asked[-1][0] == "Remove this model?" and "gemma4:e4b" in asked[-1][1]
    assert gdg.fake.deleted == []
    d.host.confirm = lambda title, text, yes, no: True
    d.remove("gemma4:e4b")
    assert pump(lambda: gdg.fake.deleted == ["gemma4:e4b"])
    assert pump(lambda: "was removed" in d.msg.text())
    assert pump(lambda: gdg.w.model_box.findData("gemma4:e4b") < 0)


def test_without_ollama_it_offers_to_install_it(gdg, monkeypatch):  # noqa: F811
    from app.backend.ollama_client import OllamaClient
    w = gdg.w
    dead = OllamaClient("http://127.0.0.1:9", retries=0, executable_finder=lambda: None)
    w.catalog, w.hardware = Catalog(), HW
    w.client = dead
    from gdg.models_panel import ModelsDialog
    d = ModelsDialog(w, catalog=w.catalog, hardware=HW)
    assert pump(lambda: "not installed" in d.ollama_state.text())
    assert d.install_btn.isVisibleTo(d) and not d.start_btn.isVisibleTo(d)
    d.close()
