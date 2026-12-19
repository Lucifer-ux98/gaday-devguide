"""``Gaday DevGuide.exe --check report.txt``: the packaged program checks itself before it becomes an installer
(scripts/build_gdg.py runs this). Nothing needs Ollama or the network. The report ends with
"RESULT: ALL CHECKS PASSED" or lists what failed."""
from __future__ import annotations

import os
import sys
import tempfile
import traceback
from pathlib import Path


def run_check(report: str) -> int:
    lines: list[str] = []
    failed: list[str] = []

    def check(name, fn):
        try:
            note = fn()
            lines.append(f"OK    {name}" + (f": {note}" if note else ""))
        except Exception as e:
            failed.append(name)
            lines.append(f"FAIL  {name}: {type(e).__name__}: {e}")
            lines.append("      " + traceback.format_exc().replace("\n", "\n      "))

    def version():
        from . import APP_NAME, __version__
        return f"{APP_NAME} {__version__}, Python {sys.version.split()[0]}, frozen={getattr(sys, 'frozen', False)}"

    def logo():
        from . import brand
        assert brand.logo_path() is not None and brand.logo_path().is_file(), "the logo is missing"
        assert brand.ico_path() is not None and brand.ico_path().is_file(), "the icon is missing"
        return brand.logo_path().name

    def languages():
        from app import i18n
        got = []
        for lang in ("ru", "ko"):
            i18n.load(lang)
            t = i18n.tr("Learn a folder")
            assert t and t != "Learn a folder", f"{lang}: DevGuide's texts are not translated"
            got.append(f"{lang}: {t}")
        i18n.load("en")
        return "; ".join(got)

    def window_imports():
        import importlib
        importlib.import_module("gdg.window")
        bad = [m for m in sys.modules if m.startswith(("app.licensing", "app.ui.controller", "app.harness.", "app.pc",
                                                         "app.remote")) and m != "app.harness.winjob"]
        assert not bad, f"Gaday AI's own parts were loaded: {bad}"
        return ""

    def ollama_starter():
        from .ollama_life import OllamaLife

        class NoOllama:
            def is_reachable(self):
                return False
        life = OllamaLife(NoOllama(), gaday_open=lambda: False)     # the engine manager and its Windows job object
        out = life.close()
        assert out.get("stopped") is False, out
        return type(life.engines).__name__

    def learning():
        from .learn import learn, open_index
        from .projects import ProjectStore
        with tempfile.TemporaryDirectory(prefix="gdg_check_") as tmp:
            os.environ["GDG_DATA_DIR"] = str(Path(tmp) / "data")
            root = Path(tmp) / "proj"
            root.mkdir()
            (root / "main.py").write_text("def launch():\n    '''Starts the rocket.'''\n    return 1\n", encoding="utf-8")
            (root / "README.md").write_text("# Rocket\nRun main.py to launch.\n", encoding="utf-8")
            p = learn(ProjectStore().add("folder", str(root)))
            ix = open_index(p)
            hits = ix.search("launch rocket", 3)
            ix.close()
            assert p.files >= 2 and hits, "the test project was not learnt"
            os.environ.pop("GDG_DATA_DIR", None)
            return f"{p.files} files, {p.passages} passages"

    def reading_programs():
        from . import exe as E
        target = Path(sys.executable)
        if target.suffix.lower() != ".exe":
            return "skipped (not on Windows)"
        info = E.read_pe(target)
        assert info.imports, "no libraries were read from the program's own file"
        return f"{target.name}: {info.machine}, {len(info.imports)} libraries"

    def code_structure():
        from . import syntax
        langs = syntax.available()
        missing = sorted({lang for _m, _a, lang in syntax.GRAMMARS.values()} - set(langs))
        assert not missing, f"tree-sitter grammars missing: {missing}"
        got = syntax.analyse("a.cs", "class Cart { decimal Total() { return Tax(1); } }")
        assert got is not None and [d.qual for d in got[0]] == ["Cart", "Cart.Total"], got
        return f"{len(langs)} languages"

    def reading_documents():
        from .related import html_text, rtf_text
        assert html_text("<h1>Help</h1><p>x</p>").startswith("# Help")
        assert rtf_text(r"{\rtf1 Hello\par}") == "Hello"
        import importlib
        for m in ("app.backend.documents", "docx", "pypdf", "dnfile", "dulwich.repo", "dulwich.patch"):
            importlib.import_module(m)
        return "HTML, RTF, PDF, Word, .NET metadata, git history"

    def models_panel():                               # 1.1.0: the gear (Ollama and models)
        import importlib
        importlib.import_module("gdg.models_panel")
        from app.backend.model_catalog import parse_model_id
        assert parse_model_id("name:tag").short == "name:tag"
        import httpx  # noqa: F401  (ollama.com and the registry)
        return "Ollama and models, the model catalog"

    for name, fn in (("version", version), ("logo", logo), ("languages", languages), ("window", window_imports),
                     ("starting Ollama", ollama_starter), ("Ollama and models", models_panel),
                     ("code structure (tree-sitter)", code_structure), ("learning a folder", learning), ("reading a program", reading_programs),
                     ("reading documentation", reading_documents)):
        check(name, fn)
    lines.append("")
    lines.append("RESULT: ALL CHECKS PASSED" if not failed else "RESULT: FAILED: " + ", ".join(failed))
    Path(report).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0 if not failed else 1
