"""Gaday DevGuide (the separate program in gdg/): learning folders and programs, the answer loop with a fake Ollama,
running out of graphics memory, and what it keeps on disk. Nothing here needs Ollama, Windows or a network."""
from __future__ import annotations

import re
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))
    return tmp_path / "gdg_data"


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "shop.py").write_text(
        "TAX_RATE = 0.2\n\n\nclass Cart:\n    \"\"\"The shopping cart.\"\"\"\n\n"
        "    def total(self, items):\n        return sum(p * q for p, q in items) * (1 + TAX_RATE)\n", encoding="utf-8")
    (root / "src" / "app.py").write_text("from src.shop import Cart\n\n\ndef main():\n    print(Cart().total([]))\n",
                                         encoding="utf-8")
    (root / "README.md").write_text("# Shop\n\nA tiny shop. Prices include tax (see TAX_RATE).\n", encoding="utf-8")
    (root / ".env").write_text("API_KEY=secret-do-not-read\n", encoding="utf-8")
    return root


def _setuptools_exe() -> Path | None:
    try:
        import setuptools
    except ImportError:
        return None
    for name in ("cli-64.exe", "gui-64.exe", "cli-32.exe", "cli.exe"):
        p = Path(setuptools.__file__).parent / name
        if p.is_file():
            return p
    return None


# ---------------------------------------------------------------------------------------------------- the store
def test_projects_are_kept_with_their_conversations(tmp_path, gdg_home):
    from gdg.projects import ProjectStore, load_chat, save_chat
    root = _project(tmp_path)
    store = ProjectStore()
    p = store.add("folder", str(root))
    assert store.add("folder", str(root)).id == p.id                  # the same folder is one project
    save_chat(p, [{"role": "user", "text": "hi"}])
    again = ProjectStore()
    assert [x.name for x in again.items] == ["shop"]
    assert load_chat(again.get(p.id)) == [{"role": "user", "text": "hi"}]
    again.rename(p.id, "My shop")
    assert ProjectStore().get(p.id).name == "My shop"
    again.forget(p.id)
    assert ProjectStore().items == []
    assert str(gdg_home) in str(again.path)


# ---------------------------------------------------------------------------------------------------- learning
def test_learning_a_folder_reads_its_files_but_never_secrets_and_makes_a_map(tmp_path):
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    root = _project(tmp_path)
    p = learn(ProjectStore().add("folder", str(root)))
    assert p.learned and p.files >= 3 and p.passages > 0
    ix = open_index(p)
    known = set(ix.known_files())
    assert {"src/shop.py", "src/app.py", "README.md"} <= known
    assert ".env" not in known
    hits = ix.search("TAX_RATE cart total", 5)
    assert any(h.path == "src/shop.py" for h in hits)
    m = ix.read_text("@map/project-map.md")
    assert "src/shop.py" in m and "Cart" in m
    assert (root / ".env").read_text() == "API_KEY=secret-do-not-read\n"        # nothing in the project changed


def test_learning_again_only_reads_what_changed(tmp_path):
    from gdg.learn import learn
    from gdg.projects import ProjectStore
    root = _project(tmp_path)
    store = ProjectStore()
    p = learn(store.add("folder", str(root)))
    first = p.passages
    (root / "src" / "extra.py").write_text("def refund(order):\n    return order.total\n", encoding="utf-8")
    p = learn(p)
    assert p.files >= 4 and p.passages > first


def test_a_missing_folder_says_so(tmp_path):
    from gdg.learn import learn
    from gdg.projects import ProjectStore
    root = _project(tmp_path)
    p = ProjectStore().add("folder", str(root))
    shutil.rmtree(root)
    with pytest.raises(FileNotFoundError):
        learn(p)


def test_a_program_is_read_and_never_run(tmp_path, monkeypatch):
    exe = _setuptools_exe()
    if exe is None:
        pytest.skip("no Windows program to read here")
    import subprocess

    from gdg import exe as E
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore

    def refuse(*a, **k):
        raise AssertionError("DevGuide must never run the program it learns")
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    folder = tmp_path / "tool"
    folder.mkdir()
    target = folder / "tool.exe"
    shutil.copy(exe, target)
    (folder / "README.txt").write_text("Tool: run tool.exe --help for the options.\n", encoding="utf-8")
    info = E.read_pe(target)
    assert info.bits in (32, 64) and info.machine
    assert any(d.lower() == "kernel32.dll" for d in info.imports)
    p = learn(ProjectStore().add("program", str(target)))
    assert p.kind == "program" and p.learned
    ix = open_index(p)
    overview = ix.read_text("@program/tool.exe/overview.md")
    assert "tool.exe" in overview and "KERNEL32" in overview.upper()
    assert "README.txt" in set(ix.known_files())
    assert p.summary.get("bits") in (32, 64)


def test_a_file_that_is_not_a_program_is_refused(tmp_path):
    from gdg import exe as E
    f = tmp_path / "fake.exe"
    f.write_bytes(b"MZ" + b"\0" * 100)
    with pytest.raises(Exception):
        E.read_pe(f)
    g = tmp_path / "text.exe"
    g.write_text("hello")
    with pytest.raises(Exception):
        E.read_pe(g)


def test_version_info_is_read():
    from gdg.exe import parse_version

    def u16(s):
        return (s + "\0").encode("utf-16-le")

    def blk(key, value=b"", children=b"", text=True):
        head_key = u16(key)
        body = head_key
        while (6 + len(body)) % 4:
            body += b"\0"
        vlen = len(value) // 2 if text else len(value)
        body += value
        while (6 + len(body)) % 4:
            body += b"\0"
        body += children
        return struct.pack("<HHH", 6 + len(body), vlen, 1 if text else 0) + body

    strings = blk("040904b0", children=blk("CompanyName", u16("Acme")) + b"" + blk("ProductName", u16("Rocket")))
    raw = blk("VS_VERSION_INFO", b"", blk("StringFileInfo", children=strings), text=False)
    got = parse_version(raw)
    assert got.get("CompanyName") == "Acme" and got.get("ProductName") == "Rocket"


# ---------------------------------------------------------------------------------------------------- answering
@dataclass
class Chunk:
    content: str = ""
    tool_calls: list = field(default_factory=list)


class FakeOllama:
    """Answers from a script: each chat turn is a list of chunks, or an exception to raise."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.seen: list[dict] = []

    def chat_stream(self, model, messages, options=None, keep_alive=None, tools=None, cancel=None, think=None):
        self.seen.append({"messages": messages, "options": dict(options or {}), "tools": tools})
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        yield from turn

    def embed(self, model, texts):
        return [[0.0] * 4 for _ in texts]


def _guide(tmp_path, client, **kw):
    from gdg.guide import Guide
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("folder", str(_project(tmp_path))))
    return Guide(client, open_index(p), "gemma4:26b", project=p, **kw)


def test_an_answer_uses_the_tools_then_cites_what_it_read(tmp_path):
    client = FakeOllama([
        [Chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": "src/shop.py"}}}])],
        [Chunk("Prices get tax in `src/shop.py`: "), Chunk("`Cart.total` multiplies by 1 + TAX_RATE (0.2).")],
    ])
    g = _guide(tmp_path, client)
    events = list(g.ask("How is tax added?"))
    kinds = [e.kind for e in events]
    assert "tool" in kinds and kinds[-1] == "done"
    done = events[-1]
    assert "TAX_RATE" in done.text and "Check:" not in done.text
    assert any("shop.py" in s.label for s in done.sources)
    # the model saw the file's lines, and the project's facts
    tool_msgs = [m for m in client.seen[1]["messages"] if m.get("role") == "tool"]
    assert "TAX_RATE = 0.2" in tool_msgs[0]["content"]
    assert "shop" in client.seen[0]["messages"][0]["content"]
    assert g.history[-1][0] == "How is tax added?"


def test_secrets_and_paths_outside_the_project_are_not_read(tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("private")
    client = FakeOllama([
        [Chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": ".env"}}},
                           {"function": {"name": "read_file", "arguments": {"path": "../outside.txt"}}},
                           {"function": {"name": "read_file", "arguments": {"path": str(outside)}}}])],
        [Chunk("I could not read those.")],
    ])
    g = _guide(tmp_path, client)
    list(g.ask("What is the API key?"))
    tool_text = " ".join(m["content"] for m in client.seen[1]["messages"] if m.get("role") == "tool")
    assert "secret-do-not-read" not in tool_text and "private" not in tool_text


def test_a_made_up_file_name_is_flagged(tmp_path):
    client = FakeOllama([[Chunk("Tax is in `src/billing/taxes.py`.")]])
    done = list(_guide(tmp_path, client).ask("Where is tax?"))[-1]
    assert "Check:" in done.text and "src/billing/taxes.py" in done.text


def test_out_of_memory_tries_again_with_a_smaller_context(tmp_path):
    from gdg.guide import NUM_CTX
    client = FakeOllama([
        RuntimeError("model requires more system memory (12.3 GiB) than is available (8.1 GiB)"),
        [Chunk("Tax is added in `src/shop.py` by `Cart.total`.")],
    ])
    g = _guide(tmp_path, client)
    events = list(g.ask("Where is tax added?"))
    assert events[-1].kind == "done" and "Cart.total" in events[-1].text
    assert client.seen[0]["options"]["num_ctx"] == NUM_CTX
    assert client.seen[1]["options"]["num_ctx"] == NUM_CTX // 2
    assert any(e.kind == "status" and "memory" in e.text.lower() for e in events)


def test_out_of_memory_at_the_smallest_context_is_reported(tmp_path):
    from gdg.guide import MIN_CTX
    client = FakeOllama([RuntimeError("CUDA error: out of memory")])
    g = _guide(tmp_path, client, num_ctx=MIN_CTX)
    with pytest.raises(RuntimeError):
        list(g.ask("Where is tax?"))


def test_other_errors_are_not_retried(tmp_path):
    client = FakeOllama([ConnectionError("Ollama is not running")])
    with pytest.raises(ConnectionError):
        list(_guide(tmp_path, client).ask("Where is tax?"))
    assert len(client.seen) == 1


def test_long_earlier_answers_are_cut_to_save_memory(tmp_path):
    from gdg.guide import HISTORY_ANSWER_CHARS
    client = FakeOllama([[Chunk("Short answer about `src/shop.py`.")]])
    g = _guide(tmp_path, client, history=[("first?", "x" * (HISTORY_ANSWER_CHARS * 3))])
    list(g.ask("second?"))
    sent = [m for m in client.seen[0]["messages"] if m.get("role") == "assistant"]
    assert len(sent[0]["content"]) <= HISTORY_ANSWER_CHARS + 5


def test_the_context_fits_the_graphics_card():
    from gdg.guide import MIN_CTX, NUM_CTX, context_for, is_memory_error
    gb = 1024 ** 3
    assert context_for(4 * gb, 24 * gb) == NUM_CTX                   # small model, big card
    assert context_for(16 * gb, 24 * gb) < NUM_CTX                   # the model fills most of it
    assert context_for(30 * gb, 12 * gb) == MIN_CTX                  # does not fit: runs partly on the processor
    assert context_for(4 * gb, None) == NUM_CTX                      # no card information: the default
    assert is_memory_error("model requires more system memory than is available")
    assert is_memory_error(RuntimeError("cudaMalloc failed: out of memory"))
    assert not is_memory_error("model 'x' not found")


def test_models_are_only_the_ones_installed():
    from gdg.guide import GuideModels

    @dataclass
    class M:
        name: str

    @dataclass
    class Show:
        capabilities: list

    class C:
        def list_models(self):
            return [M("bge-m3:latest"), M("llama3.2:3b"), M("gemma4:26b")]

        def show(self, name):
            return Show(["embedding"] if "bge" in name else ["completion", "tools"])

    gm = GuideModels(C())
    assert gm.embedding_model() == "bge-m3:latest"
    assert "bge-m3:latest" not in gm.chat_models()
    assert gm.default_model() == "gemma4:26b"
    assert gm.default_model(["llama3.2:3b"]) == "llama3.2:3b"
    assert GuideModels.__init__ and gm.default_model([]) == ""


# ---------------------------------------------------------------------------------------------------- the separate program
def test_devguide_does_not_load_gaday_ais_backend_or_licence():
    import subprocess
    import sys
    code = ("import sys, gdg.window, gdg.main, gdg.learn, gdg.guide;"
            "bad=[m for m in sys.modules if m.startswith(('app.ui.controller','app.licensing','app.ui.chat_view',"
            "'app.harness','app.pc','vendor'))];print(bad)")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120,
                         env={**__import__("os").environ, "QT_QPA_PLATFORM": "offscreen"},
                         cwd=str(Path(__file__).resolve().parents[1]))
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_devguide_keeps_its_data_apart(gdg_home):
    from gdg.paths import data_dir, logs_dir, projects_dir
    assert data_dir() == gdg_home
    assert projects_dir().parent == gdg_home and logs_dir().parent == gdg_home


# ---------------------------------------------------------------------------------------------------- a program's documentation
def _pdf_with(text: str) -> bytes:
    """A one-page PDF holding ``text`` (written by hand, so the test needs no PDF maker)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def _lnk_to(target: str) -> bytes:
    """A Windows shortcut whose LinkInfo names ``target`` (the part DevGuide reads)."""
    base = target.encode("latin-1") + b"\0"
    head = 0x1C
    vol = struct.pack("<IIII", 0x10, 3, 0, 0x10) + b"\0"
    info_body_off = head
    vol_off = info_body_off
    base_off = vol_off + len(vol)
    suffix_off = base_off + len(base)
    size = suffix_off + 1
    info = struct.pack("<IIIIIII", size, head, 1, vol_off, base_off, 0, suffix_off) + vol + base + b"\0"
    header = struct.pack("<I", 0x4C) + bytes(16) + struct.pack("<I", 0x02) + bytes(0x4C - 24)
    return header + info


@pytest.fixture
def installed(tmp_path, monkeypatch):
    exe = _setuptools_exe()
    if exe is None:
        pytest.skip("no Windows program to read here")
    pf = tmp_path / "Programs"
    app = pf / "Acme Rocket"
    (app / "bin").mkdir(parents=True)
    target = app / "bin" / "rocket.exe"
    shutil.copy(exe, target)
    (app / "docs").mkdir()
    (app / "docs" / "commands.html").write_text(
        "<html><head><title>Rocket commands</title><style>p{color:red}</style></head><body><h1>Commands</h1>"
        "<p>Use <b>--launch</b> to start the countdown.</p><ul><li>--abort stops it</li></ul>"
        "<script>var hidden='SCRIPT_TEXT'</script></body></html>", encoding="utf-8")
    (app / "README.rtf").write_text(r"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Rocket needs fuel.\par The tank holds 40 l"
                                    r"itres.\par Caf\'e9 mode \u8364? is extra.}", encoding="latin-1")
    (app / "Rocket User Guide.pdf").write_bytes(_pdf_with("Rocket user guide: press F5 to refuel."))
    import docx
    d = docx.Document()
    d.add_heading("Release notes", 1)
    d.add_paragraph("Version 2.0 adds night launches.")
    d.save(app / "release notes.docx")
    (app / "bin" / "rocket.1").write_text('.TH ROCKET 1\n.SH NAME\nrocket \\- launches rockets\n.SH OPTIONS\n.B --dry\n'
                                          "Pretend only.\n", encoding="utf-8")
    (app / "bin" / "rocket.txt").write_text("rocket.exe quick notes: hold Shift to skip the intro.\n", encoding="utf-8")
    (app / "bin" / "data.bin").write_bytes(b"\0" * 10)
    (app / "assets").mkdir()
    (app / "assets" / "sprites.txt").write_text("not documentation")
    pdata, roaming, local = tmp_path / "ProgramData", tmp_path / "Roaming", tmp_path / "Local"
    for d_ in (pdata, roaming, local):
        d_.mkdir()
    (roaming / "Rocket").mkdir()
    (roaming / "Rocket" / "settings.ini").write_text("password=hunter2\n")
    (roaming / "Rocket" / "Getting Started.txt").write_text("Getting started: open a launch pad first.\n")
    menu = pdata / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Rocket"
    menu.mkdir(parents=True)
    (menu / "Rocket website.url").write_text("[InternetShortcut]\nURL=https://example.com/rocket\n")
    (tmp_path / "Elsewhere").mkdir()
    far = tmp_path / "Elsewhere" / "rocket handbook.md"
    far.write_text("# Rocket handbook\n\nThe handbook says: launch windows open at dawn.\n")
    (menu / "Rocket Handbook.lnk").write_bytes(_lnk_to(str(far)))
    monkeypatch.setenv("ProgramData", str(pdata))
    monkeypatch.setenv("APPDATA", str(roaming))
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    return target


def test_the_install_folder_is_above_bin_but_never_a_general_folder(tmp_path):
    from gdg.related import install_root
    assert install_root(tmp_path / "Acme" / "bin" / "x.exe") == tmp_path / "Acme"
    assert install_root(tmp_path / "Acme" / "app-1.2.3" / "x.exe") == tmp_path / "Acme"
    assert install_root(tmp_path / "Acme" / "x.exe") == tmp_path / "Acme"
    home = Path.home()
    assert install_root(home / "bin" / "x.exe") == home / "bin"          # never the user's home


def test_a_programs_documentation_is_found_and_read(installed):
    from gdg.related import find_related, learn_related
    rel = find_related(installed, {"ProductName": "Rocket"})
    found = {f.path.name for f in rel.docs}
    assert {"commands.html", "README.rtf", "Rocket User Guide.pdf", "release notes.docx", "rocket.1", "rocket.txt",
            "Getting Started.txt", "rocket handbook.md"} <= found
    assert "sprites.txt" not in found and "data.bin" not in found and "settings.ini" not in found
    assert ("Rocket website", "https://example.com/rocket") in rel.links
    assert any(p.name == "settings.ini" for _w, p in rel.settings)
    notes, summary = learn_related(installed, {"ProductName": "Rocket"})
    text = "\n".join(notes.values())
    for want in ("--launch to start the countdown", "40 litres", "Café mode €", "press F5 to refuel",
                 "night launches", "## OPTIONS", "launch windows open at dawn", "hold Shift to skip the intro",
                 "open a launch pad first"):
        assert want in text, want
    assert "SCRIPT_TEXT" not in text and "color:red" not in text
    assert "hunter2" not in text                                          # settings are named, never read
    related = notes["@program/related.md"]
    assert "settings.ini" in related and "https://example.com/rocket" in related and "did not open" in related
    assert summary["docs"] >= 8 and all(k.startswith(("@docs/", "@program/")) for k in notes)


def test_learning_a_program_includes_its_documentation(installed):
    from gdg.guide import GuideTools
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("program", str(installed)))
    assert p.summary["docs"] >= 8
    ix = open_index(p)
    known = set(ix.known_files())
    assert "rocket.txt" in known                                          # next to the .exe: a file of the project
    assert not any(k.startswith("@docs/") and k.endswith("rocket.txt.md") for k in known)    # not copied twice
    assert any(k.startswith("@docs/") and "commands.html" in k for k in known)
    hits = ix.search("refuel F5", 5)
    assert any(h.path.startswith("@docs/") and "Guide.pdf" in h.path for h in hits)
    assert "@docs/" in GuideTools(ix).t_overview()


def test_text_formats_are_read_well():
    from gdg.related import html_text, man_text, rtf_text
    assert html_text("<h2>Usage</h2><p>a &amp; b</p><li>one</li>") == "## Usage\n\na & b\n\n- one"
    assert rtf_text(r"{\rtf1{\*\generator Word;}Hello\par World}") == "Hello\nWorld"
    assert "## SYNOPSIS" in man_text(".SH SYNOPSIS\n.B tool\n")


# ---------------------------------------------------------------------------------------------------- packaging
ROOT = Path(__file__).resolve().parents[1]


def test_devguide_has_its_own_installer_without_a_licence():
    iss = (ROOT / "packaging" / "gdg.iss").read_text(encoding="utf-8")
    assert "LicenseFile" not in iss
    guid = re.search(r'#define AppGuid "([0-9A-F-]{36})"', iss).group(1)
    gaday_iss = ROOT / "packaging" / "gaday.iss"                       # in Gaday AI's tree (not in DevGuide's own repo)
    if gaday_iss.is_file():
        gaday = gaday_iss.read_text(encoding="utf-8")
        assert "LicenseFile" in gaday and guid not in gaday            # never upgrades or removes Gaday AI
    assert "gdg.ico" in iss and "Gaday DevGuide.exe" in iss and (ROOT / "packaging" / "gdg_after_install.txt").is_file()
    assert "{localappdata}\\{#DataDirName}" in iss                    # what it learnt is kept unless the user says so
    from gdg.main import APP_MODEL_ID
    assert APP_MODEL_ID in iss


def test_the_spec_bundles_what_devguide_reads():
    spec = (ROOT / "packaging" / "gdg.spec").read_text(encoding="utf-8")
    for name in re.findall(r'"([\w.]+\.(?:png|ico|json|qm|md))"', spec):
        folder = "app/i18n" if name.endswith((".json", ".qm")) else ("assets" if name.endswith((".png", ".ico")) else ".")
        assert (ROOT / folder / name).is_file(), name
    assert '"app.licensing"' in spec and '"app.ui.controller"' in spec      # left out of DevGuide
    assert (ROOT / "packaging" / "gdg_launcher.py").read_text().count("gdg.main") == 1


def test_the_build_names_devguides_own_exe():
    import sys
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import build_gdg as G
    finally:
        sys.path.pop(0)
    assert G.read_version() == __import__("gdg").__version__
    defines = G.inno_defines("1.0.0", Path("a"), Path("b"))
    assert "/DAppVersion=1.0.0" in defines and not any("AppGuid" in d for d in defines)
    tmp = ROOT / "build" / "_gdg_test_dist"
    shutil.rmtree(tmp, ignore_errors=True)
    (tmp / "_internal" / "assets").mkdir(parents=True)
    try:
        assert any("missing" in p for p in G.check_dist(tmp))
        (tmp / "_internal" / "vendor").mkdir()
        assert any("vendor" in p for p in G.check_dist(tmp))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_an_answer_may_name_a_document_found_outside_the_programs_folder(installed):
    from gdg.guide import Guide
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("program", str(installed)))
    client = FakeOllama([[Chunk("Use --launch (see docs/commands.html); made-up: docs/nothing.html.")]])
    done = list(Guide(client, open_index(p), "gemma4:26b", project=p).ask("How do I launch?"))[-1]
    assert "docs/nothing.html" in done.text.split("Check:")[1] and "commands.html" not in done.text.split("Check:")[1]
