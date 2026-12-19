"""Gaday DevGuide's code ranking (gdg/rank.py, the idea of Aider's repo map): PageRank over the definitions and the
calls between them, globally for the project map and started from the question for each answer."""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

import pytest

pytest.importorskip("tree_sitter")
pytest.importorskip("numpy")


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    (root / "shop").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "shop" / "money.py").write_text(
        "def round_cents(x):\n    return round(x, 2)\n\n\ndef add_tax(x):\n    return round_cents(x * 1.2)\n", encoding="utf-8")
    (root / "shop" / "cart.py").write_text(
        "from shop.money import add_tax, round_cents\n\n\nclass Cart:\n    def __init__(self):\n        self.items = []\n\n"
        "    def subtotal(self):\n        return round_cents(sum(self.items))\n\n"
        "    def total(self):\n        return add_tax(self.subtotal())\n", encoding="utf-8")
    (root / "shop" / "checkout.py").write_text(
        "from shop.cart import Cart\nfrom shop.money import round_cents\n\n\ndef checkout(cart):\n"
        "    t = cart.total()\n    return round_cents(t)\n\n\ndef refund(order):\n    return round_cents(-order.paid)\n",
        encoding="utf-8")
    (root / "shop" / "shapes.py").write_text(
        "class Rect:\n    def width(self):\n        return 1\n", encoding="utf-8")
    (root / "shop" / "ui.py").write_text(
        "def draw(widget, screen):\n    widget.width()\n    screen.width()\n    widget.width()\n", encoding="utf-8")
    (root / "tests" / "test_cart.py").write_text(
        "from shop.cart import Cart\n\n\ndef test_a():\n    Cart().total()\n\n\ndef test_b():\n    Cart().subtotal()\n"
        "\n\ndef test_c():\n    Cart().total()\n", encoding="utf-8")
    (root / "app.kt").write_text("fun round_cents(x: Double) = x\nfun main() { round_cents(1.0) }\n", encoding="utf-8")
    return root


def _ix(tmp_path):
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    p = learn(ProjectStore().add("folder", str(_project(tmp_path))))
    return p, open_index(p)


def _node(g, qual):
    return next(i for i, n in enumerate(g.nodes) if n.qual == qual and n.path.endswith(".py"))


def test_the_helper_everything_leans_on_ranks_first(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    top = [n.qual for n in rank.central_code(ix, 5)]
    assert top[0] == "round_cents"
    assert "test_a" not in top                                        # tests are never listed
    ix.close()


def test_library_calls_that_share_a_name_add_nothing(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    g = rank.graph_for(ix)
    width = _node(g, "Rect.width")
    ui = {i for i, n in enumerate(g.nodes) if n.path == "shop/ui.py"}
    assert not any(s in ui and d == width for s, d in zip(g.src.tolist(), g.dst.tolist()))   # widget.width() is not it
    ix.close()


def test_calls_stay_within_one_language(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    g = rank.graph_for(ix)
    kt = next(i for i, n in enumerate(g.nodes) if n.qual == "round_cents" and n.path.endswith(".kt"))
    py_main = [i for i, n in enumerate(g.nodes) if n.path.endswith(".py")]
    edges = list(zip(g.src.tolist(), g.dst.tolist()))
    assert not any(s in py_main for s, d in edges if d == kt)         # Python never calls the Kotlin function
    assert any(d == kt for s, d in edges)                             # Kotlin's own main does
    ix.close()


def test_calls_from_tests_weigh_less(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    g = rank.graph_for(ix)
    total = _node(g, "Cart.total")
    ws = {g.nodes[s].path: w for s, d, w in zip(g.src.tolist(), g.dst.tolist(), g.w.tolist()) if d == total}
    assert ws["shop/checkout.py"] > ws["tests/test_cart.py"]
    ix.close()


def test_the_innermost_definition_holds_a_line(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    g = rank.graph_for(ix)
    assert g.nodes[g.node_at("shop/cart.py", 12)].qual == "Cart.total"
    assert g.nodes[g.node_at("shop/cart.py", 4)].qual == "Cart"
    assert g.nodes[g.node_at("shop/cart.py", 1)].kind == "file"
    assert g.node_at("README.md", 1) == -1
    ix.close()


def test_names_in_a_question():
    from gdg.rank import names_in
    code, plain = names_in("Who calls `checkout` and Cart.total? How does add_tax use roundCents in the shop?")
    assert {"checkout", "Cart.total", "total", "add_tax", "roundCents"} <= code
    assert "shop" not in code and "calls" not in code and "calls" in plain   # ordinary words are not code names
    assert "shop" not in plain                                        # fewer than 5 letters
    assert names_in("What does Shop::Cart::Total do?")[0] >= {"Shop.Cart.Total", "Total"}


def test_the_code_connected_to_a_question(tmp_path):
    from gdg import rank
    _p, ix = _ix(tmp_path)
    text = rank.relevant_code(ix, "How is the total with tax computed in Cart.total?", ix.search("total tax", 4))
    first_file = text.split("\n")[0]
    assert first_file in ("shop/cart.py:", "shop/money.py:")
    assert "Cart.total" in text and "add_tax" in text and "round_cents" in text
    assert "Rect.width" not in text
    assert rank.relevant_code(ix, "hello", ()) == ""                  # nothing to start from: nothing added
    ix.close()


def test_the_graph_is_built_once_per_state_of_the_index(tmp_path):
    from gdg import rank
    from gdg.learn import learn, open_index
    p, ix = _ix(tmp_path)
    g1 = rank.graph_for(ix)
    assert rank.graph_for(ix) is g1
    ix.close()
    (Path(p.path) / "shop" / "more.py").write_text("from shop.money import round_cents\n\ndef more():\n"
                                                   "    return round_cents(1)\n", encoding="utf-8")
    p = learn(p)
    ix = open_index(p)
    ix._code_graph = (None, g1)                                       # a stale graph on the object
    assert rank.graph_for(ix) is not g1
    ix.close()


def test_the_map_lists_the_code_the_project_relies_on(tmp_path):
    _p, ix = _ix(tmp_path)
    m = ix.read_text("@map/project-map.md")
    assert "## The code the rest of the project relies on most" in m
    assert "- shop/money.py: round_cents (function, line 1)" in m
    ix.close()


def test_a_project_without_parsed_code_has_no_ranking(tmp_path):
    from gdg import rank
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    d = tmp_path / "notes"
    d.mkdir()
    (d / "README.md").write_text("# Notes\n")
    p = learn(ProjectStore().add("folder", str(d)))
    ix = open_index(p)
    assert rank.graph_for(ix) is None and rank.central_code(ix) == [] and rank.relevant_code(ix, "x_y", ()) == ""
    ix.close()


def test_ranking_a_big_project_is_quick(tmp_path):
    from gdg import rank
    from gdg.index import ProjectIndex
    root = tmp_path / "big"
    root.mkdir()
    for f in range(200):
        body = "".join(f"def f{f}_{i}():\n    helper_{i % 50}()\n    f{(f + 1) % 200}_{i}()\n\n" for i in range(40))
        (root / f"m{f}.py").write_text(body, encoding="utf-8")
    (root / "helpers.py").write_text("".join(f"def helper_{i}():\n    return {i}\n\n" for i in range(50)), encoding="utf-8")
    ix = ProjectIndex(root, tmp_path / "i.db")
    ix.refresh()
    t = time.perf_counter()
    g = rank.graph_for(ix)
    scores = g.rank()
    assert time.perf_counter() - t < 10.0 and len(g.nodes) > 8000
    assert g.nodes[g.top(scores, 1)[0]].path == "helpers.py"
    t = time.perf_counter()
    rank.relevant_code(ix, "what does helper_7 do?", ())
    assert time.perf_counter() - t < 2.0                              # per question, with the graph built
    ix.close()


@dataclass
class Chunk:
    content: str = ""
    tool_calls: list = field(default_factory=list)


class FakeOllama:
    def __init__(self, turns):
        self.turns, self.seen = list(turns), []

    def chat_stream(self, model, messages, options=None, keep_alive=None, tools=None, cancel=None, think=None):
        self.seen.append(messages)
        yield from self.turns.pop(0)


def test_the_guide_reads_the_connected_code_first(tmp_path):
    from gdg.guide import Guide
    p, ix = _ix(tmp_path)
    client = FakeOllama([[Chunk("Cart.total in `shop/cart.py` calls add_tax.")]])
    list(Guide(client, ix, "gemma4:26b", project=p).ask("How does Cart.total add tax?"))
    first = client.seen[0][-1]["content"]
    assert "The code most connected to this question" in first
    assert "shop/money.py:" in first and "def add_tax(x):" in first
    ix.close()


def test_the_guide_still_answers_if_ranking_fails(tmp_path, monkeypatch):
    from gdg import rank
    from gdg.guide import Guide
    p, ix = _ix(tmp_path)

    def broken(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(rank, "relevant_code", broken)
    client = FakeOllama([[Chunk("Answer about `shop/cart.py`.")]])
    events = list(Guide(client, ix, "gemma4:26b", project=p).ask("How does Cart.total work?"))
    assert events[-1].kind == "done" and "connected to this question" not in client.seen[0][-1]["content"]
    ix.close()
