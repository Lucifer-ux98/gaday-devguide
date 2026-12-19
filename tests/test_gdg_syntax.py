"""Gaday DevGuide's code structure with tree-sitter (gdg/syntax.py): definitions and calls in every bundled language,
passages cut along definitions, the index's definitions/calls tables, find_symbol and the guide's find_uses tool,
the project map, falling back to patterns when a grammar is missing, and that nothing is downloaded."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter")


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))


# ---------------------------------------------------------------------------------------------------- every language
SAMPLES = {
    # extension: (source, definitions expected (qualified), calls expected as "name<caller")
    ".py": ("import os\n\n@cached\nclass Cart:\n    def total(self):\n        return helper(self.items)\n\n"
            "def main():\n    Cart().total()\n",
            ["Cart", "Cart.total", "main"], ["helper<Cart.total", "total<main", "Cart<main"]),
    ".js": ("class A { m(x) { return g(x); } }\nfunction f() { new B(); a.b.c(1); }\nconst h = async (y) => k(y);\n",
            ["A", "A.m", "f", "h"], ["g<A.m", "B<f", "c<f", "k<h"]),
    ".ts": ("interface I { x: number }\ntype T = string;\nenum E { A }\nexport class C { m(): void { this.n(); } }\n",
            ["I", "T", "E", "C", "C.m"], ["n<C.m"]),
    ".tsx": ("export function App() { return useThing(); }\n", ["App"], ["useThing<App"]),
    ".c": ("struct S { int a; };\nstatic int *add(int a) { return mul(a, 2); }\n", ["S", "add"], ["mul<add"]),
    ".cpp": ("namespace N { class K { public: void run(); }; }\nvoid N::K::run() { go(); obj.call(); }\n",
             ["N", "N.K", "N.K.run"], ["go<N.K.run", "call<N.K.run"]),
    ".cs": ("namespace Shop { class Cart { public decimal Total() { return Tax(1) + new Rate().Get(); } } }\n",
            ["Shop", "Shop.Cart", "Shop.Cart.Total"], ["Tax<Cart.Total", "Get<Cart.Total", "Rate<Cart.Total"]),
    ".java": ("class C { C() {} int m() { return foo(1) + new D().bar(); } }\n", ["C", "C.C", "C.m"],
              ["foo<C.m", "bar<C.m", "D<C.m"]),
    ".go": ("package p\ntype T struct{}\nfunc (t *T) M() { fmt.Println(1); g() }\nfunc F() {}\n",
            ["T", "T.M", "F"], ["Println<T.M", "g<T.M"]),
    ".rs": ("struct S;\nimpl S { fn m(&self) { helper(); self.x(); } }\nfn f() {}\n", ["S", "S", "S.m", "f"],
            ["helper<S.m", "x<S.m"]),
    ".kt": ("class A { fun m() { b(); c.d() } }\nfun top() {}\n", ["A", "A.m", "top"], ["b<A.m", "d<A.m"]),
    ".php": ("<?php\nclass A { function m() { f(); $this->g(); A::h(); new B(); } }\nfunction t() {}\n",
             ["A", "A.m", "t"], ["f<A.m", "g<A.m", "h<A.m", "B<A.m"]),
    ".rb": ("module M\n  class A\n    def m\n      foo(1)\n      bar.baz\n    end\n  end\nend\n",
            ["M", "M.A", "M.A.m"], ["foo<A.m", "baz<A.m"]),
    ".swift": ("class A { func m() { f(); x.g() } }\nprotocol P {}\nfunc top() {}\n", ["A", "A.m", "P", "top"],
               ["f<A.m", "g<A.m"]),
    ".lua": ("function M.f(a) g(a) end\nlocal function h() end\n", ["f", "h"], ["g<f"]),
    ".sh": ("deploy() { build_all; upload 1; }\n", ["deploy"], ["build_all<deploy", "upload<deploy"]),
    ".scala": ("object O { def m(x: Int) = f(x) }\nclass C\ntrait T\n", ["O", "O.m", "C", "T"], ["f<O.m"]),
    ".dart": ("class A { void m() { f(); } }\nvoid top() {}\n", ["A", "A.m", "top"], []),
}


@pytest.mark.parametrize("ext", sorted(SAMPLES))
def test_definitions_and_calls_in_every_language(ext):
    from gdg import syntax
    src, defs_want, calls_want = SAMPLES[ext]
    got = syntax.analyse("sample" + ext, src)
    assert got is not None, f"no grammar for {ext}"
    defs, calls = got
    assert [d.qual for d in defs] == defs_want
    have = [f"{c.name}<{c.caller}" for c in calls]
    for c in calls_want:
        assert c in have, (c, have)


def test_every_bundled_language_is_available():
    from gdg import syntax
    want = {lang for _m, _a, lang in syntax.GRAMMARS.values()}
    assert set(syntax.available()) == want and len(want) == 17


def test_methods_lines_and_kinds():
    from gdg import syntax
    defs, _ = syntax.analyse("a.py", "@dec\nclass Cart:\n    def total(self):\n        return 1\n")
    cart, total = defs
    assert (cart.kind, cart.start, cart.end, cart.depth) == ("class", 1, 4, 0)      # the decorator belongs to it
    assert (total.kind, total.start, total.end, total.depth) == ("method", 3, 4, 1)
    defs, _ = syntax.analyse("a.c", "struct S x;\nstruct T { int a; };\n")
    assert [d.qual for d in defs] == ["T"]                                         # using S defines nothing


def test_chained_and_indexed_calls_name_the_last_call():
    from gdg import syntax
    _, calls = syntax.analyse("a.py", "def f():\n    Cart().total()\n    items[0].save(x)\n    a(b(c()))\n")
    names = [c.name for c in calls]
    assert names.count("total") == 1 and "save" in names and {"a", "b", "c"} <= set(names)
    assert "items" not in names


def test_outline_for_the_map():
    from gdg import syntax
    names = syntax.outline("a.cs", "namespace Shop { class Cart { void Total() {} } }\npublic static class Util {}\n")
    assert "namespace Shop" in names and "class Shop.Cart" in names and "class Util" in names


def test_a_file_that_is_too_big_or_unknown_is_left_to_patterns():
    from gdg import syntax
    assert syntax.analyse("notes.txt", "def f(): pass") is None
    assert syntax.analyse("big.js", "x();\n" * (syntax.MAX_PARSE_BYTES // 4 + 10)) is None


def test_a_missing_grammar_falls_back_to_patterns(monkeypatch):
    from gdg import index, syntax
    monkeypatch.setattr(syntax, "_parsers", {})
    monkeypatch.setattr(syntax, "_missing", {"tree_sitter_go"})
    assert syntax.analyse("a.go", "package p\nfunc F() {}\n") is None
    ps = index.cut_file("a.go", "package p\n\nfunc F() {\n}\n", None)
    assert any(p.symbol == "F" for p in ps)                         # the old line patterns still cut it


def test_broken_code_still_gives_what_parses():
    from gdg import syntax
    defs, _ = syntax.analyse("a.js", "function ok() { return 1; }\nfunction broken( {\n")
    assert "ok" in [d.qual for d in defs]


def test_parsing_is_fast():
    from gdg import syntax
    src = "".join(f"public class C{i} {{ public int M{i}(int x) {{ return Helper{i}(x) + Other(x); }} }}\n"
                  for i in range(3000))
    t = time.perf_counter()
    defs, calls = syntax.analyse("big.cs", src)
    assert len(defs) == 6000 and len(calls) == 6000
    assert time.perf_counter() - t < 3.0


def test_grammars_are_never_downloaded(monkeypatch):
    import socket
    from gdg import syntax

    def no_network(*a, **k):
        raise AssertionError("DevGuide must not go online to read code")
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(syntax, "_parsers", {})
    monkeypatch.setattr(syntax, "_missing", set())
    assert len(syntax.available()) == 17


# ---------------------------------------------------------------------------------------------------- passages
def test_a_long_class_is_cut_into_its_methods_and_a_namespace_is_see_through():
    from gdg.index import MAX_CHUNK_LINES, cut_file
    from gdg.syntax import analyse
    body = "".join(f"    public int M{i}() {{\n" + "        x++;\n" * 20 + "        return 1;\n    }\n" for i in range(12))
    src = "using System;\nnamespace Shop {\npublic class Big {\n" + body + "}\nclass Small { void S() {} }\n}\n"
    ps = cut_file("Big.cs", src, analyse("Big.cs", src))
    syms = [p.symbol for p in ps]
    assert "class Shop.Big" in syms and "Shop.Big.M0" in syms and "Shop.Big.M11" in syms
    assert "class Shop.Small" in syms and "namespace Shop" not in syms
    assert "file top" in syms                                           # using System;
    assert all(p.end - p.start + 1 <= MAX_CHUNK_LINES for p in ps)
    assert not any(p.text.strip() in ("}", "") for p in ps)            # no passages of closing brackets


def test_python_keeps_its_own_exact_cutting():
    from gdg.index import cut_file
    from gdg.syntax import analyse
    src = "def f():\n    return 1\n"
    assert [p.symbol for p in cut_file("a.py", src, analyse("a.py", src))] == ["def f"]


# ---------------------------------------------------------------------------------------------------- the index
def _shop(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "Cart.cs").write_text(
        "namespace Shop {\n  public class Cart {\n    public decimal Total() { return Tax(Subtotal()); }\n"
        "    decimal Tax(decimal x) { return x * 1.2m; }\n    decimal Subtotal() { return 0; }\n  }\n}\n", encoding="utf-8")
    (root / "src" / "App.cs").write_text(
        "using Shop;\nclass App {\n  static void Main() {\n    var c = new Cart();\n    Print(c.Total());\n  }\n"
        "  static void Print(object o) {}\n}\n", encoding="utf-8")
    (root / "src" / "server.go").write_text("package main\n\ntype Server struct{}\n\nfunc (s *Server) Start() {\n"
                                            "\tlisten()\n}\n\nfunc listen() {}\n", encoding="utf-8")
    (root / "tests" / "CartTest.cs").write_text("class CartTest { void T() { new Shop.Cart().Total(); } }\n",
                                                encoding="utf-8")
    return root


def _learnt(tmp_path):
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("folder", str(_shop(tmp_path))))
    return p, open_index(p)


def test_learning_fills_definitions_and_calls(tmp_path):
    _p, ix = _learnt(tmp_path)
    assert ix.has_structure()
    d = ix.definitions("Cart.Total")
    assert d and d[0]["path"] == "src/Cart.cs" and d[0]["qual"] == "Shop.Cart.Total" and d[0]["start"] == 3
    assert ix.definitions("Server.Start")[0]["path"] == "src/server.go"
    rows, total = ix.uses("Total")
    assert total == 2 and rows[0][0] == "src/App.cs" and rows[-1][0] == "tests/CartTest.cs"   # code before tests
    assert ("src/App.cs", 5, "App.Main") in rows
    called = {n: (c, f) for n, c, f in ix.most_called()}
    assert called["Tax"] == (1, 1) and called["Subtotal"] == (1, 1)          # bare calls inside the class (C#)
    assert called["Total"] == (1, 1)                                    # new Shop.Cart().Total(); not c.Total()
    assert called["listen"] == (1, 1)
    ix.close()


def test_find_symbol_uses_the_definitions(tmp_path):
    _p, ix = _learnt(tmp_path)
    for name, path in (("Cart.Total", "src/Cart.cs"), ("Shop.Cart.Tax", "src/Cart.cs"), ("Server.Start", "src/server.go"),
                       ("Server::Start", "src/server.go"), ("listen()", "src/server.go")):
        hits = ix.find_symbol(name)
        assert hits and hits[0].path == path, name
    ix.close()


def test_learning_again_updates_the_calls(tmp_path):
    from gdg.learn import learn, open_index
    p, ix = _learnt(tmp_path)
    ix.close()
    app = Path(p.path) / "src" / "App.cs"
    app.write_text("class App { static void Main() { } }\n", encoding="utf-8")
    (Path(p.path) / "tests" / "CartTest.cs").unlink()
    p = learn(p)
    ix = open_index(p)
    assert ix.uses("Total") == ([], 0)
    assert not ix.definitions("CartTest")
    ix.close()


def test_an_old_index_is_rebuilt_with_the_structure(tmp_path):
    import sqlite3
    from gdg.index import ProjectIndex
    root = _shop(tmp_path)
    db = tmp_path / "old.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE files (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, sha TEXT, lines INTEGER)")
    con.execute("INSERT INTO files VALUES ('src/Cart.cs', 1, 1.0, 'x', 1)")
    con.execute("PRAGMA user_version=1")
    con.commit()
    con.close()
    ix = ProjectIndex(root, db)
    assert ix.file_count() == 0                                        # the old tables were dropped: learnt again
    ix.refresh()
    assert ix.has_structure() and ix.definitions("Cart")
    ix.close()


def test_the_project_map_lists_definitions_and_the_most_called(tmp_path):
    _p, ix = _learnt(tmp_path)
    m = ix.read_text("@map/project-map.md")
    assert "class Shop.Cart" in m
    assert "called from the most places" in m and "listen (1 call in 1 file)" in m
    ix.close()


# ---------------------------------------------------------------------------------------------------- the guide's tool
def test_find_uses_names_every_caller_with_its_line(tmp_path):
    from gdg.guide import GuideTools
    _p, ix = _learnt(tmp_path)
    t = GuideTools(ix)
    out = t.run("find_uses", {"name": "Cart.Total"})
    assert "Defined in: src/Cart.cs lines 3-3 (method Shop.Cart.Total)" in out
    assert "Called from 2 places" in out
    assert "- src/App.cs:5 in App.Main: Print(c.Total());" in out
    assert any(s.path == "src/App.cs" and s.start == 5 for s in t.sources)
    none = t.run("find_uses", {"name": "Nobody"})
    assert "No calls to Nobody" in none
    ix.close()


def test_find_uses_without_code_says_to_grep(tmp_path):
    from gdg.guide import GuideTools
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    docs = tmp_path / "docs_only"
    docs.mkdir()
    (docs / "README.md").write_text("# Notes\n")
    p = learn(ProjectStore().add("folder", str(docs)))
    ix = open_index(p)
    assert "use grep" in GuideTools(ix).run("find_uses", {"name": "x"})
    ix.close()


@dataclass
class Chunk:
    content: str = ""
    tool_calls: list = field(default_factory=list)


class FakeOllama:
    def __init__(self, turns):
        self.turns, self.seen = list(turns), []

    def chat_stream(self, model, messages, options=None, keep_alive=None, tools=None, cancel=None, think=None):
        self.seen.append({"messages": messages, "tools": tools})
        yield from self.turns.pop(0)


def test_the_model_can_ask_who_calls_something(tmp_path):
    from gdg.guide import TOOL_DEFS, Guide
    p, ix = _learnt(tmp_path)
    assert "find_uses" in {t["function"]["name"] for t in TOOL_DEFS}
    client = FakeOllama([
        [Chunk(tool_calls=[{"function": {"name": "find_uses", "arguments": {"name": "Total"}}}])],
        [Chunk("Cart.Total is called from `src/App.cs` line 5 (App.Main) and from the test.")],
    ])
    events = list(Guide(client, ix, "gemma4:26b", project=p).ask("Who calls Total?"))
    assert any(e.kind == "tool" and "Finding who calls Total" in e.text for e in events)
    tool_msg = [m for m in client.seen[1]["messages"] if m.get("role") == "tool"][0]["content"]
    assert "src/App.cs:5 in App.Main" in tool_msg
    assert "find_uses" in client.seen[0]["messages"][0]["content"]           # the system prompt names the tool
    ix.close()


# ---------------------------------------------------------------------------------------------------- packaging
ROOT = Path(__file__).resolve().parents[1]


def test_the_grammars_are_bundled_and_listed():
    from gdg import syntax
    spec = (ROOT / "packaging" / "gdg.spec").read_text(encoding="utf-8")
    assert '"tree_sitter"' in spec and "GRAMMARS" in spec               # every grammar module, loaded by name
    req = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    for mod in {m for m, _a, _l in syntax.GRAMMARS.values()}:
        dist = mod.replace("_", "-")
        assert dist in req, dist
        assert dist.replace("tree-sitter-", "-") in notices or dist in notices, dist


def test_the_self_check_covers_the_grammars(tmp_path):
    import os
    import subprocess
    import sys
    report = tmp_path / "check.txt"                                     # a fresh process, as the packaged program
    r = subprocess.run([sys.executable, "-m", "gdg", "--check", str(report)], cwd=str(ROOT), timeout=300,
                       env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "GDG_DATA_DIR": str(tmp_path / "d")},
                       capture_output=True, text=True)
    assert r.returncode == 0, report.read_text(encoding="utf-8") if report.exists() else r.stderr
    assert "OK    code structure (tree-sitter): 17 languages" in report.read_text(encoding="utf-8")


def test_what_a_call_is_made_on_is_kept():
    from gdg import syntax
    _, calls = syntax.analyse("a.py", "def f():\n    (ROOT / 'x').read_text()\n    helper()\n    self.go()\n"
                                      "    os.path.join(a)\n")
    assert [(c.name, c.recv) for c in calls] == [("read_text", "?"), ("helper", ""), ("go", "self"), ("join", "path")]
    _, calls = syntax.analyse("A.java", "class A { void m() { this.n(); list.add(1); } }")
    assert [(c.name, c.recv) for c in calls] == [("n", "this"), ("add", "list")]


def test_most_called_counts_only_calls_that_surely_mean_the_projects_function(tmp_path):
    from gdg.index import ProjectIndex
    root = tmp_path / "p"
    root.mkdir()
    (root / "util.py").write_text("def time():\n    return 1\n\ndef wait_until(x):\n    return x\n", encoding="utf-8")
    (root / "a.py").write_text("import time as t, util\n\nclass Shop:\n    def total(self):\n        return 1\n\n"
                               "    def pay(self):\n        self.total()\n        wait_until(1)\n        util.wait_until(2)\n"
                               "        t.time()\n        time.time()\n        other.total()\n        super().__init__()\n",
                               encoding="utf-8")
    (root / "b.py").write_text("def g():\n    wait_until(3)\n", encoding="utf-8")
    ix = ProjectIndex(root, tmp_path / "i.db")
    ix.refresh()
    got = {n: (c, f) for n, c, f in ix.most_called()}
    assert got["wait_until"] == (3, 2)                     # plain calls and util.wait_until
    assert got["total"] == (1, 1)                          # self.total() only, not other.total()
    assert "time" not in got and "__init__" not in got     # time.time() is the library's; super() is the parent's
    rows, total = ix.uses("total")
    assert total == 2                                      # find_uses still shows every call named total
    ix.close()
