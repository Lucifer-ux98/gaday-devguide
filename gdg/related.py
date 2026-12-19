"""The documentation of a program, found on this PC: when the user picks an .exe, DevGuide also looks for what was
written about it and learns that too.

Where it looks (read only; nothing is run but Windows' own help decompiler for .chm files, and nothing is downloaded):
- the program's folder and its install folder (the .exe often sits in bin\\, x64\\ or a version folder below it):
  manuals, help files, readmes, release notes, man pages, and any file in a doc/docs/help/manual folder;
- files named like the program next to it (tool.chm, tool.pdf, tool.txt for tool.exe);
- Windows' list of installed programs (the Uninstall keys): publisher, version, help and support links, its readme;
- the Start menu folder of the program: shortcuts to manuals and help (their targets are read), web links (listed, not
  opened);
- the program's folders in ProgramData, AppData\\Roaming and AppData\\Local: documentation there is read; settings
  files are only listed by name (they can hold the user's own data and secrets, so their content is never read).

Formats: PDF and Word (.docx) with Gaday's document reader, compiled help (.chm), RTF, HTML, Markdown, text, man
pages. Each document becomes a virtual note ``@docs/…`` in the project; ``@program/related.md`` says what was found
where.
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from .index import SKIP_DIRS, is_secret

DOC_EXT = {".pdf", ".chm", ".docx", ".rtf", ".html", ".htm", ".md", ".markdown", ".txt", ".rst", ".adoc", ".man",
           ".1", ".2", ".3", ".4", ".5", ".6", ".7", ".8", ".9"}
DOC_WORDS = ("readme", "read me", "read_me", "manual", "guide", "help", "doc", "handbook", "changelog", "changes",
             "history", "release", "whatsnew", "whats_new", "what's new", "news", "faq", "tutorial", "usage",
             "getting", "quickstart", "quick start", "reference", "install", "howto", "how-to", "instructions",
             "commands", "options", "user", "license", "licence", "eula")
DOC_DIRS = {"doc", "docs", "documentation", "help", "manual", "manuals", "man", "guide", "guides", "html", "readme",
            "handbook", "reference", "userguide", "user guide", "info"}
SETTINGS_EXT = {".ini", ".cfg", ".conf", ".config", ".json", ".xml", ".yaml", ".yml", ".toml", ".reg", ".db",
                ".sqlite", ".dat", ".settings", ".properties"}
# folders under which the .exe's own folder is not the program's whole install (go up to the install folder)
_SUBFOLDERS = {"bin", "bin32", "bin64", "x64", "x86", "win32", "win64", "amd64", "arm64", "release", "app", "lib",
               "program", "programs", "current", "executables", "exe", "tools", "runtime", "core", "client"}
_VERSIONISH = re.compile(r"^(app-|v|version[-_ ]?)?\d+(\.\d+){1,3}([-_.][\w.]+)?$", re.IGNORECASE)
MAX_DOCS = 60
MAX_DOC_BYTES = 80 * 1024 * 1024           # a bigger file is listed, not read
MAX_DOC_CHARS = 400_000                    # one document's text in the project
MAX_TOTAL_CHARS = 8_000_000
MAX_WALK_FILES = 20_000
WALK_DEPTH = 5
CHM_TIMEOUT = 90


@dataclass
class Found:
    path: Path
    where: str              # "install folder", "next to the program", "Start menu", "ProgramData", …
    why: str                # "a doc folder", "named like the program", "its readme (Windows' list of programs)", …


@dataclass
class Related:
    install_root: Path | None
    docs: list[Found]
    skipped: list[tuple[Path, str]]          # (file, why it was not read)
    links: list[tuple[str, str]]             # (what, address): help and support links, .url shortcuts (not opened)
    installed: dict                          # Windows' record of the installed program
    settings: list[tuple[str, Path]]         # (where, file): listed, never read
    data_dirs: list[tuple[str, Path]]


# ------------------------------------------------------------------------------------------------------- matching
def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def names_for(exe: Path, version: dict) -> list[str]:
    """Normalised names the program goes by (its file name, product name, description, original file name)."""
    out = []
    for s in (exe.stem, version.get("ProductName", ""), version.get("FileDescription", ""),
              Path(version.get("OriginalFilename", "") or "x").stem, version.get("InternalName", "")):
        n = norm(s)
        if len(n) >= 3 and n not in out and n not in {"setup", "app", "main", "program", "launcher", "client"}:
            out.append(n)
    return out


def matches(folder_name: str, names: list[str]) -> bool:
    f = norm(folder_name)
    if len(f) < 3:
        return False
    for n in names:
        if f == n or (len(n) >= 4 and (f.startswith(n) or n.startswith(f) and len(f) >= 5)):
            return True
    return False


def looks_like_doc(rel: str) -> bool:
    low = rel.replace("\\", "/").lower()
    name = low.rsplit("/", 1)[-1]
    if Path(name).suffix not in DOC_EXT and name not in ("readme", "changelog", "license", "news", "history"):
        return False
    parts = low.split("/")[:-1]
    if any(p in DOC_DIRS for p in parts):
        return True
    return any(w in name for w in DOC_WORDS)


def _protected(p: Path) -> bool:
    """A folder too general to be one program's install folder."""
    s = str(p).rstrip("\\/").lower()
    if p.parent == p or len(p.parts) <= 1:
        return True
    env = [os.environ.get(k, "") for k in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData",
                                           "APPDATA", "LOCALAPPDATA", "USERPROFILE", "SystemRoot", "PUBLIC")]
    extra = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")] if os.environ.get("LOCALAPPDATA") else []
    home = str(Path.home())
    for e in env + extra + [home, "/usr", "/usr/local", "/opt", "/Applications"]:
        if e and s == e.rstrip("\\/").lower():
            return True
    return p.name.lower() in ("program files", "program files (x86)", "programs", "windows", "system32", "users",
                              "desktop", "downloads", "documents")


def install_root(exe: Path) -> Path:
    """The program's install folder: its own folder, or up to two folders higher when it sits in bin\\, x64\\, a
    version folder and so on (never a drive, Program Files, the user's home or a folder like them)."""
    folder = exe.parent
    for _ in range(2):
        if (folder.name.lower() in _SUBFOLDERS or _VERSIONISH.match(folder.name)) and not _protected(folder.parent):
            folder = folder.parent
        else:
            break
    return folder


# ------------------------------------------------------------------------------------------------------- finding
def _walk(root: Path, depth: int = WALK_DEPTH, limit: int = MAX_WALK_FILES):
    n = 0
    stack = [(root, 0)]
    while stack:
        d, lvl = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda e: e.name.lower())
        except OSError:
            continue
        for e in entries:
            try:
                if e.is_symlink():
                    continue
                if e.is_dir():
                    if lvl < depth and e.name.lower() not in SKIP_DIRS and not e.name.startswith("."):
                        stack.append((Path(e.path), lvl + 1))
                elif e.is_file():
                    n += 1
                    if n > limit:
                        return
                    yield Path(e.path)
            except OSError:
                continue


def _lnk_target(lnk: Path) -> str:
    """The local file a Windows shortcut (.lnk) points to (its LinkInfo's local base path), or ""."""
    try:
        b = lnk.read_bytes()[:65536]
        if len(b) < 0x4C or b[:4] != b"\x4c\x00\x00\x00":
            return ""
        flags = int.from_bytes(b[0x14:0x18], "little")
        off = 0x4C
        if flags & 0x01:                                   # HasLinkTargetIDList
            off += 2 + int.from_bytes(b[off:off + 2], "little")
        if not flags & 0x02:                               # HasLinkInfo
            return ""
        info = off
        size = int.from_bytes(b[info:info + 4], "little")
        head = int.from_bytes(b[info + 4:info + 8], "little")
        lflags = int.from_bytes(b[info + 8:info + 12], "little")
        if not lflags & 0x01:
            return ""
        if head >= 0x24:                                   # a Unicode local base path
            uoff = int.from_bytes(b[info + 0x1C:info + 0x20], "little")
            if uoff:
                raw = b[info + uoff:info + size]
                end = next((i for i in range(0, len(raw) - 1, 2) if raw[i:i + 2] == b"\0\0"), len(raw))
                return raw[:end].decode("utf-16-le", "replace")
        boff = int.from_bytes(b[info + 0x10:info + 0x14], "little")
        raw = b[info + boff:info + size]
        return raw.split(b"\0", 1)[0].decode("mbcs" if sys.platform == "win32" else "latin-1", "replace")
    except (OSError, ValueError, LookupError):
        return ""


def _url_of(path: Path) -> str:
    try:
        m = re.search(r"^URL=(.+)$", path.read_text(encoding="utf-8", errors="replace"), re.MULTILINE)
        return m.group(1).strip() if m else ""
    except OSError:
        return ""


def uninstall_records(exe: Path, names: list[str], root: Path) -> dict:
    """Windows' record of the installed program (read from the Uninstall keys; nothing is changed)."""
    if sys.platform != "win32":
        return {}
    try:
        import winreg
    except ImportError:
        return {}
    keys = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")]
    want = ("DisplayName", "DisplayVersion", "Publisher", "InstallLocation", "InstallDate", "HelpLink", "HelpTelephone",
            "URLInfoAbout", "URLUpdateInfo", "Readme", "Comments", "Contact", "DisplayIcon", "EstimatedSize")
    exe_s, root_s = str(exe).lower(), str(root).lower().rstrip("\\/")
    best, best_score = {}, 0
    for hive, path in keys:
        try:
            k = winreg.OpenKey(hive, path)
        except OSError:
            continue
        with k:
            i = 0
            while True:
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                i += 1
                try:
                    with winreg.OpenKey(k, sub) as s:
                        rec = {}
                        for name in want:
                            try:
                                rec[name] = str(winreg.QueryValueEx(s, name)[0])
                            except OSError:
                                pass
                except OSError:
                    continue
                loc = rec.get("InstallLocation", "").strip('" ').lower().rstrip("\\/")
                icon = rec.get("DisplayIcon", "").split(",")[0].strip('" ').lower()
                score = 0
                if icon and icon == exe_s:
                    score = 3
                elif loc and (exe_s.startswith(loc + "\\") or exe_s.startswith(loc + "/") or loc == root_s):
                    score = 2
                elif matches(rec.get("DisplayName", ""), names):
                    score = 1
                if score > best_score:
                    best, best_score = rec, score
    return best


def find_related(exe: Path, version: dict | None = None, progress: Callable[[str], None] | None = None) -> Related:
    exe = Path(exe).resolve()
    version = version or {}
    say = progress or (lambda _t: None)
    names = names_for(exe, version)
    root = install_root(exe)
    docs: list[Found] = []
    skipped: list[tuple[Path, str]] = []
    links: list[tuple[str, str]] = []
    settings: list[tuple[str, Path]] = []
    data_dirs: list[tuple[str, Path]] = []
    seen: set[str] = set()

    def add(p: Path, where: str, why: str) -> None:
        key = str(p).lower()
        if key in seen or is_secret(p.name):
            return
        seen.add(key)
        try:
            size = p.stat().st_size
        except OSError:
            return
        if size > MAX_DOC_BYTES:
            skipped.append((p, f"too big to read ({size // (1024 * 1024)} MB)"))
            return
        if size == 0:
            return
        docs.append(Found(p, where, why))

    say("Looking for the program's documentation…")
    # 1. files named like the program, next to it
    for p in sorted(exe.parent.iterdir()) if exe.parent.is_dir() else []:
        if p.is_file() and p.suffix.lower() in DOC_EXT and norm(p.stem) in names:
            add(p, "next to the program", "named like the program")
    # 2. the install folder: documentation by name, and anything in a doc folder
    where = "install folder" if root != exe.parent else "the program's folder"
    for p in _walk(root):
        rel = str(p.relative_to(root))
        if looks_like_doc(rel):
            add(p, where, "in a documentation folder" if any(x.lower() in DOC_DIRS for x in p.relative_to(root).parts[:-1])
                else "a documentation file")
    # 3. Windows' list of installed programs
    installed = uninstall_records(exe, names, root)
    if installed:
        loc = Path(installed.get("InstallLocation", "").strip('" ')) if installed.get("InstallLocation") else None
        if loc and loc.is_dir() and not _protected(loc) and str(loc).lower() != str(root).lower() \
                and not str(root).lower().startswith(str(loc).lower()):
            for p in _walk(loc, depth=3):
                if looks_like_doc(str(p.relative_to(loc))):
                    add(p, "install folder (Windows' list of programs)", "a documentation file")
        rd = installed.get("Readme", "").strip('" ')
        if rd:
            if re.match(r"https?://", rd):
                links.append(("Readme", rd))
            elif Path(rd).is_file():
                add(Path(rd), "Windows' list of programs", "its readme")
        for k, label in (("HelpLink", "Help"), ("URLInfoAbout", "About"), ("URLUpdateInfo", "Updates")):
            if installed.get(k):
                links.append((label, installed[k]))
    # 4. the Start menu
    menus = [Path(os.environ[v]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
             for v in ("ProgramData", "APPDATA") if os.environ.get(v)]
    for menu in menus:
        if not menu.is_dir():
            continue
        for d in [menu] + [x for x in menu.iterdir() if x.is_dir() and matches(x.name, names)]:
            for p in (d.iterdir() if d != menu else []):
                if p.suffix.lower() == ".lnk":
                    t = _lnk_target(p)
                    if t and Path(t).suffix.lower() in DOC_EXT and Path(t).is_file():
                        add(Path(t), "Start menu", f"the shortcut “{p.stem}”")
                elif p.suffix.lower() == ".url":
                    u = _url_of(p)
                    if u:
                        links.append((p.stem, u))
                elif p.is_file() and p.suffix.lower() in DOC_EXT:
                    add(p, "Start menu", "in the program's Start menu folder")
    # 5. its data folders: documentation read, settings only listed
    company = norm(version.get("CompanyName", ""))
    for var, label in (("ProgramData", "ProgramData"), ("APPDATA", "AppData\\Roaming"), ("LOCALAPPDATA", "AppData\\Local")):
        base = os.environ.get(var)
        if not base or not Path(base).is_dir():
            continue
        cands = []
        try:
            for x in Path(base).iterdir():
                if not x.is_dir():
                    continue
                if matches(x.name, names):
                    cands.append(x)
                elif company and len(company) >= 3 and norm(x.name) == company:
                    cands += [y for y in x.iterdir() if y.is_dir() and matches(y.name, names)]
        except OSError:
            continue
        for d in cands[:3]:
            if str(d).lower() == str(root).lower() or str(root).lower().startswith(str(d).lower() + os.sep):
                continue                                      # the install folder itself (AppData\Local\Programs\x)
            data_dirs.append((label, d))
            for p in _walk(d, depth=3, limit=3000):
                rel = str(p.relative_to(d))
                if looks_like_doc(rel) and p.suffix.lower() not in SETTINGS_EXT:
                    add(p, label, "a documentation file")
                elif p.suffix.lower() in SETTINGS_EXT and len(settings) < 80:
                    settings.append((label, p))
    docs.sort(key=lambda f: (0 if f.why in ("named like the program", "its readme") else 1,
                             0 if f.path.suffix.lower() in (".chm", ".pdf", ".md", ".html", ".htm", ".docx") else 1,
                             str(f.path).lower()))
    if len(docs) > MAX_DOCS:
        skipped += [(f.path, "more documents than DevGuide reads at once") for f in docs[MAX_DOCS:]]
        docs = docs[:MAX_DOCS]
    return Related(root, docs, skipped, links, installed, settings, data_dirs)


# ------------------------------------------------------------------------------------------------------- reading
class _Text(HTMLParser):
    """HTML to plain text with Markdown headings, list dashes and paragraph breaks; scripts and styles dropped."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in ("h1", "h2", "h3", "h4"):
            self.out.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("\n- ")
        elif tag in ("p", "div", "br", "tr", "pre", "table", "dt", "dd", "section"):
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.skip = max(0, self.skip - 1)
        elif tag == "title":
            self._in_title = False
        elif tag in ("h1", "h2", "h3", "h4", "p", "pre", "table"):
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.out.append(data)


def html_text(raw: str) -> str:
    p = _Text()
    try:
        p.feed(raw)
        p.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html.unescape(raw))
    text = "".join(p.out)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if p.title.strip() and not text.startswith("#"):
        text = f"# {p.title.strip()}\n\n{text}"
    return text


def rtf_text(raw: str) -> str:
    """Plain text of an RTF document (enough to learn from; formatting is dropped)."""
    out, depth, skip_at = [], 0, []
    i, n = 0, len(raw)
    uc_skip = 1
    while i < n:
        c = raw[i]
        if c == "{":
            depth += 1
            if raw.startswith("{\\*", i) or re.match(r"\{\\(fonttbl|colortbl|stylesheet|info|pict|object|header|footer)",
                                                       raw[i:i + 14]):
                skip_at.append(depth)
            i += 1
        elif c == "}":
            if skip_at and skip_at[-1] == depth:
                skip_at.pop()
            depth -= 1
            i += 1
        elif c == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\(.)", raw[i:i + 40])
            if not m:
                i += 1
                continue
            i += m.end()
            if skip_at:
                continue
            word, num, hexch, sym = m.groups()
            if hexch:
                out.append(bytes([int(hexch, 16)]).decode("cp1252", "replace"))
            elif sym:
                out.append({"~": " ", "_": "-", "\\": "\\", "{": "{", "}": "}"}.get(sym, ""))
            elif word in ("par", "line", "sect", "page"):
                out.append("\n")
            elif word == "tab" or word == "cell":
                out.append("\t")
            elif word == "uc" and num:
                uc_skip = int(num)
            elif word == "u" and num:
                v = int(num)
                out.append(chr(v + 65536 if v < 0 else v))
                i += uc_skip                                 # the fallback character after \uN
        elif c in "\r\n":
            i += 1
        else:
            if not skip_at:
                out.append(c)
            i += 1
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip()


def man_text(raw: str) -> str:
    """A man page (troff) as text: section headings kept, the formatting requests dropped."""
    lines = []
    for ln in raw.splitlines():
        if ln.startswith((".\\\"", "'\\\"")):
            continue
        m = re.match(r"^\.(SH|SS)\s+(.*)", ln)
        if m:
            lines.append(("\n## " if m.group(1) == "SH" else "\n### ") + m.group(2).strip('"'))
            continue
        if ln.startswith("."):
            m = re.match(r"^\.(B|I|BI|BR|IR|RB|RI|IB|TP|IP|PP|LP|P)\b\s*(.*)", ln)
            if m and m.group(2):
                lines.append(m.group(2).replace('"', ""))
            continue
        lines.append(ln)
    t = "\n".join(lines)
    t = re.sub(r"\\f[BIRP]|\\f\(\w\w|\\&|\\\(em|\\-", lambda m: "-" if m.group(0) == "\\-" else "", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def chm_text(path: Path, progress: Callable[[str], None] | None = None) -> str:
    """A compiled help file (.chm): unpacked with Windows' own help program (hh.exe -decompile) or 7-Zip into a
    temporary folder, then its pages read as text. Empty when neither is there."""
    tool = None
    if sys.platform == "win32":
        hh = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "hh.exe"
        if hh.is_file():
            tool = "hh"
    seven = shutil.which("7z") or shutil.which("7za") or next(
        (str(p) for p in (Path(os.environ.get("ProgramFiles", "")) / "7-Zip" / "7z.exe",) if p.is_file()), None)
    if tool is None and seven:
        tool = "7z"
    if tool is None:
        return ""
    with tempfile.TemporaryDirectory(prefix="gdg_chm_") as tmp:
        if tool == "hh":
            cmd = [str(hh), "-decompile", tmp, str(path)]
        else:
            cmd = [seven, "x", "-y", f"-o{tmp}", str(path)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=CHM_TIMEOUT,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.TimeoutExpired):
            return ""
        pages = sorted(p for p in Path(tmp).rglob("*") if p.suffix.lower() in (".htm", ".html") and p.is_file())
        parts, total = [], 0
        for p in pages:
            try:
                raw = p.read_bytes()
            except OSError:
                continue
            enc = "utf-8"
            m = re.search(rb'charset=["\']?([\w-]+)', raw[:2048], re.IGNORECASE)
            if m:
                enc = m.group(1).decode("ascii", "replace")
            try:
                t = html_text(raw.decode(enc, "replace"))
            except LookupError:
                t = html_text(raw.decode("cp1252", "replace"))
            if len(t) < 40:
                continue
            parts.append(t)
            total += len(t)
            if total > MAX_DOC_CHARS:
                break
        return "\n\n".join(parts)


def read_doc(path: Path, progress: Callable[[str], None] | None = None) -> str:
    """Text of one documentation file ("" when it cannot be read)."""
    ext = path.suffix.lower()
    try:
        if ext in (".pdf", ".docx"):
            from app.backend.documents import extract_text
            return extract_text(path, None, max_bytes=MAX_DOC_BYTES).text
        if ext == ".chm":
            return chm_text(path, progress)
        raw = path.read_bytes()
        from .index import decode
        text = decode(raw)
        if ext in (".html", ".htm"):
            return html_text(text)
        if ext == ".rtf" or text.startswith("{\\rtf"):
            return rtf_text(text)
        if ext == ".man" or re.fullmatch(r"\.\d", ext):
            return man_text(text)
        return text
    except Exception:
        return ""


def _note_name(f: Found, root: Path | None, used: set[str]) -> str:
    try:
        rel = f.path.relative_to(root) if root else Path(f.path.name)
    except ValueError:
        rel = Path(f.path.name)
    s = re.sub(r"[^\w.\-/]+", "_", str(rel).replace("\\", "/")).strip("_/") or "document"
    name = f"@docs/{s}.md"
    k = 2
    while name in used:
        name = f"@docs/{s}_{k}.md"
        k += 1
    used.add(name)
    return name


def learn_related(exe: Path, version: dict | None = None, progress: Callable[[str], None] | None = None,
                  cancel=None, indexed: Callable[[Path], str] | None = None) -> tuple[dict[str, str], dict]:
    """The program's documentation as virtual notes (``@docs/…``) and ``@program/related.md``, plus a summary.
    ``indexed(path)``: the project path of a file the project already learns as a file of its own ("" if none);
    such a document is named, not copied a second time."""
    say = progress or (lambda _t: None)
    rel = find_related(exe, version, say)
    notes: dict[str, str] = {}
    used: set[str] = set()
    read: list[tuple[Found, str, int]] = []
    total = 0
    for i, f in enumerate(rel.docs):
        if cancel is not None and cancel.is_set():
            break
        known = indexed(f.path) if indexed is not None else ""
        if known:
            read.append((f, known, 0))
            continue
        say(f"Reading its documentation ({i + 1}/{len(rel.docs)}): {f.path.name}")
        text = read_doc(f.path, say).strip()
        if len(text) < 20:
            rel.skipped.append((f.path, "no text could be read from it" if f.path.suffix.lower() != ".chm" or text
                                else "a .chm help file needs Windows' hh.exe or 7-Zip to be read"))
            continue
        if len(text) > MAX_DOC_CHARS:
            text = text[:MAX_DOC_CHARS] + "\n\n… (the rest of this document was not read)"
        if total + len(text) > MAX_TOTAL_CHARS:
            rel.skipped.append((f.path, "the documents already read are as much as DevGuide keeps"))
            continue
        total += len(text)
        name = _note_name(f, rel.install_root, used)
        notes[name] = (f"# {f.path.name}\n\nDocumentation of the program, found on this PC: `{f.path}` ({f.where}; "
                       f"{f.why}).\n\n{text}")
        read.append((f, name, len(text)))
    out = ["# Documentation and other files about the program, found on this PC", ""]
    if rel.install_root is not None:
        out.append(f"- Install folder: `{rel.install_root}`")
    inst = rel.installed
    if inst:
        out += ["", "## Windows' record of the installed program (Settings → Apps)"]
        for k, label in (("DisplayName", "Name"), ("DisplayVersion", "Version"), ("Publisher", "Publisher"),
                         ("InstallLocation", "Installed in"), ("InstallDate", "Installed on"),
                         ("EstimatedSize", "Size (KB)"), ("Comments", "Comments"), ("Contact", "Contact"),
                         ("HelpTelephone", "Help telephone")):
            if inst.get(k):
                out.append(f"- {label}: {inst[k]}")
    out += ["", "## Documentation read (search these notes, or read_file them)"]
    out += [f"- `{name}`: {f.path.name} ({f.where}, {f.why}" + (f"; {n:,} characters" if n else "; a file of the project")
            + f") — `{f.path}`" for f, name, n in read] \
        or ["- No documentation files were found on this PC."]
    if rel.links:
        out += ["", "## Web links about it (listed only; DevGuide works offline and did not open them)"]
        out += [f"- {what}: {url}" for what, url in rel.links[:30]]
    if rel.data_dirs:
        out += ["", "## Its folders for data and settings"]
        out += [f"- {label}: `{d}`" for label, d in rel.data_dirs]
    if rel.settings:
        out += ["", "## Settings files there (names only: their content was not read, as it can hold your data)"]
        out += [f"- {label}: `{p}`" for label, p in rel.settings[:80]]
    if rel.skipped:
        out += ["", "## Found but not read"]
        out += [f"- `{p}`: {why}" for p, why in rel.skipped[:40]]
    notes["@program/related.md"] = "\n".join(out)
    summary = {"docs": len(read), "doc_chars": total, "install_root": str(rel.install_root or ""),
               "links": len(rel.links), "publisher": inst.get("Publisher", "") if inst else ""}
    return notes, summary
