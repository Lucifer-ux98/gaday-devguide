"""Learning a project: read its files into the index (only what changed since last time); for a program, also what
its .exe says about itself (exe.py) and the help, docs and settings files in its folder; then a map of the project
(what is where: folders, the main files, the classes and functions they define, what imports what) and, when an
embedding model is installed in Ollama, the meaning of each passage for searches in plain words.

Nothing is changed in the project, nothing is run, and nothing leaves the PC.
"""
from __future__ import annotations

import ast
import re
import threading
import time
from collections.abc import Callable
from pathlib import Path

from . import exe as E
from . import related as R
from . import rank as R_RANK
from . import syntax as R_SYNTAX
from .index import TEXT_EXT, ProjectIndex, wanted
from .projects import Project

PROGRAM_FOLDER_FILES = 3000             # a program's folder: help, docs and settings files read as text
PROGRAM_FOLDER_DEPTH = 4
MAP_TOP_FILES = 60
_IMPORT = {
    ".py": re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+))", re.MULTILINE),
    ".js": re.compile(r"""(?:import\s[^'"]*from\s*|require\()\s*['"]([^'"]+)['"]"""),
    ".ts": re.compile(r"""(?:import\s[^'"]*from\s*|require\()\s*['"]([^'"]+)['"]"""),
    ".go": re.compile(r'^\s*"([\w./-]+)"\s*$|^import\s+"([\w./-]+)"', re.MULTILINE),
    ".rs": re.compile(r"^\s*use\s+([\w:]+)", re.MULTILINE),
    ".cs": re.compile(r"^\s*using\s+([\w.]+)\s*;", re.MULTILINE),
    ".java": re.compile(r"^\s*import\s+([\w.]+)", re.MULTILINE),
    ".kt": re.compile(r"^\s*import\s+([\w.]+)", re.MULTILINE),
    ".c": re.compile(r'^\s*#include\s+[<"]([^>"]+)[>"]', re.MULTILINE),
    ".cpp": re.compile(r'^\s*#include\s+[<"]([^>"]+)[>"]', re.MULTILINE),
    ".h": re.compile(r'^\s*#include\s+[<"]([^>"]+)[>"]', re.MULTILINE),
}
_MAIN_NAMES = ("main.py", "__main__.py", "app.py", "manage.py", "setup.py", "pyproject.toml", "package.json",
               "main.go", "main.rs", "lib.rs", "cargo.toml", "program.cs", "main.cpp", "main.c", "index.js", "index.ts",
               "app.js", "server.js", "makefile", "cmakelists.txt", "build.gradle", "pom.xml", "readme.md", "dockerfile")


def open_index(p: Project) -> ProjectIndex:
    if p.kind == "program":
        return ProjectIndex(p.folder, p.index_path, max_files=PROGRAM_FOLDER_FILES, max_depth=PROGRAM_FOLDER_DEPTH)
    return ProjectIndex(p.folder, p.index_path)


def learn(p: Project, *, progress: Callable[[str], None] | None = None, cancel: threading.Event | None = None,
          embed=None, embed_model: str = "", quick: bool = False, stats: dict | None = None) -> Project:
    """Learn (or learn again) the project; returns it with its counts. ``embed(model, texts) -> vectors``.
    ``quick`` (files changed on disk): read only what changed and stop there when nothing did; ``stats`` gets the
    counts of files read again and removed."""
    say = progress or (lambda _t: None)
    if not p.exists():
        raise FileNotFoundError(f"{p.path} is not there any more.")
    ix = open_index(p)
    try:
        counts = None
        if quick and p.learned:
            counts = ix.refresh(progress=say, cancel=cancel)
            if stats is not None:
                stats.update(counts)
            if not counts["changed"] and not counts["removed"]:
                return p                                  # nothing that DevGuide reads has changed
        virtual: dict[str, str] = {}
        if p.kind == "program":
            docs, summary = E.learn_program(Path(p.path), progress=say)
            virtual.update(docs)
            folder = p.folder.resolve()

            def indexed(f: Path) -> str:
                try:
                    rel = f.resolve().relative_to(folder).as_posix()
                except ValueError:
                    return ""
                ok = f.suffix.lower() in TEXT_EXT and wanted(rel) and rel.count("/") < PROGRAM_FOLDER_DEPTH
                return rel if ok else ""
            try:
                version = E.read_pe(Path(p.path), full=False).version
            except Exception:
                version = {}
            more, found = R.learn_related(Path(p.path), version, progress=say, cancel=cancel, indexed=indexed)
            virtual.update(more)
            summary.update(found)
            p.summary = summary
            title, stem = str(summary.get("title") or ""), Path(p.path).stem
            if title and p.name == stem and title.lower() != stem.lower():
                p.name = f"{stem} ({title})"
        if counts is None:
            say("Reading the files…")
            counts = ix.refresh(progress=say, cancel=cancel)
            if stats is not None:
                stats.update(counts)
        if cancel is not None and cancel.is_set():
            p.note = "Stopped before the end; learn it again to finish."
            return p
        say("Making a map of the project…")
        virtual["@map/project-map.md"] = project_map(ix, p)
        if p.kind == "folder":
            try:
                from .history import recent_note
                note = recent_note(p.folder)
            except Exception:                            # noqa: BLE001 - the history only adds to it
                note = None
            if note:
                virtual["@git/recent.md"] = note
        ix.set_virtual(virtual)
        if embed is not None and embed_model:
            try:
                ix.embed_missing(embed, embed_model, cancel=cancel, progress=say)
            except Exception as e:                       # searches by words still work
                say(f"Searching by meaning is off: {e}")
        p.files = ix.file_count()
        p.passages = ix.count()
        p.languages = [[ext, n] for ext, n in ix.languages()[:12]]
        p.learned = time.time()
        p.note = (f"Read the first {counts['files']} files (the folder holds more)." if ix.truncated else "")
        return p
    finally:
        ix.close()


def project_map(ix: ProjectIndex, p: Project) -> str:
    """A map a model reads first: the folders and how many files each holds, the main files, the classes and functions
    each file defines and what the code imports most."""
    files = [f for f in ix.known_files() if not f.startswith("@")]
    lines = [f"# Map of {p.name}", "", f"{'Program' if p.kind == 'program' else 'Project folder'}: `{p.path}`",
             f"{len(files)} files learnt.", ""]
    langs = ix.languages()[:10]
    if langs:
        lines.append("Kinds of files: " + ", ".join(f"{e} ({n})" for e, n in langs) + ".")
        lines.append("")
    folders: dict[str, int] = {}
    for f in files:
        top = f.split("/")[0] + "/" if "/" in f else "(top folder)"
        folders[top] = folders.get(top, 0) + 1
    lines += ["## Folders", ""] + [f"- {d}: {n} files" for d, n in sorted(folders.items(), key=lambda x: -x[1])[:40]]
    mains = [f for f in files if f.rsplit("/", 1)[-1].lower() in _MAIN_NAMES and f.count("/") <= 2]
    if mains:
        lines += ["", "## Main files (where a project usually starts)", ""] + [f"- {m}" for m in mains[:30]]
    defs: list[tuple[str, list[str]]] = []
    imports: dict[str, int] = {}
    for f in files:
        ext = Path(f).suffix.lower()
        if ext not in (".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".cs", ".java", ".kt", ".c", ".cpp", ".h",
                       ".hpp", ".php", ".rb", ".swift", ".dart"):
            continue
        text = ix.read_text(f) or ""
        names = _definitions(f, text)
        if names:
            defs.append((f, names))
        rx = _IMPORT.get(ext if ext not in (".tsx", ".jsx") else ".ts")
        if rx is not None:
            for m in rx.finditer(text[:200_000]):
                name = next((g for g in m.groups() if g), "")
                if name:
                    imports[name.split(".")[0] if ext == ".py" else name] = imports.get(name, 0) + 1
    defs.sort(key=lambda x: -len(x[1]))
    if defs:
        lines += ["", "## What the biggest files define", ""]
        for f, names in defs[:MAP_TOP_FILES]:
            shown = ", ".join(names[:25]) + (f", … ({len(names)} in all)" if len(names) > 25 else "")
            lines.append(f"- {f}: {shown}")
    try:
        central = R_RANK.central_code(ix, 25)
    except Exception:                                    # noqa: BLE001 - the map is still useful without it
        central = []
    if central:
        lines += ["", "## The code the rest of the project relies on most (ranked over its calls)", ""]
        lines += [f"- {n.path}: {n.qual} ({n.kind}, line {n.start})" for n in central]
    called = ix.most_called(30)
    if called:
        lines += ["", "## The project's functions called from the most places (use find_uses for who calls one)", "",
                  ", ".join(f"{n} ({c} call{'s' if c != 1 else ''} in {f} file{'s' if f != 1 else ''})"
                            for n, c, f in called)]
    if imports:
        top = sorted(imports.items(), key=lambda x: -x[1])[:40]
        lines += ["", "## What the code uses most (imports, includes)", "", ", ".join(f"{k} ({n})" for k, n in top)]
    return "\n".join(lines)


def _definitions(path: str, text: str) -> list[str]:
    if not path.endswith(".py"):
        names = R_SYNTAX.outline(path, text)
        if names:
            return names
    if path.endswith(".py"):
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            return []
        out = []
        for n in tree.body:
            if isinstance(n, ast.ClassDef):
                out.append(f"class {n.name}")
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append(n.name + "()")
        return out
    out = []
    for m in re.finditer(r"^\s*(?:export\s+)?(?:public\s+|pub\s+|static\s+|async\s+|abstract\s+|final\s+|internal\s+)*"
                         r"(class|struct|interface|enum|trait|func|fn|function|def|object|record|type)\s+"
                         r"([A-Za-z_]\w*)", text, re.MULTILINE):
        kind, name = m.group(1), m.group(2)
        out.append(f"{kind} {name}" if kind in ("class", "struct", "interface", "enum", "trait", "object", "record")
                   else name + "()")
    return out[:200]
