"""Gaday DevGuide reads a .NET program's structure (gdg/dotnet.py, with dnfile): the names its metadata lists in plain
view, never its code, and never by running it. Test data: tests/data/dotnet/ClrLoader.dll (clr-loader, MIT)."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("dnfile")

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "tests" / "data" / "dotnet" / "ClrLoader.dll"


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))


def _types(info):
    return {f"{t['ns']}.{t['name']}": t for t in info["types"]}


def test_the_assembly_and_what_it_references():
    from gdg.dotnet import read_dotnet
    info = read_dotnet(SAMPLE)
    assert info["assembly"] == "ClrLoader" and info["version"] == "1.0.0.0"
    assert [n for n, _v in info["refs"]] == ["mscorlib", "System.Core", "System"]
    assert info["type_count"] == 4


def test_types_methods_and_properties():
    from gdg.dotnet import read_dotnet
    t = _types(read_dotnet(SAMPLE))
    loader = t["ClrLoader.ClrLoader"]
    assert loader["kind"] == "class" and loader["public"] and loader["abstract"]
    assert {"Close", "CreateAppDomain", "GetFunction", "Initialize"} <= set(loader["methods"])
    assert "Print (private)" in loader["methods"]
    assert loader["methods"].index("Close") < loader["methods"].index("Print (private)")    # public ones first
    assert loader["properties"] == ["AssemblyDirectory"]
    assert not any(m.startswith(("get_", "set_", ".ctor")) for m in loader["methods"])
    entry = t["ClrLoader.DomainSetup.EntryPoint"]                     # nested: under its outer type and namespace
    assert entry["kind"] == "delegate"
    assert t["ClrLoader.DomainData"]["public"] is False


def test_the_note_for_the_guide():
    from gdg.dotnet import describe, read_dotnet
    text = describe(read_dotnet(SAMPLE), "ClrLoader.dll")
    assert "## Assembly\n- ClrLoader 1.0.0.0" in text
    assert "### ClrLoader" in text and "public abstract class ClrLoader — methods: Close" in text
    assert "public delegate DomainSetup.EntryPoint" in text
    assert "not read or decompiled" in text


def test_overloads_show_once_with_a_count():
    from gdg.dotnet import describe
    info = {"assembly": "A", "version": "1.0.0.0", "refs": [], "pinvoke": [], "resources": [], "type_count": 1,
            "types": [{"ns": "N", "name": "C", "kind": "class", "public": True, "base": "", "abstract": False,
                       "sealed": False, "methods": ["Run ×3", "Stop"], "properties": [], "events": ["Done"]}]}
    text = describe(info, "a.exe")
    assert "- public class C — methods: Run ×3, Stop; events: Done" in text


def test_frameworks_from_the_references():
    from gdg.dotnet import frameworks
    info = {"refs": [("PresentationFramework", "4.0.0.0"), ("Newtonsoft.Json", "13.0.0.0"),
                     ("Microsoft.EntityFrameworkCore.Sqlite", "8.0.0.0"), ("System", "4.0.0.0")]}
    assert frameworks(info) == ["WPF (Windows Presentation Foundation)", "Entity Framework Core (a database)",
                                "Json.NET"]
    assert frameworks({"refs": [("System.Windows.Forms", "4.0.0.0")]}) == ["Windows Forms"]


def test_native_calls_are_listed():
    from gdg.dotnet import describe
    info = {"assembly": "A", "version": "1", "refs": [], "resources": ["icon.png"], "type_count": 0, "types": [],
            "pinvoke": [("user32.dll", "MessageBoxW"), ("user32.dll", "FindWindowW"), ("kernel32.dll", "Sleep")]}
    text = describe(info, "a.exe")
    assert "- user32.dll: FindWindowW, MessageBoxW" in text and "- kernel32.dll: Sleep" in text
    assert "## Files embedded in it (resources)\nicon.png" in text


def test_programs_that_are_not_dotnet_or_not_programs():
    import importlib.util
    from gdg.dotnet import read_dotnet
    st = importlib.util.find_spec("setuptools")                 # a small native Windows program it ships, if installed
    folder = Path(st.origin).parent if st and st.origin else None
    native = next((p for p in (folder / n for n in ("cli-64.exe", "cli.exe")) if p.is_file()), None) if folder else None
    if native is not None:
        assert read_dotnet(native) is None
    assert read_dotnet(ROOT / "README.md") is None


def test_without_dnfile_it_is_simply_left_out(monkeypatch):
    import builtins
    from gdg import dotnet
    real = builtins.__import__

    def no_dnfile(name, *a, **k):
        if name == "dnfile":
            raise ImportError("no dnfile")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_dnfile)
    assert dotnet.read_dotnet(SAMPLE) is None


def test_learning_a_dotnet_program(tmp_path, monkeypatch):
    from gdg.guide import GuideTools
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore

    def refuse(*a, **k):
        raise AssertionError("DevGuide must never run the program it learns")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    folder = tmp_path / "Loader"
    folder.mkdir()
    target = folder / "ClrLoader.dll"
    shutil.copy(SAMPLE, target)
    p = learn(ProjectStore().add("program", str(target)))
    assert p.summary["dotnet_types"] == 4 and p.summary["made_with"][0].startswith(".NET")
    ix = open_index(p)
    note = ix.read_text("@program/ClrLoader.dll/dotnet.md")
    assert note and "CreateAppDomain" in note
    overview = ix.read_text("@program/ClrLoader.dll/overview.md")
    assert "## .NET" in overview and "4 types in 1 namespaces" in overview and "dotnet.md" in overview
    hits = ix.search("CreateAppDomain", 5)
    assert any(h.path == "@program/ClrLoader.dll/dotnet.md" for h in hits)
    assert "## .NET" in GuideTools(ix).t_overview()
    ix.close()


def test_the_guide_is_told_about_the_note():
    from gdg.guide import SYSTEM
    assert "dotnet.md lists its namespaces, classes, methods and properties" in SYSTEM


def test_packaging_has_dnfile():
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    spec = (ROOT / "packaging" / "gdg.spec").read_text(encoding="utf-8")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    assert "dnfile" in req and '"dnfile"' in spec and '"pefile"' in spec and "malwarefrank/dnfile" in notices
    assert (ROOT / "tests" / "data" / "dotnet" / "LICENSE-clr-loader.txt").is_file()


def test_reading_takes_little_time():
    import time
    from gdg.dotnet import read_dotnet
    t = time.perf_counter()
    for _ in range(5):
        read_dotnet(SAMPLE)
    assert time.perf_counter() - t < 5.0
    assert sys.modules.get("dnfile") is not None
