"""Gaday DevGuide's answers: a model installed in Ollama (never downloaded here; the person downloads models in
Ollama and models, models_panel.py) reads what DevGuide learnt about the
project with read-only tools (search, find a definition, grep, read lines of a file, list a folder, the project's
map and a program's facts) and answers with the files and lines it read. It cannot write, run anything or reach the
internet. Paths it names are checked against the project after the answer.

Grown from the owner-only Dev Guide (vendor/devguide/guide.py, tuned by its exams), for any project.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import rank
from .index import Passage, ProjectIndex, is_secret, wanted

log = logging.getLogger("gdg.guide")
# a model whose name contains one of these is picked first, in this order (only among the models installed)
PREFERRED = ("gemma4:26b", "qwen3-coder", "gpt-oss", "qwen3", "gemma4", "mimo", "devstral", "qwen2.5-coder",
             "deepseek-coder", "codestral", "llama3")
EMBED_PREFERENCE = ("bge-m3", "multilingual", "mxbai-embed-large", "nomic-embed-text", "embed")
NUM_CTX = 16384
MAX_ROUNDS = 6
TOOL_RESULT_CHARS = 6000          # one tool result in the conversation
ANSWER_ROOM = 3500               # tokens kept free for the answer (a quarter of a small context at most)
CHARS_PER_TOKEN = 3.0            # kept for older callers; the budget is counted in tokens (estimate_tokens)
TOKEN_SAFETY = 1.2               # the estimate runs low on code with symbols, tables and Korean
CONTEXT_RETRIES = 3              # "the prompt is longer than the context length": try again with less, this often
MAX_READ_LINES = 220
HISTORY_TURNS = 6
HISTORY_ANSWER_CHARS = 3000       # an earlier answer kept in the conversation is cut to this (memory)
READ_TOOLS = ("read_file", "find_symbol")
FIRST_IN_LAST_TRY = 3000         # 0.80.7: characters of the first search the last try sees
LAST_TRY_PREDICT = 1500          # 0.76: the last try writes the answer, it does not think at length
# 0.76 (exam 16): "the content of the files … was not provided": what it read had been shortened to make room
_NOT_PROVIDED = re.compile(r"(was|were|is|are) not (provided|included|shown|given|available)|"
                           r"(content|contents|text) of (the )?(files?|code)[^.]{0,80}(missing|not)|"
                           r"(cannot|can't|could not) (see|access) the (content|contents|files?|code)", re.IGNORECASE)
# 0.80.7 (exam of 16 Dec, 52 and 54): the last try named the right file and then said it "needs to read" it
_GAVE_UP = re.compile(r"\b(I )?(could not|couldn't|cannot|can't|was unable to|did not) (find|locate|see)\b|"
                      r"\b(I )?(would )?need to (read|examine|look at|see|check|open)\b|was only read for|"
                      r"\bnot (enough|sufficient) (information|detail)", re.IGNORECASE)
GAVE_UP_AT = 400                 # a giving-up sentence this early is the answer (later it is a note on one part)
FOLLOW_FILES = 2                 # files a "could not find" answer names, read for it (best part, at most FOLLOW_LINES)
FOLLOW_LINES = 160
LAST_TRY_RULE = ("Answer now from these lines; you cannot read more. Name the file, the function or class and the names "
                 "and numbers you see in them (a docstring or a docs page counts). Do not say you need to read more; if "
                 "a part of the question is not answered by these lines, say which part in one sentence.")

SYSTEM = """You are Gaday DevGuide. You have learnt one project for the user: a folder of code (or documents), or a
program (an .exe, with the files next to it). Your subject is that project: how it works, where things are, how to
use it, change it, build it or fix it. If a question is not about the project, answer briefly and say that you know
this project best.

How you work:
- What you learnt about the project is your source of truth. Before you answer, look: use search_project,
  find_symbol, find_uses (who calls something), grep, read_file, list_files, overview and, for a git
  repository, git_history (when, why and by whom something changed). Read the real lines before you explain code or say where to
  change something.
- Name exact places: the file path, the function or class, and line numbers (e.g. src/server/routes.ts,
  handleLogin, lines 40-62). Only name files, functions and settings you saw in a tool result.
- For a program (an .exe) you have what DevGuide read from its file: version information, what it is made with,
  the libraries it uses, the texts inside it (messages, options, addresses), and its folder's help, docs and settings
  files (paths starting with @program/ are those notes), and its documentation that DevGuide found on this PC (its
  manual, help file, readme, release notes: paths starting with @docs/). For a .NET program,
  @program/<name>/dotnet.md lists its namespaces, classes, methods and properties (names only, no code). You did not run it and have no source code:
  for how to use it, prefer what its documentation says and name the document; say what the notes only suggest,
  and never invent menus or options that are not in them.
- If you could not find something, say so plainly and say what you searched; never guess a file or function name.
- When asked how to do or change something, give numbered steps: which file(s), what to change (a short code
  snippet when it helps), what else must change with it, and how to check it.
- Be quick: most questions need one to three tool calls. Answer as soon as you have read the lines you need.
- Answer in the language of the question. Be clear and concrete; no filler.
- You cannot edit files, run commands or use the internet; the user makes the changes.
"""

TOOL_DEFS = [
    {"type": "function", "function": {
        "name": "search_project", "description": "Search the project's code and docs by words or meaning. Returns "
        "passages with their file, lines and the function/class or heading.",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "What to look for, in words or identifiers"},
            "where": {"type": "string", "enum": ["all", "code", "docs", "tests"], "description": "Limit the search"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "find_symbol", "description": "Find where a function, class, method or constant is defined "
        "(e.g. 'UserService.login', 'parse_args', 'MAX_RETRIES').",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "find_uses", "description": "Who calls a function or method, or creates a class: every call site "
        "with its file, line and the calling function, and where it is defined (e.g. 'Cart.total', 'parse_args').",
        "parameters": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}}},
    {"type": "function", "function": {
        "name": "git_history", "description": "The project's git history (when it is a git repository): the newest "
        "commits; or the commits that changed one file (path); or commits whose message mentions a word (text); or "
        "what one commit changed (commit, a hash from an earlier result). Use it for when, why and by whom "
        "something changed.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "A project file, e.g. src/cart.py"},
            "text": {"type": "string", "description": "A word to look for in the commit messages"},
            "commit": {"type": "string", "description": "A commit hash (at least 4 characters)"}}}}},
    {"type": "function", "function": {
        "name": "grep", "description": "Every line that contains this exact text (case-insensitive): who calls a "
        "function, where a setting or a string is used.",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"},
            "folder": {"type": "string", "description": "Optional folder to limit to, e.g. 'src/ui'"}},
            "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "read_file", "description": f"Read lines of a project file with line numbers (at most "
        f"{MAX_READ_LINES} lines per call).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Path from the project folder, e.g. src/main.py, or a note "
                     "such as @program/app.exe/overview.md"},
            "start": {"type": "integer"}, "end": {"type": "integer"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_files", "description": "List a folder of the project.",
        "parameters": {"type": "object", "properties": {"folder": {"type": "string"}}}}},
    {"type": "function", "function": {
        "name": "overview", "description": "The project's map (folders, main files, what the biggest files define, "
        "what the code imports) and, for a program, what DevGuide read from the .exe.",
        "parameters": {"type": "object", "properties": {}}}},
]


class GuideError(Exception):
    pass


# ------------------------------------------------------------------------------------------------ memory
MIN_CTX = 4096
_MEMORY = re.compile(r"out of memory|requires more (system )?memory|not enough memory|insufficient memory|"
                     r"unable to allocate|cudaMalloc|failed to allocate|memory exceeded|exceeds? (the )?(available|"
                     r"system) memory|model runner has unexpectedly stopped|llama runner process has terminated", re.IGNORECASE)


def estimate_tokens(text: str) -> int:
    """Tokens of a text without a tokenizer: about 3.5 characters per token for English and code, 1.3 for Korean,
    Chinese, Japanese, and 2.5 for Russian and other alphabets."""
    if not text:
        return 0
    ascii_n = cjk = 0
    for ch in text:
        o = ord(ch)
        if o < 128:
            ascii_n += 1
        elif 0x1100 <= o <= 0x11FF or 0x3000 <= o <= 0x9FFF or 0xAC00 <= o <= 0xD7AF or 0xF900 <= o <= 0xFAFF:
            cjk += 1
    other = len(text) - ascii_n - cjk
    return int(ascii_n / 3.5 + cjk / 1.3 + other / 2.5) + 4


def message_tokens(messages: list[dict]) -> int:
    return int(sum(estimate_tokens(m.get("content") or "") + (estimate_tokens(json.dumps(m["tool_calls"]))
                                                              if m.get("tool_calls") else 0) + 6
                   for m in messages) * TOKEN_SAFETY)


TOOLS_TOKENS = int(estimate_tokens(json.dumps(TOOL_DEFS)) * 1.4) + 200     # the tools' descriptions, as the model sees them


def answer_room(num_ctx: int) -> int:
    return max(768, min(ANSWER_ROOM, num_ctx // 4))


def prompt_budget(num_ctx: int, tools: bool) -> int:
    """Tokens the conversation may take: the context less the answer's room and, with tools, their descriptions."""
    return max(512, num_ctx - answer_room(num_ctx) - (TOOLS_TOKENS if tools else 0))


_CONTEXT = re.compile(r"longer than the context|context length|context size|context window|exceeds the context|"
                      r"input length|too many tokens", re.I)


def is_context_error(e: BaseException | str) -> bool:
    """Ollama: the prompt does not fit the context ("the prompt is longer than the context length …")."""
    return bool(_CONTEXT.search(str(e))) and not is_memory_error(e)


def model_context_limit(client, model: str) -> int:
    """The longest context the model was made for (``<architecture>.context_length``), or 0 when unknown."""
    try:
        info = client.show(model).model_info or {}
    except Exception:                                    # noqa: BLE001
        return 0
    arch = str(info.get("general.architecture", ""))
    for k, v in info.items():
        if k == f"{arch}.context_length" or (k.endswith(".context_length") and not arch):
            try:
                return int(v)
            except (TypeError, ValueError):
                return 0
    return 0


def is_memory_error(e: BaseException | str) -> bool:
    """Ollama could not fit the model with this context into the graphics card and memory."""
    return bool(_MEMORY.search(str(e)))


def context_for(model_bytes: int, vram_total: int | None, vram_free: int | None = None) -> int:
    """A context size (tokens) that leaves room for the model on this graphics card: the whole default when the model
    uses at most half of the card, less as it fills it, and the minimum when it does not fit at all (then it runs
    partly on the processor, where a long context costs the most)."""
    if not vram_total or not model_bytes:
        return NUM_CTX
    room = (vram_free if vram_free else vram_total * 0.9) - model_bytes * 1.1
    if room >= vram_total * 0.35:
        return NUM_CTX
    if room >= vram_total * 0.15:
        return 12288
    if room > 0:
        return 8192
    return MIN_CTX


# ------------------------------------------------------------------------------------------------ models
def _base(name: str) -> str:
    return name[:-7] if name.endswith(":latest") else name


class GuideModels:
    """What is installed right now (asked fresh every time; nothing is assumed from earlier)."""

    def __init__(self, client):
        self.client = client

    def installed(self) -> list[str]:
        return [m.name for m in self.client.list_models()]

    def has(self, name: str) -> bool:
        names = {_base(n) for n in self.installed()}
        return _base(name) in names

    def capabilities(self, name: str) -> list[str]:
        try:
            caps = self.client.show(name).capabilities
        except Exception:
            return []
        return list(caps or [])

    def embedding_model(self, names: list[str] | None = None) -> str:
        names = names if names is not None else self.installed()
        for key in EMBED_PREFERENCE:
            for n in names:
                if key in n.lower() and "embedding" in self.capabilities(n):
                    return n
        return ""

    def chat_models(self, names: list[str] | None = None) -> list[str]:
        names = names if names is not None else self.installed()
        out = []
        for n in names:
            caps = self.capabilities(n)
            if caps and "completion" not in caps:
                continue                                   # embedding-only models
            out.append(n)
        return out

    def default_model(self, names: list[str] | None = None) -> str:
        """The model to answer with: the first of PREFERRED that is installed and can use tools, else any installed
        chat model that can use tools, else any installed chat model. Never one that is not installed."""
        names = self.chat_models(names if names is not None else self.installed())
        if not names:
            return ""
        tools = [n for n in names if "tools" in self.capabilities(n)]
        for pool in (tools, names):
            for key in PREFERRED:
                for n in pool:
                    if key in n.lower():
                        return n
        return (tools or names)[0]

    def can_use_tools(self, name: str) -> bool:
        caps = self.capabilities(name)
        return not caps or "tools" in caps


# ------------------------------------------------------------------------------------------------ tools
@dataclass
class Source:
    path: str
    start: int
    end: int

    @property
    def label(self) -> str:
        return f"{self.path}:{self.start}-{self.end}" if self.end > self.start else f"{self.path}:{self.start}"


def best_window(lines: list[str], size: int, query: str) -> int:
    """Where in a long passage the question's words are densest (the first line of the window to show)."""
    from .index import query_terms, stem
    terms = [stem(t) for t in query_terms(query or "")]
    if not terms:
        return 0
    low = [ln.lower() for ln in lines]
    words = [" ".join(re.split(r"[^a-z0-9가-힣]+", ln.replace("_", " "))) for ln in low]
    score = [sum(1 for t in terms if t in ln or t in w) for ln, w in zip(low, words)]
    best, best_at, cur = -1, 0, sum(score[:size])
    for i in range(0, max(1, len(lines) - size + 1)):
        if i:
            cur += (score[i + size - 1] if i + size - 1 < len(score) else 0) - score[i - 1]
        if cur > best:
            best, best_at = cur, i
    return best_at if best > 0 else 0


_CONST_NAME = re.compile(r"\b([A-Z][A-Z0-9_]{2,})\b")
MAX_CONSTANTS = 8


def constants_used(lines: list[str], start: int, end: int) -> list[str]:
    """0.80.7 (exam of 16 Dec, 14): the constants (``RENDER_DPI``, ``MAX_FILES`` …) that lines start..end use but this
    file sets outside them, at module or class level, as "  31  RENDER_DPI = 300". A model that reads a function sees
    the values it depends on without a second read."""
    shown = "\n".join(lines[start - 1:end])
    names = list(dict.fromkeys(_CONST_NAME.findall(shown)))
    if not names:
        return []
    out = []
    for name in names:
        rx = re.compile(rf"^(?: {{0,4}})(?:(?:private |internal )?const val )?{name}\s*(?::[^=]+)?=(?!=)\s*(.+)$")
        for i, ln in enumerate(lines, 1):
            if start <= i <= end:
                continue
            m = rx.match(ln)
            if m:
                out.append(f"{i:>6}  {ln.strip()[:140]}")
                break
        if len(out) >= MAX_CONSTANTS:
            break
    return out


def _tokens(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9가-힣]+", text.lower().replace("_", " ")) if w]


def map_score(query: str, path: str, desc: str) -> float:
    """0.80.7 (exam of 16 Dec): how well a file-map entry fits a question. Each of the question's words counts once
    (common words like "the", "may" or "which" not at all), more in the path than in the description; only the
    description itself is read, not its "uses / used by" lines (they name other files)."""
    from .index import query_terms, stem
    terms = {stem(t) for t in query_terms(query)}
    if not terms:
        return 0.0
    in_path = _tokens(path)
    in_desc = _tokens(desc.split("\n")[0])
    score = 0.0
    for t in terms:
        if any(w.startswith(t) for w in in_path):
            score += 2.0
        elif any(w.startswith(t) for w in in_desc):
            score += 1.0
    q = query.strip().strip("`").replace("\\", "/").lower()
    if q and len(q) > 3 and q in path.lower():
        score += 5.0
    return score


def _numbered(lines: list[str], start: int) -> str:
    return "\n".join(f"{start + i:>5}  {ln}" for i, ln in enumerate(lines))


class GuideTools:
    """Read-only, inside the project folder, never a secret file."""

    def __init__(self, index: ProjectIndex, embed: Callable[[str], list[float] | None] | None = None,
                 embed_model: str = ""):
        self.ix = index
        self.root = index.root
        self.embed = embed
        self.embed_model = embed_model
        self.sources: list[Source] = []

    # -- safety --------------------------------------------------------------------------------
    def safe_path(self, path: str) -> tuple[Path, str]:
        p = (path or "").strip().strip("`'\"").replace("\\", "/")
        if p.startswith("./"):
            p = p[2:]
        if p.startswith("@"):                            # a note DevGuide wrote (a program's facts, the map)
            if self.ix.read_text(p) is None:
                raise GuideError(f"There is no note called {p}.")
            return self.root / ".gdg-note", p
        if p and (re.match(r"^[A-Za-z]:", p) or p.startswith("/")):
            try:                                         # an absolute path inside the project is fine
                p = Path(p).resolve().relative_to(self.root).as_posix()
            except ValueError:
                raise GuideError("That path is outside the project folder.")
        if not p:
            raise GuideError("Give a path inside the project folder, like src/main.py.")
        full = (self.root / p).resolve()
        try:
            rel = full.relative_to(self.root).as_posix()
        except ValueError:
            raise GuideError("That path is outside the project folder.")
        if is_secret(rel):
            raise GuideError("That file holds secrets (keys, passwords or certificates) and is never read.")
        return full, rel

    def note(self, path: str, start: int, end: int) -> None:
        for s in self.sources:
            if s.path == path and s.start <= start and s.end >= end:
                return
        self.sources.append(Source(path, start, end))

    # -- tools ----------------------------------------------------------------------------------
    def run(self, name: str, args: dict) -> str:
        try:
            fn = getattr(self, "t_" + name, None)
            if fn is None:
                return f"There is no tool called {name}."
            return fn(**{k: v for k, v in (args or {}).items() if v is not None})
        except GuideError as e:
            return str(e)
        except TypeError as e:
            return f"Wrong arguments for {name}: {e}"

    def _qvec(self, q: str):
        if self.embed is None or not self.embed_model:
            return None
        try:
            return self.embed(q)
        except Exception:
            return None

    def passages_text(self, hits: list[Passage], max_lines: int = 45, query: str = "") -> str:
        out = []
        for p in hits:
            lines = p.text.split("\n")
            first = best_window(lines, max_lines, query) if len(lines) > max_lines else 0
            shown = lines[first:first + max_lines]
            s0 = p.start + first
            more = (f"\n      … (lines {p.start}-{p.end} in all: read_file to see the rest)"
                    if len(lines) > max_lines else "")
            out.append(f"### {p.path} lines {p.start}-{p.end} — {p.symbol}\n{_numbered(shown, s0)}{more}")
            self.note(p.path, s0, s0 + len(shown) - 1)
        return "\n\n".join(out) or "Nothing found."

    def t_search_project(self, query: str, where: str = "all") -> str:
        kinds = {"code": ("code", "other"), "docs": ("doc",), "tests": ("test",)}.get(where, ())
        hits = self.ix.search(query, 6, qvec=self._qvec(query), model=self.embed_model, kinds=kinds)
        self.last_hits = hits
        return self.passages_text(hits, 30, query)

    def t_find_symbol(self, name: str) -> str:
        hits = self.ix.find_symbol(name, 6)
        if not hits:
            return f"No definition named {name} was found."
        return self.passages_text(hits, 40)

    def t_find_uses(self, name: str) -> str:
        name = str(name).strip().strip("`").split("(")[0]
        if not self.ix.has_structure():
            return ("Calls are not known for this project (no source code DevGuide can parse); use grep "
                    f"for '{name}' instead.")
        defs = self.ix.definitions(name, 6)
        rows, total = self.ix.uses(name, 50)
        out = []
        if defs:
            out.append("Defined in: " + "; ".join(f"{d['path']} lines {d['start']}-{d['end']} ({d['kind']} {d['qual']})"
                                                  for d in defs))
        if not rows:
            out.append(f"No calls to {name} were found in the code DevGuide parsed (it may be called by name from "
                       "settings, other languages or outside the project; grep can check).")
            return "\n".join(out)
        out.append(f"Called from {total} place{'s' if total != 1 else ''}" + (f" (the first {len(rows)})" if total > len(rows)
                                                                             else "") + ":")
        cache: dict[str, list[str]] = {}
        for n, (path, line, caller) in enumerate(rows):
            if path not in cache:
                cache[path] = (self.ix.read_text(path) or "").split("\n")
            code = cache[path][line - 1].strip()[:160] if 0 < line <= len(cache[path]) else ""
            out.append(f"- {path}:{line}" + (f" in {caller}" if caller else " (top level)") + (f": {code}" if code else ""))
            if n < 5:
                self.note(path, line, line)
        return "\n".join(out)

    def t_git_history(self, path: str = "", text: str = "", commit: str = "") -> str:
        from .history import GitHistory, format_commits
        h = GitHistory.open(self.root)
        if h is None:
            return "This project is not a git repository (or its history cannot be read), so there is no history."
        try:
            if commit:
                c = h.commit(str(commit))
                if c is None:
                    return f"No commit starting with {commit} was found among the newest commits."
                files = ", ".join(c["files"][:40])
                return (f"Commit {c['sha']} on {c['date']} by {c['author']}\n\n{c['message']}\n\nFiles: {files}\n\n"
                        f"Changes:\n{c['diff']}")
            if path:
                _full, rel = self.safe_path(path)
                found = h.for_file(rel)
                return (f"Commits that changed {rel} (newest first):\n" + format_commits(found, with_files=False)
                        if found else f"No commit among the newest ones changed {rel}.")
            if text:
                found = h.search(str(text))
                return (f"Commits whose message mentions “{text}”:\n" + format_commits(found)
                        if found else f"No commit message among the newest ones mentions “{text}”.")
            return f"Branch {h.branch() or '?'}; the newest commits:\n" + format_commits(h.recent(15))
        finally:
            h.close()

    def t_grep(self, text: str, folder: str = "") -> str:
        prefix = ""
        if folder:
            _full, prefix = self.safe_path(folder)
            prefix = prefix.rstrip("/") + "/"
        hits = self.ix.grep(text, limit=40, path_prefix=prefix)
        if not hits:
            return f"No line contains '{text}'."
        return "\n".join(f"{p}:{n}: {t}" for p, n, t in hits) + ("\n(first 40 lines only)" if len(hits) >= 40 else "")

    def t_read_file(self, path: str, start: int = 1, end: int | None = None) -> str:
        full, rel = self.safe_path(path)
        if not rel.startswith("@") and not full.is_file():
            near = [f for f in self.ix.known_files() if f.endswith("/" + rel.rsplit("/", 1)[-1])][:5]
            return f"{rel} does not exist." + (f" Files with that name: {', '.join(near)}" if near else "")
        if not wanted(rel):
            return f"{rel} is not a text file DevGuide reads (a program, picture or other binary file)."
        text = self.ix.read_text(rel)
        if text is None:
            return f"{rel} could not be read."
        lines = text.replace("\r\n", "\n").split("\n")
        start = max(1, int(start or 1))
        end = int(end) if end else start + MAX_READ_LINES - 1
        end = min(len(lines), end, start + MAX_READ_LINES - 1)
        if start > len(lines):
            return f"{rel} has only {len(lines)} lines."
        self.note(rel, start, end)
        tail = f"\n(the file has {len(lines)} lines)" if end < len(lines) else ""
        consts = constants_used(lines, start, end)
        if consts:                                   # 0.80.7 (exam 14): RENDER_DPI used at line 295, set at line 31
            tail += "\nSet elsewhere in this file, used in these lines:\n" + "\n".join(consts)
        return f"{rel} lines {start}-{end}:\n{_numbered(lines[start - 1:end], start)}{tail}"

    def t_overview(self) -> str:
        parts = []
        for rel in self.ix.known_files():
            if rel.startswith("@map/") or (rel.startswith("@program/") and rel.endswith(("/overview.md", "related.md"))):
                parts.append(f"### {rel}\n{(self.ix.read_text(rel) or '')[:4500]}")
        return "\n\n".join(parts) or "There is no overview yet; learn the project again."

    def t_list_files(self, folder: str = "") -> str:
        if folder.strip(" ./"):
            full, rel = self.safe_path(folder)
        else:
            full, rel = self.root, ""
        if not full.is_dir():
            return f"{rel} is not a folder."
        prefix = (rel.rstrip("/") + "/") if rel else ""
        files = [f for f in self.ix.known_files() if f.startswith(prefix) and not f.startswith("@")]
        subdirs = sorted({f[len(prefix):].split("/")[0] for f in files if "/" in f[len(prefix):]})
        here = [f for f in files if "/" not in f[len(prefix):]]
        out = [f"{prefix or '(project folder)'}"]
        out += [f"  {d}/" for d in subdirs]
        for f in here:
            out.append(f"  {f[len(prefix):]}")
        if not prefix:
            notes = [f for f in self.ix.known_files() if f.startswith("@")]
            if notes:
                out.append("Notes DevGuide wrote (read them with read_file): " + ", ".join(notes))
        return "\n".join(out[:200])


# ------------------------------------------------------------------------------------------------ answering
@dataclass
class Event:
    kind: str                 # status | tool | delta | reset | done | error
    text: str = ""
    sources: list[Source] = field(default_factory=list)


_PATH_RX = re.compile(r"(?<![\w/.:@-])((?:[\w.-]+/)+[\w.-]+\.[A-Za-z]\w{0,5})(?![\w/])")


_FILE_EXT = {"py", "kt", "kts", "md", "bat", "ps1", "json", "txt", "toml", "iss", "js", "sh", "yml", "yaml", "xml",
             "html", "css", "csv", "cfg", "ini", "spec", "png", "exe", "zip", "apk"}


def _is_known(p: str, known: set[str]) -> bool:
    return p in known or any(k.endswith("/" + p) for k in known)


def unknown_paths(answer: str, known: set[str], root: Path | None = None, made_by_code=None) -> list[str]:
    """Paths named in an answer that are not in the project (a misnamed file). Files the index skips on purpose
    (the built translation tables, for example) count as known when they are on disk. A file the project's own code
    writes (``made_by_code(name)``: the offline kit's INSTALL.bat, tools/i18n/missing.json) and a file with a function
    after it ("ui/AppModel.pairPc" for AppModel.kt's pairPc) are not flagged either."""
    bad = []
    for m in _PATH_RX.finditer(answer):
        p = m.group(1).rstrip(".,:;)`'\"")
        p = re.sub(r":\d+(-\d+)?$", "", p)
        if _is_known(p, known) or p in bad:
            continue
        if root is not None and ".." not in p and (root / p).is_file():
            continue
        stem, _, member = p.rpartition(".")
        if stem and member.isidentifier() and member.lower() not in _FILE_EXT and any(
                k.rsplit(".", 1)[0] == stem or k.rsplit(".", 1)[0].endswith("/" + stem) for k in known):
            continue                                     # "path/File.member": a function or field of a real file
        name = p.rsplit("/", 1)[-1]
        if made_by_code is not None and "." in name and len(name) >= 5 and made_by_code(name):
            continue                                     # the project's code writes this file when it runs
        before = answer[max(0, m.start() - 80):m.start()].lower()
        if re.search(r"\b(new|create|creating|add a|make a|would need)\b", before):
            continue                                     # a file the answer proposes to make
        bad.append(p)
    return bad


def _names_in(parts: list[str]) -> set[str]:
    """Identifiers defined in lines that were read (``class X``, ``def y``, ``CONST =``): a second answer that names
    one of them found something, even if it also says a part is missing."""
    out: set[str] = set()
    for t in parts:
        out |= set(re.findall(r"\b(?:class|def|fun)\s+([A-Za-z_]\w{2,})", t))
        out |= set(re.findall(r"^\s*\d*\s*([A-Z][A-Z0-9_]{2,})\s*=", t, re.MULTILINE))
    return out


def _size(messages: list[dict]) -> int:
    return sum(len(m.get("content") or "") + len(json.dumps(m.get("tool_calls") or [])) for m in messages)


_FIRST = "What a first search of the project found"
_LINKED = "\n\nThe code most connected to this question"
_MAP = "\n\nThe start of the project's map:\n"


def _cut_to(text: str, tokens: int, note: str) -> str:
    """The start of ``text`` that takes about ``tokens`` tokens."""
    if estimate_tokens(text) <= tokens:
        return text
    lo, hi = 0, len(text)
    while lo < hi:                                       # the longest start that fits (estimate grows with length)
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid]) <= tokens:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + note


def fit(messages: list[dict], budget_tokens: int, keep_last: int = 0) -> int:
    """Shorten the conversation until it fits ``budget_tokens``, least needed first: the oldest tool results
    (searches before the files it read), the ranking hints and the map in the first message, the oldest earlier
    questions and answers, the first search itself, and at last the newest messages. The system message and the
    question always stay. Returns how many messages were changed."""
    n = 0
    over = lambda: message_tokens(messages) > budget_tokens          # noqa: E731
    cut = len(messages) - keep_last
    # 0.76: searches go first, the files it read last (the answer comes from what it read; shortening those made the
    # model say their content "was not provided")
    for reads in (False, True):
        for i in range(cut):
            if not over():
                return n
            m = messages[i]
            if m.get("role") == "tool" and not m.get("_short") and (m.get("tool_name") in READ_TOOLS) == reads:
                m["content"] = m["content"][:500] + "\n… (shortened to keep room; read it again if you need it)"
                m["_short"] = True
                n += 1
    first = next((m for m in messages if m.get("role") == "user" and _FIRST in (m.get("content") or "")), None)
    if first is not None and over():
        c = first["content"]
        if _LINKED in c:                                  # the ranking hints
            head, rest = c.split(_LINKED, 1)
            c = head + (_MAP + rest.split(_MAP, 1)[1] if _MAP in rest else "")
        if over_with(messages, first, c, budget_tokens) and _MAP in c:    # the map
            head, mp = c.split(_MAP, 1)
            c = head + _MAP + mp[:600] + "\n…"
        first["content"] = c
        n += 1
    while over():                                        # the oldest earlier question and answer
        idx = next((i for i in range(1, len(messages) - 1) if messages[i].get("_history")), None)
        if idx is None:
            break
        del messages[idx:idx + 2]
        n += 1
    if first is not None and over() and not first.get("_short"):
        question = first["content"].split("\n---\n")[0]
        first["content"] = question + "\n---\n(the first search was shortened; use the tools)"
        first["_short"] = True
        n += 1
    if over():                                           # still too long: the newest messages too, then the question
        for m in messages[1:][::-1]:
            if not over():
                break
            if m.get("role") in ("tool", "assistant") and len(m.get("content") or "") > 300:
                m["content"] = _cut_to(m["content"], 150, "\n… (shortened to keep room)")
                m["_short"] = True
                n += 1
        if over():
            room = budget_tokens - message_tokens([m for m in messages if m is not first])
            for m in messages[1:]:
                if m.get("role") == "user":
                    m["content"] = _cut_to(m.get("content") or "", max(200, int(room / TOKEN_SAFETY) - 20),
                                           "\n… (shortened to fit the model's context)")
                    n += 1
                    break
    return n


def over_with(messages: list[dict], target: dict, content: str, budget_tokens: int) -> bool:
    old = target["content"]
    target["content"] = content
    try:
        return message_tokens(messages) > budget_tokens
    finally:
        target["content"] = old


def _wire(messages: list[dict]) -> list[dict]:
    return [{k: v for k, v in m.items() if not k.startswith("_")} for m in messages]


class Guide:
    def __init__(self, client, index: ProjectIndex, model: str, *, embed_model: str = "", use_tools: bool = True,
                 num_ctx: int = NUM_CTX, project=None, history: list[tuple[str, str]] | None = None):
        self.client = client
        self.project = project
        self.ix = index
        self.model = model
        self.embed_model = embed_model
        self.use_tools = use_tools
        self.num_ctx = num_ctx
        self.history: list[tuple[str, str]] = list(history or [])
        self._limit: int | None = None                   # the model's own longest context (asked once)

    def usable_context(self, num_ctx: int) -> int:
        """``num_ctx``, but never more than the model was made for (a model made for 8,192 tokens gets no more,
        whatever is asked; the prompt was then cut for a context it did not have)."""
        if self._limit is None:
            self._limit = model_context_limit(self.client, self.model)
        return min(num_ctx, self._limit) if self._limit and self._limit >= MIN_CTX // 2 else num_ctx

    def _embed(self, text: str):
        return self.client.embed(self.embed_model, [text])[0]

    def project_facts(self) -> str:
        p = self.project
        langs = ", ".join(f"{e} ({n})" for e, n in self.ix.languages()[:6])
        if p is not None and p.kind == "program":
            s = p.summary or {}
            made = ", ".join(s.get("made_with") or []) or "not clear"
            return (f"\nThe project is the program {p.name} ({Path(p.path).name}"
                    + (f", version {s['version']}" if s.get("version") else "")
                    + (f", by {s['company']}" if s.get("company") else "")
                    + f"), made with: {made}. Its folder is {self.ix.root}; {self.ix.file_count()} files and notes were "
                    f"learnt ({langs}). Paths are given from that folder; @program/… are DevGuide's notes about it, and "
                    f"@docs/… are its documentation found on this PC ({s.get('docs', 0)} documents; "
                    "@program/related.md lists them, with its install record, links and settings files). For how "
                    "to use it, its options and settings, look in @docs first.")
        name = p.name if p is not None else self.ix.root.name
        git = (" It is a git repository: @git/recent.md lists the newest commits, git_history tells more."
               if self.ix.read_text("@git/recent.md") else "")
        return (f"\nThe project is {name}, the folder {self.ix.root} ({self.ix.file_count()} files learnt: {langs}). "
                "Paths are given from that folder." + git)

    def ask(self, question: str, cancel: threading.Event | None = None) -> Iterator[Event]:
        tools = GuideTools(self.ix, self._embed if self.embed_model else None, self.embed_model)
        yield Event("status", "Searching the project…")
        first = tools.t_search_project(question)
        omap = (self.ix.read_text("@map/project-map.md") or "")[:2500]
        try:
            related = rank.relevant_code(self.ix, question, getattr(tools, "last_hits", ()))
        except Exception:                            # noqa: BLE001 - the ranking only adds hints
            log.exception("ranking the code failed")
            related = ""
        linked = (f"\n\nThe code most connected to this question in the project's call graph (signatures only; "
                  f"read_file for the bodies, find_uses for callers):\n{related}") if related else ""
        context = (f"{question}\n\n---\nWhat a first search of the project found (it may be incomplete; look further "
                   f"with the tools before you answer):\n\n{first}{linked}\n\nThe start of the project's map:\n{omap}")
        if not self.use_tools:
            more = self.ix.search(question, 12, qvec=tools._qvec(question), model=self.embed_model)
            context = (f"{question}\n\n---\nPassages of the project for this question (you have no tools; answer "
                       f"only from these, and say what is missing):\n\n{tools.passages_text(more, 60)}{linked}\n\n"
                       f"The start of the project's map:\n{omap}")
        messages = [{"role": "system", "content": SYSTEM + self.project_facts()}]
        for q, a in self.history[-HISTORY_TURNS:]:
            if len(a) > HISTORY_ANSWER_CHARS:
                a = a[:HISTORY_ANSWER_CHARS] + " …"
            messages += [{"role": "user", "content": q[:2000], "_history": True},
                         {"role": "assistant", "content": a, "_history": True}]
        messages.append({"role": "user", "content": context})
        self.num_ctx = self.usable_context(self.num_ctx)
        options = {"num_ctx": self.num_ctx, "temperature": 0.2}
        cap: list[int] = []                              # after "the prompt is longer than the context": at most this
        budget = lambda tools: min([prompt_budget(self.num_ctx, tools)] + cap)       # noqa: E731
        answer = ""
        seen_calls: set[str] = set()
        for rnd in range(MAX_ROUNDS + 1):
            last = rnd == MAX_ROUNDS or not self.use_tools
            if rnd == MAX_ROUNDS:
                if any(m.get("_short") for m in messages):
                    # 0.75 (exam 38): what it read was shortened to make room, and the model then said the files'
                    # content "was not provided": the last try re-reads them in a fresh, small conversation instead
                    break
                messages.append({"role": "user", "content": "Answer now with what you found."})
            fit(messages, budget(not last), keep_last=2)
            content, calls = "", []
            yield Event("status", "Thinking…" if rnd == 0 else "Reading what it found…")
            tries = 0
            while True:
                try:
                    for ch in self.client.chat_stream(self.model, _wire(messages), options=options, keep_alive="30m",
                                                      tools=None if last else TOOL_DEFS, cancel=cancel):
                        if ch.content:
                            content += ch.content
                            yield Event("delta", ch.content)
                        if ch.tool_calls:
                            calls += ch.tool_calls
                    break
                except Exception as e:
                    if content:
                        raise
                    if is_context_error(e) and tries < CONTEXT_RETRIES:
                        # the conversation does not fit the context the model has: the same step with less of it
                        tries += 1
                        cap[:] = [int(message_tokens(messages) * 0.65)]     # less than what Ollama refused
                        fit(messages, budget(not last), keep_last=2)
                        log.info("prompt too long for %d tokens: trying again with %d", self.num_ctx, budget(not last))
                        yield Event("status", "The question and what was found did not fit the model's context; "
                                              "trying again with less…")
                        continue
                    if not is_memory_error(e) or self.num_ctx <= MIN_CTX:
                        raise
                    # not enough memory for this model with this much text: the same step again with less
                    self.num_ctx = max(MIN_CTX, self.num_ctx // 2)
                    options = dict(options, num_ctx=self.num_ctx)
                    fit(messages, budget(not last), keep_last=2)
                    log.info("out of memory: trying again with a context of %d tokens", self.num_ctx)
                    yield Event("status", f"Not enough memory for {self.model} with this much text; trying again "
                                          f"with less ({self.num_ctx} tokens)…")
            if not calls:
                answer = content.strip()
                if _NOT_PROVIDED.search(answer) and any(m.get("_short") for m in messages):
                    answer = ""                      # 0.76: the last try reads those files again
                break
            if content:
                yield Event("reset")
            messages.append({"role": "assistant", "content": content, "tool_calls": calls})
            for c in calls:
                fn = c.get("function") or {}
                name = fn.get("name", "")
                args = fn.get("arguments") or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = {}
                key = name + json.dumps(args, sort_keys=True)
                yield Event("tool", describe_call(name, args))
                if key in seen_calls:
                    result = "You already did exactly this above; use that result (or answer now)."
                else:
                    seen_calls.add(key)
                    result = tools.run(name, args)
                    if len(result) > TOOL_RESULT_CHARS:
                        result = result[:TOOL_RESULT_CHARS] + "\n… (cut; read_file a smaller range for the rest)"
                messages.append({"role": "tool", "tool_name": name, "content": result, "_call": (name, args)})
        if not answer:                               # out of room or rounds: one short try with what was read
            yield Event("reset")
            yield Event("status", "Writing the answer from what it read…")
            answer = yield from self._last_try(question, messages, tools, options, cancel, first=first)
        gave_up = _GAVE_UP.search(answer or "")
        if gave_up and self.use_tools and (gave_up.start() < GAVE_UP_AT or len(answer) < 900):
            # 0.80.7: it gave up while naming the right file (exam 52, 54): read the part of those files that fits
            # the question, and write once more from that
            better = yield from self._read_named(question, answer, first, tools, options, cancel)
            if better:
                answer = better
        if not answer:
            read = ", ".join(s.label for s in tools.sources[:10])
            answer = ("I could not finish an answer. Try asking again, more narrowly."
                      + (f" I had read: {read}." if read else ""))
        known = set(self.ix.known_files())
        # a program's documentation found outside its folder (@docs/docs/commands.html.md) is named by its own path
        known |= {k[len("@docs/"):-len(".md")] for k in known if k.startswith("@docs/") and k.endswith(".md")}
        bad = unknown_paths(answer, known, self.ix.root, self.ix.made_by_code)
        if bad:
            note = ("\n\n> Check: these are not files of the project (fine if the answer means to create them; "
                    "otherwise the model may have misnamed them): "
                    + ", ".join(f"`{b}`" for b in bad))
            answer += note
            yield Event("delta", note)
        self.history.append((question, answer))
        yield Event("done", answer, list(tools.sources))

    def _last_try(self, question, messages, tools, options, cancel, first: str = ""):
        """A fresh, small conversation: the question, the first search and the newest tool results, no tools."""
        results = self._newest_results(messages, tools)
        read = ", ".join(s.label for s in tools.sources[:15])
        # 0.80.7 (exam 52): the first search often held the answer, and the last try did not see it
        top = f"What the first search found:\n\n{first[:FIRST_IN_LAST_TRY]}\n\n" if first else ""
        body = (f"{question}\n\n---\nYou looked in: {read}\n\n{top}The last things you read:\n\n"
                + "\n\n".join(r[:3500] for r in results)
                + "\n\n" + LAST_TRY_RULE)
        small = [{"role": "system", "content": SYSTEM + self.project_facts()}, {"role": "user", "content": body}]
        text = yield from self._write(small, options, cancel)
        if not text.strip() and results:
            # 0.76 (exam 43, 46: "I could not finish an answer" right after reading the right file): once more, smaller
            body = (f"{question}\n\n---\nWhat you read:\n\n" + "\n\n".join(r[:2500] for r in results[-2:])
                    + "\n\nAnswer from this in a few sentences, naming the file and the names you saw.")
            small[-1] = {"role": "user", "content": body}
            text = yield from self._write(small, options, cancel)
        return text.strip()

    def _read_named(self, question, answer, first, tools, options, cancel):
        """The project files a giving-up answer names (at most FOLLOW_FILES), each read where the question's words are
        densest, then one answer from those lines and the first search. Returns "" when there is nothing to read or
        the new answer gives up too."""
        known = set(self.ix.known_files())
        files: list[str] = []
        for m in _PATH_RX.finditer(answer):
            p = re.sub(r":\d+(-\d+)?$", "", m.group(1).rstrip(".,:;)`'\""))
            if p in known and p not in files and wanted(p) and not is_secret(p) and not p.startswith("@"):
                files.append(p)
        if not files:
            return ""
        parts = []
        for f in files[:FOLLOW_FILES]:
            try:
                lines = (self.ix.root / f).read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").split("\n")
            except OSError:
                continue
            at = best_window(lines, FOLLOW_LINES, question) if len(lines) > FOLLOW_LINES else 0
            yield Event("tool", describe_call("read_file", {"path": f, "start": at + 1, "end": at + FOLLOW_LINES}))
            parts.append(tools.run("read_file", {"path": f, "start": at + 1, "end": at + FOLLOW_LINES})[:7000])
        if not parts:
            return ""
        top = f"What the first search found:\n\n{first[:FIRST_IN_LAST_TRY]}\n\n" if first else ""
        body = (f"{question}\n\n---\n{top}The files your answer named, read now:\n\n" + "\n\n".join(parts)
                + "\n\n" + LAST_TRY_RULE)
        yield Event("reset")
        yield Event("status", "Reading the files it named…")
        small = [{"role": "system", "content": SYSTEM + self.project_facts()}, {"role": "user", "content": body}]
        text = (yield from self._write(small, options, cancel)).strip()
        if not text or _GAVE_UP.search(text) and not any(n in text for n in _names_in(parts)):
            return ""
        return text

    def _write(self, messages, options, cancel):
        """The answer without tools and without long thinking (a model that cannot turn thinking off just answers).
        The conversation is first fitted to the model's context, and shortened again if Ollama says it is too long."""
        opts = dict(options, num_predict=LAST_TRY_PREDICT)
        messages = [dict(m) for m in messages]
        fit(messages, prompt_budget(int(opts.get("num_ctx", self.num_ctx)), False))
        text = ""
        think: bool | None = False
        for attempt in range(CONTEXT_RETRIES + 2):
            try:
                kw = {"think": think} if think is not None else {}
                for ch in self.client.chat_stream(self.model, _wire(messages), options=opts, keep_alive="30m",
                                                  cancel=cancel, **kw):
                    if ch.content:
                        text += ch.content
                        yield Event("delta", ch.content)
                return text
            except Exception as e:
                if text or getattr(cancel, "is_set", lambda: False)() or attempt == CONTEXT_RETRIES + 1:
                    raise
                if is_context_error(e):                   # less than what Ollama refused
                    fit(messages, int(message_tokens(messages) * 0.65))
                    continue
                if is_memory_error(e):                    # less text, so the model fits
                    self.num_ctx = max(MIN_CTX, int(opts.get("num_ctx", NUM_CTX)) // 2)
                    opts = dict(opts, num_ctx=self.num_ctx)
                    fit(messages, min(prompt_budget(self.num_ctx, False), message_tokens(messages)))
                    continue
                if think is False:
                    log.info("dev guide: the last try without thinking failed (%s); trying with the model's default", e)
                    think = None
                    continue
                raise
        return text

    @staticmethod
    def _newest_results(messages, tools, n: int = 4) -> list[str]:
        """0.75: the newest tool results, files read first; one shortened to make room is read again (it was the
        answer's source, and "the content was not provided" came from its 500-character stub)."""
        done = [m for m in messages if m.get("role") == "tool" and not str(m.get("content", "")).startswith("You already did")]
        reads = [m for m in done if m.get("tool_name") in READ_TOOLS]
        pick = (reads[-n:] + [m for m in done if m not in reads][-max(0, n - len(reads[-n:])):]) if done else []
        pick = sorted(pick, key=lambda m: messages.index(m))[-n:]
        out = []
        for m in pick:
            text = m.get("content") or ""
            if m.get("_short") and m.get("_call"):
                try:
                    text = tools.run(*m["_call"])
                except Exception:
                    pass
            out.append(text)
        return out

    def reset(self) -> None:
        self.history.clear()


def describe_call(name: str, args: dict) -> str:
    if name == "read_file":
        if args.get("end"):
            return f"Reading {args.get('path', '')} {args.get('start', 1)}–{args['end']}"
        return f"Reading {args.get('path', '')}"
    if name == "search_project":
        return f"Searching: {args.get('query', '')}"
    if name == "find_symbol":
        return f"Finding {args.get('name', '')}"
    if name == "git_history":
        if args.get("commit"):
            return f"Reading commit {args['commit']}"
        if args.get("path"):
            return f"Reading the history of {args['path']}"
        return "Reading the git history" + (f" for “{args['text']}”" if args.get("text") else "")
    if name == "find_uses":
        return f"Finding who calls {args.get('name', '')}"
    if name == "grep":
        return f"Looking for “{args.get('text', '')}”" + (f" in {args['folder']}" if args.get("folder") else "")
    if name == "list_files":
        return f"Listing {args.get('folder') or 'the project folder'}"
    if name == "overview":
        return "Reading the project's map"
    return name
