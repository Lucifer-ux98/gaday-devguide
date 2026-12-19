"""Which code matters, ranked over the project's call graph (the idea of Aider's "repo map": PageRank over
definitions and the calls between them; written here over DevGuide's own tables, no extra package).

Nodes are the definitions tree-sitter found (functions, methods, classes …) and one node per file for its top-level
code; an edge goes from the calling definition to each definition the call can mean. A call that surely means a
definition (a plain call to a top-level function, ``module.function``, ``Class.method``, ``self``/``this`` or a bare
call inside the same class) weighs fully; a call that only shares the name is weak, and everyday names (get,
connect …) only count when sure. Calls from tests weigh less.

- ``graph_for(ix).rank()``: the code the rest of the project leans on most (the project map shows it).
- ``relevant_code(ix, question, hits)``: personalized PageRank started from what the first search found and the names
  in the question: the code most connected to the question, as short "file: line: signature" lines the guide reads
  first.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass
from pathlib import Path

from .index import COMMON_CALLS, kind_of
from .syntax import language_of

_FAMILY = {"c": "c", "cpp": "c", "javascript": "js", "typescript": "js", "kotlin": "jvm", "java": "jvm", "scala": "jvm"}


def family(path: str) -> str:
    lang = language_of(path)
    return _FAMILY.get(lang, lang)

DAMPING = 0.85
ITERATIONS = 40
SURE, NAME_ONLY, FROM_TESTS = 1.0, 0.25, 0.3
MAX_CANDIDATES = 8                 # a name defined in more places than this only counts when the call is sure
_SKIP_KINDS = {"namespace", "module"}
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


@dataclass
class Node:
    path: str
    qual: str          # "" for a file's own top-level code
    kind: str
    start: int
    end: int


class CodeGraph:
    def __init__(self, ix):
        import numpy as np
        self.np = np
        self.ix = ix
        self.nodes: list[Node] = []
        by_path: dict[str, list[tuple[int, int, int, int]]] = {}       # path -> [(start, end, depth, node)]
        names: dict[str, list[int]] = {}
        for path, name, qual, kind, start, end, depth in ix.db.execute(
                'SELECT path, name, qual, kind, start, "end", depth FROM defs ORDER BY path, start'):
            if kind in _SKIP_KINDS:
                continue
            i = len(self.nodes)
            self.nodes.append(Node(path, qual, kind, start, end))
            by_path.setdefault(path, []).append((start, end, depth, i))
            names.setdefault(name, []).append(i)
        self.file_node: dict[str, int] = {}
        for path in sorted({r[0] for r in ix.db.execute("SELECT DISTINCT path FROM calls")} | set(by_path)):
            self.file_node[path] = len(self.nodes)
            self.nodes.append(Node(path, "", "file", 1, 1))
        self.by_path = by_path
        self._starts = {p: [s for s, _e, _d, _i in v] for p, v in by_path.items()}
        owner = {i: (n.qual.rsplit(".", 1)[0].split(".")[-1] if "." in n.qual else "") for i, n in enumerate(self.nodes)}
        top = {i for i, n in enumerate(self.nodes) if n.kind == "function" and "." not in n.qual}
        src, dst, w = [], [], []
        fam = {i: family(n.path) for i, n in enumerate(self.nodes)}
        for path, line, name, caller, recv in ix.db.execute("SELECT path, line, name, caller, recv FROM calls"):
            cands = names.get(name)
            if not cands:
                continue
            here = family(path)
            cands = [c for c in cands if fam[c] == here]           # Python cannot call a Kotlin function
            if not cands:
                continue
            frm = self.node_at(path, line)
            caller_class = caller.split(".")[-2] if caller.count(".") >= 1 else ""
            sure = []
            for c in cands:
                n = self.nodes[c]
                if c in top and (not recv or recv.lower() == Path(n.path).stem.lower()):
                    sure.append(c)
                elif owner[c] and (recv == owner[c] or (recv in ("self", "this", "cls", "Self", "") and
                                                        caller_class == owner[c])):
                    sure.append(c)
            if not sure and recv and recv != "?":
                # cart.total(), my_cart.total(), shoppingCart.total(): a variable named after the class
                r = recv.lower().replace("_", "")
                sure = [c for c in cands if owner[c] and len(owner[c]) >= 3 and r.endswith(owner[c].lower())]
            base = FROM_TESTS if kind_of(path) == "test" else 1.0
            if sure:
                for c in sure:
                    if c != frm:
                        src.append(frm), dst.append(c), w.append(base * SURE / len(sure))
            elif not recv and len(cands) <= 3 and name.lower() not in COMMON_CALLS:
                # a plain call the rules above could not place (imported under another name, a class created): weak,
                # and only to top-level definitions (a nested helper is not reachable from elsewhere)
                cands = [c for c in cands if "." not in self.nodes[c].qual]
                for c in cands:
                    if c != frm:
                        src.append(frm), dst.append(c), w.append(base * NAME_ONLY / len(cands))
        # a method belongs to its class: some of a class's weight flows to its methods and back
        for path, items in by_path.items():
            stack: list[tuple[int, int, int]] = []
            for start, end, depth, i in items:
                while stack and stack[-1][1] < start:
                    stack.pop()
                if stack:
                    parent = stack[-1][2]
                    src += [i, parent]
                    dst += [parent, i]
                    w += [0.2, 0.1]
                stack.append((start, end, i))
        self.src = np.asarray(src, dtype=np.int64)
        self.dst = np.asarray(dst, dtype=np.int64)
        self.w = np.asarray(w, dtype=np.float64)

    def node_at(self, path: str, line: int) -> int:
        """The innermost definition holding this line, else the file's own node, else -1 (a file without code)."""
        items = self.by_path.get(path)
        if items:
            k = bisect_right(self._starts[path], line) - 1
            while k >= 0:                       # definitions nest: the latest start that still holds the line
                s, e, _d, i = items[k]
                if e >= line:
                    return i
                k -= 1
        return self.file_node.get(path, -1)

    def rank(self, personal: dict[int, float] | None = None):
        np = self.np
        n = len(self.nodes)
        if n == 0:
            return np.zeros(0)
        out = np.zeros(n)
        np.add.at(out, self.src, self.w)
        p = np.full(n, 1.0 / n)
        if personal:
            p = np.zeros(n)
            for i, v in personal.items():
                p[i] += v
            p /= p.sum()
        norm = self.w / out[self.src] if len(self.w) else self.w           # each node's outgoing weights sum to 1
        r = p.copy()
        for _ in range(ITERATIONS):
            nxt = np.zeros(n)
            if len(self.w):
                np.add.at(nxt, self.dst, r[self.src] * norm)
            dangling = r[out == 0].sum()
            nxt = DAMPING * (nxt + dangling * p) + (1 - DAMPING) * p
            if np.abs(nxt - r).sum() < 1e-9:
                r = nxt
                break
            r = nxt
        return r

    def top(self, scores, limit: int = 20, *, tests: bool = False, skip: set[int] | None = None) -> list[int]:
        order = self.np.argsort(-scores)
        out = []
        for i in order:
            i = int(i)
            n = self.nodes[i]
            if scores[i] <= 1e-12:
                break                                        # not reachable from where the ranking started
            if n.kind == "file" or (not tests and kind_of(n.path) == "test") or (skip and i in skip):
                continue
            out.append(i)
            if len(out) >= limit:
                break
        return out

    def describe(self, ids: list[int], budget: int = 1800) -> str:
        """Short "file:" then "  line: signature" lines, files in order of their best definition."""
        texts: dict[str, list[str]] = {}
        groups: dict[str, list[int]] = {}
        for i in ids:
            groups.setdefault(self.nodes[i].path, []).append(i)
        out, used = [], 0
        for path, items in groups.items():
            if path not in texts:
                texts[path] = (self.ix.read_text(path) or "").split("\n")
            lines = [f"{path}:"]
            for i in sorted(items, key=lambda j: self.nodes[j].start):
                n = self.nodes[i]
                sig = texts[path][n.start - 1].strip() if 0 < n.start <= len(texts[path]) else n.qual
                if sig.startswith("@") and n.start < len(texts[path]):        # a decorator: the next line says more
                    sig = texts[path][n.start].strip()
                lines.append(f"  {n.start}: {sig[:140]}  ({n.qual})")
            block = "\n".join(lines)
            if used + len(block) > budget and out:
                break
            out.append(block)
            used += len(block) + 1
        return "\n".join(out)


_QUOTED = re.compile(r"[`'\"“‘]([A-Za-z_][\w.:]*)[`'\"”’]")


def names_in(question: str) -> tuple[set[str], set[str]]:
    """(code-like names: snake_case, camelCase, Class.method, `quoted`; other words of 5+ letters)."""
    code: set[str] = set()
    for q in _QUOTED.findall(question):
        code.add(q.replace("::", "."))
    for w in re.findall(r"[A-Za-z_][\w]*(?:(?:\.|::)[A-Za-z_]\w*)*", question):
        w = w.replace("::", ".")
        if "_" in w.strip("_") or "." in w or re.search(r"[a-z][A-Z]", w) or re.match(r"^[A-Z][a-z]+[A-Z]", w):
            code.add(w)
            code.add(w.split(".")[-1])
    plain = {w for w in _WORD.findall(question) if len(w) >= 5 and w not in code and w.lower() == w}
    return code, plain


def graph_for(ix) -> CodeGraph | None:
    """The project's graph, built once per state of the index (kept on the index object)."""
    if not ix.has_structure():
        return None
    stamp = ix.db.execute("SELECT count(*), coalesce(max(rowid), 0) FROM calls").fetchone() + \
        ix.db.execute("SELECT count(*), coalesce(max(rowid), 0) FROM defs").fetchone()
    cached = getattr(ix, "_code_graph", None)
    if cached is not None and cached[0] == stamp:
        return cached[1]
    g = CodeGraph(ix)
    ix._code_graph = (stamp, g)
    return g


def central_code(ix, limit: int = 25) -> list[Node]:
    g = graph_for(ix)
    if g is None or not g.nodes:
        return []
    return [g.nodes[i] for i in g.top(g.rank(), limit)]


def relevant_code(ix, question: str, hits=(), limit: int = 14, budget: int = 1800) -> str:
    """The code most connected to the question, or "" when the project has no parsed code or nothing to start from."""
    g = graph_for(ix)
    if g is None or not g.nodes:
        return ""
    personal: dict[int, float] = {}
    for r, h in enumerate(hits or ()):
        node = g.node_at(h.path, h.start + min(2, max(0, h.end - h.start)))
        if node >= 0:
            personal[node] = personal.get(node, 0) + 1.0 / (1 + r)
    code_words, plain_words = names_in(question)
    if code_words or plain_words:
        by_name: dict[str, list[int]] = {}
        for i, n in enumerate(g.nodes):
            if n.qual:
                by_name.setdefault(n.qual.split(".")[-1], []).append(i)
                by_name.setdefault(n.qual, []).append(i)
        for w in code_words:
            for i in by_name.get(w, [])[:6]:
                personal[i] = personal.get(i, 0) + 2.0
        for w in (plain_words if not personal else ()):   # ordinary words only when the search found nothing
            found = by_name.get(w, [])
            if 0 < len(found) <= 2:
                for i in found:
                    personal[i] = personal.get(i, 0) + 0.3
    if not personal:
        return ""
    scores = g.rank(personal)
    seeds = set(personal)
    ids = g.top(scores, limit, skip=None)
    ids = [i for i in ids if i in seeds][:6] + [i for i in ids if i not in seeds]
    return g.describe(ids[:limit], budget)
