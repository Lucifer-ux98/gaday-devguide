"""Gaday DevGuide's project index: what it learns from a folder or a program.

Every source and doc file of the project is cut into passages a model can read: Python by function and class (a long
class by method), Kotlin by fun/class, C, C++, C#, Java, JavaScript/TypeScript, Go, Rust, PHP, Ruby, Swift and Dart by
their functions, classes and types, Markdown by heading, the rest by windows of lines. What DevGuide learns from a
program (an .exe) is kept as "virtual" documents under ``@program/…`` (exe.py writes them; they are read like files). The passages go into SQLite
with full-text search (FTS5, BM25); identifiers are also stored split into words (``never_without_asking`` → "never
without asking") so a question in plain words finds them. If an embedding model is installed, passages also get vectors
and search blends both (reciprocal rank fusion).

Only files that changed since the last time are read again (size + modification time, then a hash). Secrets are never
indexed: keys, keystores, certificates, .env files, issued licenses, local.properties.
"""
from __future__ import annotations

import ast
import fnmatch
import hashlib
import math
import os
import re
import sqlite3
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

from . import syntax

SCHEMA_VERSION = 2                  # 2: definitions and calls (tree-sitter)

CODE_EXT = {".py", ".pyw", ".kt", ".kts", ".java", ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".cs", ".fs", ".vb",
            ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".vue", ".svelte", ".go", ".rs", ".php", ".rb", ".swift",
            ".dart", ".lua", ".pl", ".pm", ".r", ".scala", ".groovy", ".m", ".mm", ".sql", ".ps1", ".psm1", ".bat",
            ".cmd", ".sh", ".bash", ".zsh", ".gd", ".hlsl", ".glsl", ".shader", ".asm", ".pas", ".dpr", ".ex", ".exs",
            ".erl", ".hs", ".clj", ".jl", ".zig", ".nim", ".v", ".cmake", ".mk", ".gradle", ".ipynb"}
DOC_EXT = {".md", ".markdown", ".rst", ".txt", ".adoc", ".org", ".tex"}
OTHER_EXT = {".iss", ".spec", ".toml", ".cfg", ".ini", ".conf", ".properties", ".html", ".htm", ".css", ".scss",
             ".less", ".xml", ".xaml", ".json", ".jsonc", ".yml", ".yaml", ".csproj", ".vcxproj", ".sln", ".plist",
             ".manifest", ".reg", ".lock", ".env.example", ".editorconfig", ".csv", ".tsv", ".po", ".resx"}
TEXT_EXT = CODE_EXT | DOC_EXT | OTHER_EXT
TEXT_NAMES = {"makefile", "dockerfile", "cmakelists.txt", "readme", "license", "changelog", "procfile", "gemfile",
              "rakefile", "vagrantfile", "jenkinsfile", ".gitignore"}
SKIP_DIRS = {".venv", "venv", "env", ".git", ".hg", ".svn", "__pycache__", "build", "dist", ".gradle", "node_modules",
             ".pytest_cache", ".idea", ".vscode", "out", ".mypy_cache", ".ruff_cache", ".next", ".nuxt", "target",
             "bin", "obj", ".vs", "packages", "bower_components", ".tox", ".cache", "coverage", ".dart_tool",
             "Pods", "DerivedData", ".gdg"}
MAX_FILES = 30_000                  # a folder with more than this is read up to here (the biggest projects)
# never read, never shown to the model (also refused by read_file)
SECRET_PATTERNS = ("*.pfx", "*.p12", "*.jks", "*.keystore", "*.pem", "*.key", "*.der", "*.crt", "*.cer", ".env",
                   ".env.*", "*.env", "local.properties", "keystore.properties", "issued_licenses*", "*private*key*",
                   "*secret*", "*credentials*", "*.kdbx", "id_rsa*", "id_ed25519*")
SKIP_FILES = ("*.min.js", "*.min.css", "*.map", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock",
              "cargo.lock", "*.qm", "nodeids", "lastfailed", "*.designer.cs")
MAX_FILE_BYTES = 600_000
MAX_CHUNK_LINES = 120
WINDOW = 80
MAX_CHUNK_CHARS = 7000

KIND_WEIGHT = {"code": 1.0, "doc": 1.0, "test": 0.75, "other": 0.8}


# texts that count less than the code and the guides (they are still found)
PATH_WEIGHT: tuple = ()
NAME_WEIGHT = (("changelog", 0.7), ("third_party", 0.3), ("license", 0.4), ("notice", 0.4))


def path_weight(rel: str) -> float:
    for prefix, w in PATH_WEIGHT:
        if rel.startswith(prefix):
            return w
    name = rel.rsplit("/", 1)[-1].lower()
    for key, w in NAME_WEIGHT:
        if name.startswith(key):
            return w
    return 1.0


def is_secret(rel: str) -> bool:
    name = rel.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return any(fnmatch.fnmatch(name, p) for p in SECRET_PATTERNS)


def wanted(rel: str) -> bool:
    rel = rel.replace("\\", "/")
    parts = rel.split("/")
    if any(p in SKIP_DIRS for p in parts[:-1]):
        return False
    name = parts[-1]
    if rel.startswith("@"):
        return True                                      # what DevGuide learnt from a program (virtual documents)
    if is_secret(rel) or any(fnmatch.fnmatch(name.lower(), p) for p in SKIP_FILES):
        return False
    low = name.lower()
    return Path(low).suffix in TEXT_EXT or low in TEXT_NAMES or low.split(".")[0] in ("readme", "license", "changelog")


_TEST_DIRS = {"test", "tests", "__tests__", "spec", "specs", "testing", "unittests", "test_data"}


def kind_of(rel: str) -> str:
    rel = rel.replace("\\", "/")
    if rel.startswith("@"):
        return "doc"
    parts = rel.lower().split("/")
    name = parts[-1]
    ext = Path(name).suffix
    if ext in CODE_EXT and (any(p in _TEST_DIRS for p in parts[:-1]) or name.startswith("test_")
                            or re.search(r"[._-](test|tests|spec)\.[a-z]+$", name)):
        return "test"
    if ext in DOC_EXT or name.split(".")[0] in ("readme", "changelog", "license"):
        return "doc"
    if ext in CODE_EXT or name in ("makefile", "dockerfile", "cmakelists.txt"):
        return "code"
    return "other"


_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")


def split_words(text: str) -> str:
    """Identifiers as words: ``never_without_asking`` / ``RecipeService`` → "never without asking" / "recipe service"."""
    out = []
    for ident in set(_IDENT.findall(text)):
        if "_" in ident or _CAMEL.search(ident):
            out.append(" ".join(w for w in _CAMEL.sub(" ", ident).replace("_", " ").lower().split() if w))
    return " ".join(out)


@dataclass
class Passage:
    path: str
    start: int            # first line, 1-based
    end: int              # last line
    symbol: str           # "RecipeService._asker", "## 11k. 0.70.6", "lines 1-80"
    kind: str
    text: str

    @property
    def where(self) -> str:
        return f"{self.path}:{self.start}-{self.end}"


# ------------------------------------------------------------------------------------------------ cutting files
def _window(path: str, lines: list[str], kind: str, start_at: int = 1, label: str = "") -> list[Passage]:
    out = []
    for i in range(0, len(lines), WINDOW):
        part = lines[i:i + WINDOW]
        s = start_at + i
        out.append(Passage(path, s, s + len(part) - 1, label or f"lines {s}-{s + len(part) - 1}", kind,
                           "\n".join(part)[:MAX_CHUNK_CHARS]))
    return out


def _span(path, lines, a, b, symbol, kind) -> list[Passage]:
    """Lines a..b (1-based, inclusive) as one passage, or several if long."""
    part = lines[a - 1:b]
    if len(part) <= MAX_CHUNK_LINES:
        return [Passage(path, a, b, symbol, kind, "\n".join(part)[:MAX_CHUNK_CHARS])]
    out = []
    for i in range(0, len(part), MAX_CHUNK_LINES):
        seg = part[i:i + MAX_CHUNK_LINES]
        s = a + i
        tag = f"{symbol} (part {i // MAX_CHUNK_LINES + 1})"
        out.append(Passage(path, s, s + len(seg) - 1, tag, kind, "\n".join(seg)[:MAX_CHUNK_CHARS]))
    return out


_CONST = re.compile(r"^_?[A-Z][A-Z0-9_]{2,}$")
COMMON_CALLS = {"get", "set", "add", "append", "extend", "insert", "remove", "pop", "clear", "copy", "update", "keys",
                "values", "items", "join", "split", "strip", "format", "replace", "find", "index", "count", "sort",
                "sorted", "open", "close", "read", "write", "flush", "send", "recv", "start", "stop", "run", "wait",
                "emit", "connect", "disconnect", "text", "settext", "show", "hide", "exec", "call", "apply", "bind",
                "push", "map", "filter", "reduce", "then", "catch", "log", "info", "debug", "warn", "warning", "error",
                "exception", "print", "printf", "println", "tostring", "equals", "hashcode", "length", "size",
                "isempty", "contains", "parse", "load", "loads", "dump", "dumps", "encode", "decode", "lower", "upper",
                "next", "iter", "list", "dict", "tuple", "type", "name", "path", "exists", "mkdir", "addwidget",
                "addlayout", "setlayout", "setstylesheet", "resize", "move", "setvisible", "setenabled", "any", "all",
                "sum", "min", "max", "abs", "round", "repr", "hasattr", "getattr", "setattr", "isinstance", "super",
                "label", "button", "release", "acquire", "submit", "result", "group", "match", "search", "sub",
                "findall", "compile", "execute", "fetchone", "fetchall", "commit", "rollback", "make", "new", "init",
                "invoke", "dispose", "render", "draw", "paint", "update_ui", "refresh", "reset", "test", "check"}


def cut_python(path: str, text: str, kind: str) -> list[Passage]:
    lines = text.split("\n")
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return _window(path, lines, kind)
    out: list[Passage] = []
    covered: set[int] = set()

    def first_line(node) -> int:
        decs = getattr(node, "decorator_list", None) or []
        return min([node.lineno] + [d.lineno for d in decs])

    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            a, b = first_line(node), node.end_lineno or node.lineno
            covered.update(range(a, b + 1))
            if isinstance(node, ast.ClassDef) and b - a + 1 > MAX_CHUNK_LINES:
                methods = [m for m in node.body if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef))]
                head_end = (first_line(methods[0]) - 1) if methods else b
                out += _span(path, lines, a, max(a, head_end), f"class {node.name}", kind)
                for m in methods:
                    ma, mb = first_line(m), m.end_lineno or m.lineno
                    out += _span(path, lines, ma, mb, f"{node.name}.{m.name}", kind)
            else:
                prefix = "class " if isinstance(node, ast.ClassDef) else "def "
                out += _span(path, lines, a, b, prefix + node.name, kind)
    # module constants (UPPER_CASE = …) also as passages of their own: "MATH_RULES", "FROST_MAX" are asked for by name
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name) and _CONST.match(t.id)]
            if names:
                a, b = node.lineno, node.end_lineno or node.lineno
                out += _span(path, lines, a, b, "const " + ", ".join(names), kind)
    # the module's own lines (docstring, imports, constants) in windows
    rest, run_start = [], None
    for i in range(1, len(lines) + 1):
        if i not in covered:
            if run_start is None:
                run_start = i
        elif run_start is not None:
            rest.append((run_start, i - 1))
            run_start = None
    if run_start is not None:
        rest.append((run_start, len(lines)))
    for a, b in rest:
        seg = lines[a - 1:b]
        if not any(x.strip() for x in seg):
            continue
        label = "module top" if a == 1 else f"module lines {a}-{b}"
        out += _window(path, seg, kind, a, label)
    out.sort(key=lambda p: p.start)
    return out


_KT_DECL = re.compile(r"^\s*(?:(?:private|internal|public|override|suspend|data|sealed|abstract|open|inline|enum)\s+)*"
                      r"(fun|class|object|interface)\s+([A-Za-z_][\w.<>]*)")


def cut_kotlin(path: str, text: str, kind: str) -> list[Passage]:
    lines = text.split("\n")
    starts = [(i + 1, m.group(1), m.group(2)) for i, ln in enumerate(lines) if (m := _KT_DECL.match(ln))]
    if not starts:
        return _window(path, lines, kind)
    out = []
    if starts[0][0] > 1:
        out += _window(path, lines[:starts[0][0] - 1], kind, 1, "file top")
    for n, (s, what, name) in enumerate(starts):
        e = (starts[n + 1][0] - 1) if n + 1 < len(starts) else len(lines)
        out += _span(path, lines, s, e, f"{what} {name}", kind)
    return out


# C-like and other languages: a declaration starts a passage (functions, classes, structs, interfaces, enums, impls…)
_DECL = {
    "c": re.compile(r"^(?:[A-Za-z_][\w\s\*&:<>,\[\]]*?\s+)?\**([A-Za-z_][\w:~]*)\s*\([^;]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{?\s*$"
                    r"|^\s*(?:typedef\s+)?(?:struct|class|union|enum(?:\s+class)?|namespace)\s+([A-Za-z_]\w*)"),
    "cs": re.compile(r"^\s*(?:\[[^\]]*\]\s*)*(?:(?:public|private|protected|internal|static|sealed|abstract|partial|"
                     r"async|override|virtual|readonly|unsafe|extern|new)\s+)*(?:class|interface|struct|enum|record|"
                     r"namespace|[\w<>\[\],\.?]+\s+([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\()\s*([A-Za-z_]\w*)?"),
    "java": re.compile(r"^\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:(?:public|private|protected|static|final|abstract|synchronized|"
                       r"native|default)\s+)*(?:class|interface|enum|record|[\w<>\[\],\.?]+\s+([A-Za-z_]\w*)\s*\()\s*([A-Za-z_]\w*)?"),
    "js": re.compile(r"^\s*(?:export\s+(?:default\s+)?)?(?:async\s+)?(?:function\*?\s+([A-Za-z_$][\w$]*)|class\s+"
                     r"([A-Za-z_$][\w$]*)|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|"
                     r"[A-Za-z_$][\w$]*)\s*=>|interface\s+([A-Za-z_$][\w$]*)|type\s+([A-Za-z_$][\w$]*)\s*=|"
                     r"enum\s+([A-Za-z_$][\w$]*))"),
    "go": re.compile(r"^func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)|^type\s+([A-Za-z_]\w*)"),
    "rs": re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?(?:fn\s+([A-Za-z_]\w*)|struct\s+"
                     r"([A-Za-z_]\w*)|enum\s+([A-Za-z_]\w*)|trait\s+([A-Za-z_]\w*)|impl(?:<[^>]*>)?\s+([\w:<>]+)|"
                     r"mod\s+([A-Za-z_]\w*))"),
    "php": re.compile(r"^\s*(?:(?:public|private|protected|static|abstract|final)\s+)*(?:function\s+([A-Za-z_]\w*)|"
                      r"class\s+([A-Za-z_]\w*)|interface\s+([A-Za-z_]\w*)|trait\s+([A-Za-z_]\w*))"),
    "rb": re.compile(r"^\s*(?:def\s+([\w.?!]+)|class\s+([A-Z]\w*)|module\s+([A-Z]\w*))"),
    "swift": re.compile(r"^\s*(?:(?:public|private|internal|open|fileprivate|static|final|override|@\w+)\s+)*"
                        r"(?:func\s+([A-Za-z_]\w*)|class\s+([A-Za-z_]\w*)|struct\s+([A-Za-z_]\w*)|enum\s+"
                        r"([A-Za-z_]\w*)|protocol\s+([A-Za-z_]\w*)|extension\s+([A-Za-z_]\w*))"),
    "dart": re.compile(r"^\s*(?:abstract\s+)?(?:class|mixin|enum|extension)\s+([A-Za-z_]\w*)|"
                       r"^\s*(?:static\s+)?(?:Future<[^>]*>|void|[A-Z]\w*(?:<[^>]*>)?|int|double|bool|String)\s+([a-z_]\w*)\s*\("),
}
_DECL_LANG = {".c": "c", ".h": "c", ".cc": "c", ".cpp": "c", ".cxx": "c", ".hpp": "c", ".hh": "c", ".m": "c", ".mm": "c",
              ".cs": "cs", ".java": "java", ".scala": "java", ".groovy": "java", ".js": "js", ".mjs": "js", ".cjs": "js",
              ".jsx": "js", ".ts": "js", ".tsx": "js", ".vue": "js", ".svelte": "js", ".go": "go", ".rs": "rs",
              ".php": "php", ".rb": "rb", ".swift": "swift", ".dart": "dart"}
_KEYWORDS = {"if", "for", "while", "switch", "return", "catch", "else", "do", "sizeof", "new", "delete", "case", "using"}


def cut_declarations(path: str, text: str, kind: str, lang: str) -> list[Passage]:
    lines = text.split("\n")
    rx = _DECL[lang]
    starts = []
    for i, ln in enumerate(lines):
        if not ln.strip() or ln.lstrip().startswith(("//", "/*", "*", "#")) and lang != "rb":
            continue
        m = rx.match(ln)
        if not m:
            continue
        name = next((g for g in m.groups() if g), "")
        if not name or name in _KEYWORDS:
            continue
        if lang in ("c", "cs", "java") and len(ln) - len(ln.lstrip()) > 8:
            continue                                     # deep inside a body: a call, not a definition
        starts.append((i + 1, name))
    if not starts:
        return _window(path, lines, kind)
    out = []
    if starts[0][0] > 1:
        out += _window(path, lines[:starts[0][0] - 1], kind, 1, "file top")
    for n, (s, name) in enumerate(starts):
        e = (starts[n + 1][0] - 1) if n + 1 < len(starts) else len(lines)
        out += _span(path, lines, s, e, name, kind)
    return out


_HEAD = re.compile(r"^(#{1,4})\s+(.*)")


def cut_markdown(path: str, text: str, kind: str) -> list[Passage]:
    lines = text.split("\n")
    heads = [(i + 1, m.group(2).strip()) for i, ln in enumerate(lines) if (m := _HEAD.match(ln))]
    if not heads:
        return _window(path, lines, kind)
    out = []
    if heads[0][0] > 1:
        out += _window(path, lines[:heads[0][0] - 1], kind, 1, "top")
    for n, (s, title) in enumerate(heads):
        e = (heads[n + 1][0] - 1) if n + 1 < len(heads) else len(lines)
        out += _span(path, lines, s, e, title[:120], kind)
    return out


def cut_tree(path: str, text: str, kind: str, defs) -> list[Passage]:
    """Passages along the definitions tree-sitter found: each top-level function or class whole; a class (or
    namespace, module, impl) too long for one passage as its head plus one passage per member; the lines between
    them (imports, top-level code) in windows."""
    lines = text.split("\n")
    out: list[Passage] = []
    covered: set[int] = set()
    containers = {"class", "struct", "interface", "enum", "trait", "impl", "module", "namespace", "object", "protocol",
                  "record", "union", "type"}

    def children(d):
        return [c for c in defs if c.depth == d.depth + 1 and c.start >= d.start and c.end <= d.end and c is not d]

    def label(d):
        return f"{d.kind} {d.qual}" if d.kind in containers else d.qual

    def take(d):
        kids = children(d)
        size = d.end - d.start + 1
        if kids and (d.kind in ("namespace", "module") or (d.kind in containers and size > MAX_CHUNK_LINES)):
            head_end = kids[0].start - 1
            if d.kind not in ("namespace", "module") and head_end >= d.start:
                out.extend(_span(path, lines, d.start, head_end, label(d), kind))
                covered.update(range(d.start, head_end + 1))
            for c in kids:
                take(c)
            return
        out.extend(_span(path, lines, d.start, d.end, label(d), kind))
        covered.update(range(d.start, d.end + 1))

    for d in defs:
        if d.depth == 0:
            take(d)
    run = None
    for i in range(1, len(lines) + 2):
        free = i <= len(lines) and i not in covered
        if free and run is None:
            run = i
        elif not free and run is not None:
            seg = lines[run - 1:i - 1]
            if any(x.strip() not in ("", "}", "};", "})", "end", ")", "]") for x in seg):   # not just closing brackets
                out.extend(_window(path, seg, kind, run, "file top" if run == 1 else f"lines {run}-{i - 1}"))
            run = None
    out.sort(key=lambda p: p.start)
    return out


def cut_file(rel: str, text: str, tree=None) -> list[Passage]:
    """``tree``: (definitions, calls) from syntax.analyse, when tree-sitter read the file."""
    kind = kind_of(rel)
    ext = Path(rel).suffix.lower()
    if ext == ".py":
        return cut_python(rel, text, kind)
    if tree is not None and tree[0] and not rel.startswith("@"):
        return cut_tree(rel, text, kind, tree[0])
    if ext in (".kt", ".kts"):
        return cut_kotlin(rel, text, kind)
    if ext in (".md", ".markdown") or rel.startswith("@"):
        return cut_markdown(rel, text, kind)
    if ext in _DECL_LANG:
        return cut_declarations(rel, text, kind, _DECL_LANG[ext])
    if ext == ".ipynb":
        return _window(rel, notebook_text(text).split("\n"), kind)
    return _window(rel, text.split("\n"), kind)


def decode(raw: bytes) -> str:
    """UTF-8 (with or without BOM), UTF-16 with a BOM (Windows' own text files), else Windows-1252/Latin-1."""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        try:
            return raw.decode("utf-16")
        except UnicodeDecodeError:
            pass
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252")
        except UnicodeDecodeError:
            return raw.decode("latin-1")


def notebook_text(text: str) -> str:
    """A Jupyter notebook's cells as plain text (code and markdown; outputs left out)."""
    import json as _json
    try:
        nb = _json.loads(text)
        cells = nb.get("cells") or []
        return "\n\n".join("".join(c.get("source") or []) for c in cells)
    except (ValueError, AttributeError, TypeError):
        return text


# ------------------------------------------------------------------------------------------------ the index
def default_data_dir() -> Path:
    from .paths import data_dir
    return data_dir()


def _pack(vec: list[float]) -> bytes:
    n = math.sqrt(sum(x * x for x in vec)) or 1.0
    return struct.pack(f"{len(vec)}f", *[x / n for x in vec])


def _unpack(b: bytes) -> list[float]:
    return list(struct.unpack(f"{len(b) // 4}f", b))


_STOP = set("""a an the and or of to in on at for with by is are was were be been it its this that these those how what
which where when who why do does did can could should would will i me my we our you your he she they them from as into
about there here please tell show explain want need make made using use used change modify file files project gaday
code program app""".split())


def stem(w: str) -> str:
    """A rough English stem for prefix search: approvals → approval, steps → step, running → runn."""
    for suf in ("ies", "es", "s", "ing", "ed"):
        if len(w) > len(suf) + 3 and w.endswith(suf) and not w.endswith("ss"):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def query_terms(q: str) -> list[str]:
    low = q.lower()
    joined = [a + b for a, b in re.findall(r"\b([a-z]{2,})-([a-z]{2,})\b", low)]   # self-test → selftest
    words = re.findall(r"[A-Za-z0-9_]+|[가-힣]+", low) + joined
    out = []
    for w in words:
        if w in _STOP or len(w) < 2:
            continue
        out.append(w)
        if "_" in w:
            out += [p for p in w.split("_") if len(p) > 1 and p not in _STOP]
    seen, uniq = set(), []
    for w in out:
        if w not in seen:
            seen.add(w)
            uniq.append(w)
    return uniq[:24]


class ProjectIndex:
    """``root``: the project folder (for a program: the folder it is in). ``only_text``: a program's folder is read for
    its help, docs and settings only (``wanted`` files, at most ``max_files``, ``max_depth`` folders deep)."""

    def __init__(self, root: Path, db_path: Path | None = None, *, max_files: int = MAX_FILES, max_depth: int = 0):
        self.root = Path(root).resolve()
        self.max_files, self.max_depth = max_files, max_depth
        self.truncated = False                          # more files than max_files: read up to there
        db_path = db_path or (default_data_dir() / "index.db")
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._lock = threading.RLock()
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=OFF")            # a cache: it can always be read again
        self._init()

    def _init(self) -> None:
        v = self.db.execute("PRAGMA user_version").fetchone()[0]
        if v != SCHEMA_VERSION:
            for t in ("files", "passages", "fts", "vectors", "virtual", "defs", "calls"):
                self.db.execute(f"DROP TABLE IF EXISTS {t}")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, size INTEGER, mtime REAL, sha TEXT, lines INTEGER);
            CREATE TABLE IF NOT EXISTS passages (id INTEGER PRIMARY KEY, path TEXT, start INTEGER, "end" INTEGER,
                symbol TEXT, kind TEXT, text TEXT);
            CREATE INDEX IF NOT EXISTS passages_path ON passages(path);
            CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(path, symbol, text, words, tokenize="unicode61");
            CREATE TABLE IF NOT EXISTS vectors (id INTEGER PRIMARY KEY, model TEXT, vec BLOB);
            CREATE TABLE IF NOT EXISTS virtual (path TEXT PRIMARY KEY, text TEXT);
            CREATE TABLE IF NOT EXISTS defs (path TEXT, name TEXT, qual TEXT, kind TEXT, start INTEGER, "end" INTEGER,
                depth INTEGER);
            CREATE INDEX IF NOT EXISTS defs_name ON defs(name);
            CREATE INDEX IF NOT EXISTS defs_path ON defs(path);
            CREATE TABLE IF NOT EXISTS calls (path TEXT, line INTEGER, name TEXT, caller TEXT, recv TEXT);
            CREATE INDEX IF NOT EXISTS calls_name ON calls(name);
            CREATE INDEX IF NOT EXISTS calls_path ON calls(path);
        """)
        self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # -- reading the project ------------------------------------------------------------------
    def project_files(self) -> list[str]:
        out = []
        self.truncated = False
        for dirpath, dirnames, filenames in os.walk(self.root):
            depth = len(Path(dirpath).relative_to(self.root).parts)
            if self.max_depth and depth >= self.max_depth:
                dirnames[:] = []
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith("."))
            for f in sorted(filenames):
                full = Path(dirpath) / f
                rel = full.relative_to(self.root).as_posix()
                if wanted(rel) and not rel.startswith("@"):
                    try:
                        if full.stat().st_size <= MAX_FILE_BYTES:
                            out.append(rel)
                    except OSError:
                        pass
                if len(out) >= self.max_files:
                    self.truncated = True
                    return sorted(out)
        return sorted(out)

    # -- what DevGuide learnt from a program (exe.py): documents with no file on disk ---------------------------------
    def set_virtual(self, docs: dict[str, str]) -> None:
        """Replace every virtual document (paths start with "@") with ``docs``."""
        with self._lock:
            for (rel,) in self.db.execute("SELECT path FROM virtual").fetchall():
                if rel not in docs:
                    self._drop_file(rel)
                    self.db.execute("DELETE FROM virtual WHERE path=?", (rel,))
            for rel, text in docs.items():
                sha = hashlib.sha1(text.encode("utf-8")).hexdigest()
                old = self.db.execute("SELECT sha FROM files WHERE path=?", (rel,)).fetchone()
                if old and old[0] == sha:
                    continue
                self.db.execute("INSERT OR REPLACE INTO virtual VALUES (?,?)", (rel, text))
                self._replace_file(rel, text, len(text), 0.0, sha)
            self.db.commit()

    def read_text(self, rel: str) -> str | None:
        """A file's text (a virtual document's too), or None."""
        if rel.startswith("@"):
            r = self.db.execute("SELECT text FROM virtual WHERE path=?", (rel,)).fetchone()
            return r[0] if r else None
        try:
            return (self.root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None

    def refresh(self, progress=None, cancel: threading.Event | None = None) -> dict:
        """Read again only what changed; drop files that are gone. Returns counts."""
        files = self.project_files()
        known = {r[0]: (r[1], r[2], r[3]) for r in self.db.execute("SELECT path, size, mtime, sha FROM files")}
        changed = removed = 0
        for n, rel in enumerate(files):
            if cancel is not None and cancel.is_set():
                break
            full = self.root / rel
            try:
                st = full.stat()
            except OSError:
                continue
            old = known.get(rel)
            if old and old[0] == st.st_size and abs(old[1] - st.st_mtime) < 1e-6:
                continue
            try:
                raw = full.read_bytes()
            except OSError:
                continue
            sha = hashlib.sha1(raw).hexdigest()
            if old and old[2] == sha:
                with self._lock:
                    self.db.execute("UPDATE files SET size=?, mtime=? WHERE path=?", (st.st_size, st.st_mtime, rel))
                continue
            text = decode(raw).replace("\r\n", "\n")
            if rel.lower().endswith(".ipynb"):
                text = notebook_text(text)
            self._replace_file(rel, text, st.st_size, st.st_mtime, sha)
            changed += 1
            if progress and changed % 20 == 0:
                progress(f"Reading the project… {n + 1}/{len(files)} files")
        gone = {k for k in known if not k.startswith("@")} - set(files)
        for rel in gone:
            self._drop_file(rel)
            removed += 1
        with self._lock:
            self.db.commit()
        return {"files": len(files), "changed": changed, "removed": removed, "passages": self.count()}

    def _drop_file(self, rel: str) -> None:
        with self._lock:
            ids = [r[0] for r in self.db.execute("SELECT id FROM passages WHERE path=?", (rel,))]
            self.db.executemany("DELETE FROM fts WHERE rowid=?", [(i,) for i in ids])
            self.db.executemany("DELETE FROM vectors WHERE id=?", [(i,) for i in ids])
            self.db.execute("DELETE FROM passages WHERE path=?", (rel,))
            self.db.execute("DELETE FROM files WHERE path=?", (rel,))
            self.db.execute("DELETE FROM defs WHERE path=?", (rel,))
            self.db.execute("DELETE FROM calls WHERE path=?", (rel,))

    def _replace_file(self, rel: str, text: str, size: int, mtime: float, sha: str) -> None:
        tree = None if rel.startswith("@") or kind_of(rel) == "doc" else syntax.analyse(rel, text)
        passages = cut_file(rel, text, tree)
        with self._lock:
            self._drop_file(rel)
            self.db.execute("INSERT INTO files VALUES (?,?,?,?,?)", (rel, size, mtime, sha, text.count("\n") + 1))
            if tree is not None:
                defs, calls = tree
                self.db.executemany('INSERT INTO defs (path, name, qual, kind, start, "end", depth) VALUES (?,?,?,?,?,?,?)',
                                    [(rel, d.name, d.qual, d.kind, d.start, d.end, d.depth) for d in defs])
                self.db.executemany("INSERT INTO calls (path, line, name, caller, recv) VALUES (?,?,?,?,?)",
                                    [(rel, c.line, c.name, c.caller, c.recv) for c in calls])
            for p in passages:
                cur = self.db.execute('INSERT INTO passages (path, start, "end", symbol, kind, text) VALUES (?,?,?,?,?,?)',
                                      (p.path, p.start, p.end, p.symbol, p.kind, p.text))
                pid = cur.lastrowid
                path_words = " ".join(re.split(r"[/_.\-]", rel))
                self.db.execute("INSERT INTO fts (rowid, path, symbol, text, words) VALUES (?,?,?,?,?)",
                                (pid, path_words, p.symbol + " " + split_words(p.symbol), p.text, split_words(p.text)))

    # -- facts ---------------------------------------------------------------------------------
    def count(self) -> int:
        return self.db.execute("SELECT count(*) FROM passages").fetchone()[0]

    def file_count(self) -> int:
        return self.db.execute("SELECT count(*) FROM files").fetchone()[0]

    def known_files(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT path FROM files ORDER BY path")]

    def languages(self) -> list[tuple[str, int]]:
        """The kinds of files learnt, most first: [(".py", 120), (".md", 14), …]."""
        counts: dict[str, int] = {}
        for rel in self.known_files():
            if rel.startswith("@"):
                continue
            ext = Path(rel).suffix.lower() or Path(rel).name.lower()
            counts[ext] = counts.get(ext, 0) + 1
        return sorted(counts.items(), key=lambda x: -x[1])

    def made_by_code(self, name: str) -> bool:
        """The project's own code (not its docs or tests) names this file, so it is one the program writes when it
        runs (INSTALL.bat in the offline kit, tools/i18n/missing.json from the translation harvest)."""
        with self._lock:
            row = self.db.execute("SELECT 1 FROM passages WHERE kind = 'code' AND instr(text, ?) > 0 LIMIT 1",
                                  (name,)).fetchone()
        return row is not None

    def file_lines(self, rel: str) -> int:
        r = self.db.execute("SELECT lines FROM files WHERE path=?", (rel,)).fetchone()
        return r[0] if r else 0

    def passage(self, pid: int) -> Passage | None:
        r = self.db.execute('SELECT path, start, "end", symbol, kind, text FROM passages WHERE id=?', (pid,)).fetchone()
        return Passage(*r) if r else None

    # -- search ----------------------------------------------------------------------------------
    def keyword_search(self, query: str, limit: int = 10, kinds: tuple[str, ...] = ()) -> list[tuple[int, float]]:
        terms = query_terms(query)
        if not terms:
            return []
        parts = []
        for t in terms:
            t = t.replace('"', "")
            st = stem(t)
            parts.append(f'"{st}"*' if len(st) >= 4 and st.isascii() else f'"{t}"')
        match = " OR ".join(parts)
        sql = ("SELECT p.id, bm25(fts, 6.0, 9.0, 1.0, 2.0) AS score, p.kind FROM fts JOIN passages p ON p.id = fts.rowid "
               "WHERE fts MATCH ? ORDER BY score LIMIT ?")
        try:
            rows = self.db.execute(sql, (match, limit * 4)).fetchall()
        except sqlite3.OperationalError:
            return []
        out = []
        for pid, score, kind in rows:
            if kinds and kind not in kinds:
                continue
            out.append((pid, -score * KIND_WEIGHT.get(kind, 1.0) * path_weight(self._path_of(pid))))
        out.sort(key=lambda x: -x[1])
        return out[:limit]

    def _path_of(self, pid: int) -> str:
        r = self.db.execute("SELECT path FROM passages WHERE id=?", (pid,)).fetchone()
        return r[0] if r else ""

    def vector_model(self) -> str:
        r = self.db.execute("SELECT model FROM vectors LIMIT 1").fetchone()
        return r[0] if r else ""

    def missing_vectors(self, model: str, limit: int = 64) -> list[tuple[int, str]]:
        rows = self.db.execute(
            "SELECT p.id, p.path, p.symbol, p.text FROM passages p LEFT JOIN vectors v ON v.id = p.id AND v.model = ? "
            "WHERE v.id IS NULL LIMIT ?", (model, limit)).fetchall()
        return [(pid, f"{path} {sym}\n{text[:1500]}") for pid, path, sym, text in rows]

    def count_missing_vectors(self, model: str) -> int:
        return self.db.execute("SELECT count(*) FROM passages p LEFT JOIN vectors v ON v.id = p.id AND v.model = ? "
                               "WHERE v.id IS NULL", (model,)).fetchone()[0]

    def add_vectors(self, model: str, items: list[tuple[int, list[float]]]) -> None:
        with self._lock:
            self.db.execute("DELETE FROM vectors WHERE model != ?", (model,))
            self.db.executemany("INSERT OR REPLACE INTO vectors (id, model, vec) VALUES (?,?,?)",
                                [(pid, model, _pack(v)) for pid, v in items])
            self.db.commit()

    def embed_missing(self, embed, model: str, cancel: threading.Event | None = None, progress=None) -> int:
        """Vectors for passages that have none (``embed(model, texts) -> vectors``)."""
        done = 0
        total = self.count_missing_vectors(model)
        while not (cancel is not None and cancel.is_set()):
            batch = self.missing_vectors(model, 32)
            if not batch:
                break
            vecs = embed(model, [t for _, t in batch])
            self.add_vectors(model, [(pid, v) for (pid, _), v in zip(batch, vecs)])
            done += len(batch)
            if progress:
                progress(f"Learning the meaning of passages… {done}/{total}")
        return done

    def vector_search(self, qvec: list[float], model: str, limit: int = 10, batch: int = 4000) -> list[tuple[int, float]]:
        """The passages closest in meaning. Read in batches of ``batch`` vectors, so a huge project never loads all its
        vectors into memory at once (100 000 passages of 1024 numbers would be 400 MB)."""
        import heapq
        q = _unpack(_pack(qvec))
        best: list[tuple[float, int]] = []
        try:
            import numpy as np
            qa = np.asarray(q, dtype=np.float32)
        except ImportError:
            np = None
        cur = self.db.execute("SELECT id, vec FROM vectors WHERE model=?", (model,))
        while True:
            rows = cur.fetchmany(batch)
            if not rows:
                break
            if np is not None:
                good = [r for r in rows if len(r[1]) == 4 * len(q)]
                if not good:
                    continue
                mat = np.frombuffer(b"".join(r[1] for r in good), dtype=np.float32).reshape(len(good), -1)
                sims = mat @ qa
                for k in np.argsort(-sims)[:limit]:
                    item = (float(sims[k]), good[k][0])
                    (heapq.heappush if len(best) < limit else heapq.heappushpop)(best, item)
            else:
                for pid, blob in rows:
                    v = _unpack(blob)
                    if len(v) == len(q):
                        item = (sum(a * b for a, b in zip(v, q)), pid)
                        (heapq.heappush if len(best) < limit else heapq.heappushpop)(best, item)
        return [(pid, sc) for sc, pid in sorted(best, reverse=True)]

    def search(self, query: str, limit: int = 8, *, qvec: list[float] | None = None, model: str = "",
               kinds: tuple[str, ...] = ()) -> list[Passage]:
        """Keywords and (when there are vectors) meaning, blended by rank."""
        kw = self.keyword_search(query, limit * 2, kinds)
        ranks: dict[int, float] = {}
        for r, (pid, _s) in enumerate(kw):
            ranks[pid] = ranks.get(pid, 0) + 1.0 / (60 + r)
        if qvec is not None and model:
            for r, (pid, _s) in enumerate(self.vector_search(qvec, model, limit * 2)):
                p = self.passage(pid)
                if p is None or (kinds and p.kind not in kinds):
                    continue
                ranks[pid] = ranks.get(pid, 0) + 1.0 / (60 + r) * KIND_WEIGHT.get(p.kind, 1.0) * path_weight(p.path)
        best = sorted(ranks, key=lambda i: -ranks[i])[:limit]
        return [p for i in best if (p := self.passage(i)) is not None]

    def find_symbol(self, name: str, limit: int = 12) -> list[Passage]:
        """Where a function, class, method or constant is defined: exact names first (``Class.method`` too), then
        constants (``NAME = …``), then names that contain it."""
        name = name.strip().strip("`").split("(")[0].strip().replace("::", ".").replace("->", ".")
        if not name:
            return []
        last = name.split(".")[-1]
        found = self.definitions(name, limit)
        if found:
            out: list[Passage] = []
            for d in found:
                p = self.passage_at(d["path"], d["start"])
                if p is not None and p not in out:
                    out.append(p)
            if out:
                return out[:limit]
        cols = 'SELECT path, start, "end", symbol, kind, text FROM passages '
        order = " ORDER BY kind = 'test', path LIMIT ?"
        exact: list[Passage] = []
        if "." in name:
            cls, meth = name.rsplit(".", 1)
            cls = cls.split(".")[-1]
            exact += [Passage(*r) for r in self.db.execute(cols + "WHERE symbol = ? OR symbol LIKE ?" + order,
                                                           (f"{cls}.{meth}", f"{cls}.{meth} (part %", limit))]
            if not exact:                      # a short class is one passage: the class holds the method
                for r in self.db.execute(cols + "WHERE symbol = ? OR symbol LIKE ?" + order,
                                         (f"class {cls}", f"class {cls} (part %", limit)):
                    p = Passage(*r)
                    if re.search(rf"\bdef {re.escape(meth)}\b|\bfun {re.escape(meth)}\b", p.text):
                        exact.append(p)
        if not exact:
            exact += [Passage(*r) for r in self.db.execute(
                cols + "WHERE symbol IN (?, ?, ?, ?, ?) OR symbol GLOB ? OR symbol GLOB ?" + order,
                (f"def {last}", f"class {last}", f"fun {last}", f"object {last}", f"const {last}", f"*.{last}",
                 f"*.{last} (part *", limit))]
        if not exact:                          # a method inside a short class (indexed as one passage)
            for path, line, _t in self.grep(rf"^\s*(async\s+)?def {re.escape(last)}\b|\bfun {re.escape(last)}\b",
                                            regex=True, limit=limit, case=True):
                p = self.passage_at(path, line)
                if p is not None and p not in exact:
                    exact.append(p)
            exact.sort(key=lambda p: p.kind == "test")
        if exact:
            return exact[:limit]
        consts = self.grep(rf"^\s*{re.escape(last)}\s*(:[^=]*)?=", regex=True, limit=limit, case=True)
        if consts:
            return [Passage(path, line, line, last, kind_of(path), text) for path, line, text in consts]
        rows = self.db.execute(cols + "WHERE symbol LIKE ?" + " ORDER BY kind = 'test', length(symbol) LIMIT ?",
                               (f"%{last}%", limit)).fetchall()
        return [Passage(*r) for r in rows]

    def definitions(self, name: str, limit: int = 12) -> list[dict]:
        """Where ``name`` is defined (tree-sitter): ``Class.method`` (or any ending of a qualified name), or a bare name;
        code before tests."""
        name = name.strip().replace("::", ".")
        if not name:
            return []
        last = name.split(".")[-1]
        cols = 'SELECT path, name, qual, kind, start, "end" FROM defs '
        if "." in name:
            rows = self.db.execute(cols + "WHERE name=? AND (qual=? OR qual LIKE ?)", (last, name, "%." + name)).fetchall()
        else:
            rows = self.db.execute(cols + "WHERE name=?", (last,)).fetchall()
        out = [dict(zip(("path", "name", "qual", "kind", "start", "end"), r)) for r in rows]
        out.sort(key=lambda d: (kind_of(d["path"]) == "test", d["kind"] in ("namespace", "module"), d["path"], d["start"]))
        return out[:limit]

    def uses(self, name: str, limit: int = 60) -> tuple[list[tuple[str, int, str]], int]:
        """Where ``name`` is called (tree-sitter): [(path, line, calling function)], newest code before tests, and how
        many calls there are in all."""
        last = name.strip().replace("::", ".").split(".")[-1].split("(")[0]
        total = self.db.execute("SELECT count(*) FROM calls WHERE name=?", (last,)).fetchone()[0]
        rows = self.db.execute("SELECT path, line, caller FROM calls WHERE name=? ORDER BY path, line", (last,)).fetchall()
        rows.sort(key=lambda r: (kind_of(r[0]) == "test", r[0], r[1]))
        return rows[:limit], total

    def most_called(self, limit: int = 30) -> list[tuple[str, int, int]]:
        """The project's own functions called from the most places: [(name, calls, files)]. A call counts when it
        surely means the project's function: a plain call to a top-level function (or module.function with the
        defining file's name), or self/this.method inside the same class. ``time.time()``, ``widget.addItem()``
        and other library calls that only share a name are left out."""
        top: dict[str, set[str]] = {}
        meth: dict[str, set[str]] = {}
        for name, qual, kind, depth, path in self.db.execute("SELECT name, qual, kind, depth, path FROM defs WHERE kind IN "
                                                             "('function','method')"):
            if kind == "function" and depth == 0:
                top.setdefault(name, set()).add(Path(path).stem.lower())
            elif "." in qual:
                meth.setdefault(name, set()).add(qual.rsplit(".", 1)[0].split(".")[-1])
        counts: dict[str, list] = {}
        for name, recv, caller, path, n in self.db.execute(
                "SELECT name, recv, caller, path, count(*) FROM calls GROUP BY name, recv, caller, path"):
            ok = False
            if name in top and (not recv or recv.lower() in top[name]):
                ok = True
            elif name in meth and recv in meth[name]:
                ok = True                                         # Cart.total(), new Cart().total()
            elif name in meth and recv in ("self", "this", "cls", "Self", "") and caller:
                owner = caller.split(".")[-2] if "." in caller else ""
                ok = owner in meth[name]                          # self.total(), or total() inside Cart (C#, Java, C++)
            if ok:
                c = counts.setdefault(name, [0, set()])
                c[0] += n
                c[1].add(path)
        out = [(k, v[0], len(v[1])) for k, v in counts.items()
               if k.lower() not in COMMON_CALLS and not (k.startswith("__") and k.endswith("__"))]
        out.sort(key=lambda r: (-r[2], -r[1], r[0]))
        return out[:limit]

    def recent_files(self, limit: int = 4000) -> list[str]:
        """The project's files DevGuide reads, most recently changed first (for watching them)."""
        return [r[0] for r in self.db.execute("SELECT path FROM files WHERE path NOT LIKE '@%' ORDER BY mtime DESC "
                                              "LIMIT ?", (limit,))]

    def has_structure(self) -> bool:
        return self.db.execute("SELECT 1 FROM defs LIMIT 1").fetchone() is not None

    def passage_at(self, path: str, line: int) -> Passage | None:
        r = self.db.execute('SELECT path, start, "end", symbol, kind, text FROM passages WHERE path=? AND start<=? '
                            'AND "end">=? ORDER BY "end"-start LIMIT 1', (path, line, line)).fetchone()
        return Passage(*r) if r else None

    def grep(self, pattern: str, *, regex: bool = False, limit: int = 40, path_prefix: str = "",
             case: bool = False) -> list[tuple[str, int, str]]:
        """Lines that contain the text (case-insensitive unless ``case``), as (path, line, text)."""
        try:
            rx = re.compile(pattern if regex else re.escape(pattern), 0 if case else re.IGNORECASE)
        except re.error:
            rx = re.compile(re.escape(pattern), re.IGNORECASE)
        out = []
        for rel in self.known_files():
            if path_prefix and not rel.startswith(path_prefix):
                continue
            text = self.read_text(rel)
            if text is None:
                continue
            for i, ln in enumerate(text.split("\n"), 1):
                if rx.search(ln):
                    out.append((rel, i, ln.strip()[:200]))
                    if len(out) >= limit:
                        return out
        return out
