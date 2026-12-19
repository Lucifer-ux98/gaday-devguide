"""What Gaday DevGuide learns from a program (.exe or .dll) by reading its file: it never runs it, never unpacks or
decompiles it, and never sends it anywhere.

* The PE header (Windows' program format): 32 or 64 bit, window program or console, when it was built, its sections.
* Its version information (product, company, description, version, copyright), its manifest (does it ask for
  administrator rights?), whether it carries a digital signature (present or not; not checked here).
* The libraries (DLLs) it uses and the functions it takes from them, and what that suggests (networking, the registry…).
* What it was made with, from those signs: .NET, Python (PyInstaller, Nuitka), Electron, Qt, Java, Go, Rust, Delphi,
  Visual C++, Flutter, Unity, an installer (Inno Setup, NSIS)… with the reason for each guess.
* The texts inside it: messages and menu texts, command-line options, web addresses, file names and paths, registry
  keys (ASCII and UTF-16, at most ``MAX_STRINGS``).
* The folder it is in: every file (names and sizes), the other programs and libraries there (their version information),
  and its help, docs and settings files (read as text by the index).

``learn_program(path)`` returns these as Markdown documents (``@program/…``) for the index.
"""
from __future__ import annotations

import datetime as _dt
import math
import os
import re
import struct
from dataclasses import dataclass, field
from pathlib import Path

HEAD_BYTES = 64 * 1024 * 1024          # texts are looked for in the first 64 MB …
TAIL_BYTES = 8 * 1024 * 1024           # … and the last 8 MB of a big file
MAX_STRINGS = 6000
MAX_FUNCS_PER_DLL = 120
MAX_FOLDER_FILES = 4000
MAX_OTHER_BINARIES = 40

MACHINES = {0x14C: "x86 (32-bit)", 0x8664: "x64 (64-bit)", 0xAA64: "ARM64", 0x1C4: "ARM (32-bit)", 0x200: "Itanium"}
SUBSYSTEMS = {1: "native (driver)", 2: "window program (GUI)", 3: "console program", 9: "Windows CE",
              10: "EFI application", 14: "Xbox", 16: "boot application"}
DLL_HINTS = {
    "ws2_32.dll": "network sockets", "wsock32.dll": "network sockets", "winhttp.dll": "HTTP / the internet",
    "wininet.dll": "HTTP / the internet", "urlmon.dll": "downloads from the internet", "iphlpapi.dll": "network settings",
    "dnsapi.dll": "DNS lookups", "crypt32.dll": "certificates and encryption", "bcrypt.dll": "encryption",
    "ncrypt.dll": "encryption keys", "advapi32.dll": "the registry, services, security", "user32.dll": "windows, menus, input",
    "gdi32.dll": "drawing", "gdiplus.dll": "drawing and images", "comctl32.dll": "Windows controls",
    "comdlg32.dll": "open/save dialogs", "shell32.dll": "the Windows shell (files, folders, links)",
    "shlwapi.dll": "paths and the shell", "ole32.dll": "COM objects", "oleaut32.dll": "COM automation",
    "d3d9.dll": "Direct3D 9 (3D graphics)", "d3d11.dll": "Direct3D 11 (3D graphics)", "d3d12.dll": "Direct3D 12 (3D graphics)",
    "dxgi.dll": "graphics cards and screens", "opengl32.dll": "OpenGL (3D graphics)", "vulkan-1.dll": "Vulkan (3D graphics)",
    "winmm.dll": "sound and timers", "dsound.dll": "DirectSound (sound)", "xaudio2_9.dll": "XAudio2 (sound)",
    "mfplat.dll": "Media Foundation (video, audio)", "setupapi.dll": "devices and drivers", "hid.dll": "game pads and HID devices",
    "winspool.drv": "printing", "version.dll": "reading version information", "psapi.dll": "processes",
    "dbghelp.dll": "crash dumps and debugging", "secur32.dll": "sign-in security", "netapi32.dll": "the local network",
    "wtsapi32.dll": "remote desktop sessions", "uxtheme.dll": "Windows visual styles", "dwmapi.dll": "window effects (blur, shadows)",
    "kernel32.dll": "files, memory, processes", "ntdll.dll": "Windows internals", "msvcrt.dll": "the C runtime",
    "mscoree.dll": ".NET runtime", "sqlite3.dll": "SQLite databases", "libcurl.dll": "HTTP (curl)",
    "libssl-3-x64.dll": "TLS (OpenSSL)", "libcrypto-3-x64.dll": "encryption (OpenSSL)", "webview2loader.dll": "a web view (WebView2)",
}
_URL = re.compile(r"^(?:https?|ftp|wss?)://[^\s\"'<>]{4,}$", re.IGNORECASE)
_PATH = re.compile(r"^(?:[A-Za-z]:\\|\\\\|%[A-Za-z_]+%\\|/(?:usr|etc|opt|home|var|tmp)/|\.{1,2}[\\/])")
_REG = re.compile(r"^(?:HKEY_[A-Z_]+|HKLM|HKCU|HKCR|SOFTWARE\\|Software\\|SYSTEM\\CurrentControlSet)", re.IGNORECASE)
_OPTION = re.compile(r"^(?:--?[A-Za-z][\w-]{1,40}(?:[= ][^\s]{0,40})?|/[A-Za-z?][\w?]{0,14})$")
_FILE = re.compile(r"^[\w .()\[\]-]{1,80}\.(?:exe|dll|sys|ini|cfg|conf|json|xml|txt|log|dat|db|sqlite|ico|png|jpg|"
                   r"bmp|wav|mp3|ogg|pak|bin|lua|js|css|html|qml|yaml|yml|toml|py|pyd|jar|class|msi|bat|cmd|ps1|reg|"
                   r"chm|hlp|pdf|md|csv|xlsx|docx)$", re.IGNORECASE)
_WORDS = re.compile(r"[A-Za-z][a-z]{2,}")


# ------------------------------------------------------------------------------------------------ the PE file
class NotAProgram(Exception):
    pass


@dataclass
class Section:
    name: str
    vaddr: int
    vsize: int
    raw_off: int
    raw_size: int
    entropy: float = 0.0


@dataclass
class PEInfo:
    path: Path
    size: int
    machine: str = ""
    bits: int = 0
    built: str = ""
    subsystem: str = ""
    is_dll: bool = False
    dotnet: bool = False
    signed: bool = False
    sections: list[Section] = field(default_factory=list)
    imports: dict[str, list[str]] = field(default_factory=dict)
    exports: list[str] = field(default_factory=list)
    version: dict[str, str] = field(default_factory=dict)
    manifest: str = ""
    overlay: int = 0                      # bytes after the last section (installers and bundles keep data there)

    @property
    def admin(self) -> bool:
        return 'level="requireAdministrator"' in self.manifest.replace("'", '"')


def _u16z(data: bytes, off: int, end: int) -> tuple[str, int]:
    """A NUL-terminated UTF-16 string at ``off``; returns it and the offset after the NUL."""
    i = off
    while i + 1 < end and data[i:i + 2] != b"\x00\x00":
        i += 2
    return data[off:i].decode("utf-16-le", errors="replace"), i + 2


def _entropy(b: bytes) -> float:
    if not b:
        return 0.0
    counts = [0] * 256
    for x in b:
        counts[x] += 1
    n = len(b)
    return -sum(c / n * math.log2(c / n) for c in counts if c)


def read_pe(path: Path, *, full: bool = True) -> PEInfo:
    """The facts in a program's header. ``full=False``: header, version and imports only (for the other files of a
    folder). Raises NotAProgram for a file that is not a Windows program or library."""
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(4096)
        if len(head) < 64 or head[:2] != b"MZ":
            raise NotAProgram(f"{path.name} is not a Windows program (no MZ header).")
        pe = struct.unpack_from("<I", head, 0x3C)[0]
        if pe <= 0 or pe > size - 24:
            raise NotAProgram(f"{path.name} has no PE header.")
        f.seek(pe)
        hdr = f.read(24 + 240 + 40 * 96)
    if hdr[:4] != b"PE\x00\x00":
        raise NotAProgram(f"{path.name} is an old DOS program, not a Windows one.")
    machine, nsec, stamp, _sym, _nsym, opt_size, chars = struct.unpack_from("<HHIIIHH", hdr, 4)
    info = PEInfo(path, size, machine=MACHINES.get(machine, f"machine 0x{machine:X}"), is_dll=bool(chars & 0x2000))
    if 0 < stamp < 0xF0000000:
        try:
            info.built = _dt.datetime.fromtimestamp(stamp, _dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        except (OverflowError, OSError, ValueError):
            info.built = ""
    opt = 24
    magic = struct.unpack_from("<H", hdr, opt)[0]
    pe32plus = magic == 0x20B
    info.bits = 64 if pe32plus else 32
    sub = struct.unpack_from("<H", hdr, opt + 68)[0]
    info.subsystem = SUBSYSTEMS.get(sub, f"subsystem {sub}")
    nrva_off = opt + (108 if pe32plus else 92)
    ndirs = min(16, struct.unpack_from("<I", hdr, nrva_off)[0])
    dirs = [struct.unpack_from("<II", hdr, nrva_off + 4 + 8 * i) for i in range(ndirs)]
    sec_off = opt + opt_size
    for i in range(min(nsec, 96)):
        o = sec_off + 40 * i
        if o + 40 > len(hdr):
            break
        name = hdr[o:o + 8].rstrip(b"\x00").decode("latin-1", errors="replace")
        vsize, vaddr, rsize, roff = struct.unpack_from("<IIII", hdr, o + 8)
        info.sections.append(Section(name, vaddr, vsize, roff, rsize))
    end_of_sections = max((s.raw_off + s.raw_size for s in info.sections), default=0)
    info.overlay = max(0, size - end_of_sections) if end_of_sections else 0

    def d(i):
        return dirs[i] if i < len(dirs) else (0, 0)
    info.dotnet = d(14)[0] != 0
    info.signed = d(4)[0] != 0 and d(4)[1] > 0
    if info.signed:
        info.overlay = max(0, info.overlay - d(4)[1])      # the signature sits after the sections too

    def rva_off(rva: int) -> int:
        for s in info.sections:
            if s.vaddr <= rva < s.vaddr + max(s.vsize, s.raw_size):
                return s.raw_off + (rva - s.vaddr)
        return -1

    with open(path, "rb") as f:
        def read(rva: int, n: int) -> bytes:
            o = rva_off(rva)
            if o < 0:
                return b""
            f.seek(o)
            return f.read(n)

        def cstr(rva: int, n: int = 256) -> str:
            b = read(rva, n)
            return b.split(b"\x00", 1)[0].decode("latin-1", errors="replace")

        # imports
        irva, isize = d(1)
        if irva:
            for k in range(512):
                desc = read(irva + 20 * k, 20)
                if len(desc) < 20 or desc == b"\x00" * 20:
                    break
                oft, _ts, _fw, name_rva, ft = struct.unpack("<IIIII", desc)
                dll = cstr(name_rva).lower()
                if not dll:
                    continue
                funcs: list[str] = []
                thunk = oft or ft
                step, flag = (8, 1 << 63) if pe32plus else (4, 1 << 31)
                for t in range(4096):
                    raw = read(thunk + step * t, step)
                    if len(raw) < step:
                        break
                    v = struct.unpack("<Q" if pe32plus else "<I", raw)[0]
                    if v == 0:
                        break
                    if v & flag:
                        funcs.append(f"#{v & 0xFFFF}")
                    else:
                        fn = cstr((v & 0x7FFFFFFF) + 2, 128)
                        if fn:
                            funcs.append(fn)
                info.imports.setdefault(dll, []).extend(funcs)
        # exports
        erva, esize = d(0)
        if erva:
            ed = read(erva, 40)
            if len(ed) == 40:
                n_names = struct.unpack_from("<I", ed, 24)[0]
                names_rva = struct.unpack_from("<I", ed, 32)[0]
                for k in range(min(n_names, 2000)):
                    raw = read(names_rva + 4 * k, 4)
                    if len(raw) < 4:
                        break
                    nm = cstr(struct.unpack("<I", raw)[0], 200)
                    if nm:
                        info.exports.append(nm)
        # resources: version information (16) and the manifest (24)
        rrva, rsize = d(2)
        if rrva and rsize:
            blob = read(rrva, min(rsize, 32 * 1024 * 1024))
            for rtype, data_rva, dsize in _resources(blob, rrva, want=(16, 24)):
                raw = read(data_rva, min(dsize, 1024 * 1024))
                if rtype == 16 and not info.version:
                    info.version = parse_version(raw)
                elif rtype == 24 and not info.manifest:
                    info.manifest = raw.decode("utf-8", errors="replace").strip("\x00\ufeff \r\n")[:6000]
        if full:
            for s in info.sections:
                if s.raw_size:
                    f.seek(s.raw_off)
                    info_bytes = f.read(min(s.raw_size, 4 * 1024 * 1024))
                    s.entropy = round(_entropy(info_bytes), 2)
    return info


def _resources(blob: bytes, base_rva: int, want=(16, 24)) -> list[tuple[int, int, int]]:
    """(type, data RVA, size) of the first language of each wanted resource type (the tree: type → name → language)."""
    out = []

    def entries(off: int):
        if off + 16 > len(blob):
            return []
        named, ids = struct.unpack_from("<HH", blob, off + 12)
        res = []
        for i in range(min(named + ids, 4096)):
            e = off + 16 + 8 * i
            if e + 8 > len(blob):
                break
            name, target = struct.unpack_from("<II", blob, e)
            res.append((name, target))
        return res

    def first_leaf(target: int, depth: int = 0):
        if depth > 3:
            return None
        if target & 0x80000000:
            sub = entries(target & 0x7FFFFFFF)
            for _n, t in sub:
                leaf = first_leaf(t, depth + 1)
                if leaf:
                    return leaf
            return None
        if target + 16 > len(blob):
            return None
        data_rva, size = struct.unpack_from("<II", blob, target)
        return data_rva, size

    for name, target in entries(0):
        if name & 0x80000000:
            continue
        if name in want:
            leaf = first_leaf(target)
            if leaf:
                out.append((name, leaf[0], leaf[1]))
    return out


def parse_version(raw: bytes) -> dict[str, str]:
    """The StringFileInfo values of a VS_VERSIONINFO resource (ProductName, CompanyName, FileDescription …), plus the
    fixed version numbers as "FileVersion#"/"ProductVersion#"."""
    out: dict[str, str] = {}

    def block(off: int, end: int, depth: int = 0):
        if depth > 6 or off + 6 > end:
            return off + 6
        length, vlen, vtype = struct.unpack_from("<HHH", raw, off)
        if length < 6:
            return end
        stop = min(off + length, end)
        key, p = _u16z(raw, off + 6, stop)
        p = (p + 3) & ~3
        if key == "VS_VERSION_INFO" and vlen >= 52 and p + 52 <= len(raw):
            sig, _sv, fvms, fvls, pvms, pvls = struct.unpack_from("<IIIIII", raw, p)
            if sig == 0xFEEF04BD:
                out["FileVersion#"] = f"{fvms >> 16}.{fvms & 0xFFFF}.{fvls >> 16}.{fvls & 0xFFFF}"
                out["ProductVersion#"] = f"{pvms >> 16}.{pvms & 0xFFFF}.{pvls >> 16}.{pvls & 0xFFFF}"
        if vtype == 1 and depth >= 3 and vlen:
            val, _q = _u16z(raw, p, min(stop, p + vlen * 2 + 2))
            if key and val.strip():
                out[key] = val.strip()
            return stop
        p = p + (vlen * 2 if vtype == 1 else vlen)
        p = (p + 3) & ~3
        while p + 6 <= stop:
            nxt = block(p, stop, depth + 1)
            if nxt <= p:
                break
            p = (nxt + 3) & ~3
        return stop

    try:
        block(0, len(raw))
    except (struct.error, IndexError):
        pass
    return out


# ------------------------------------------------------------------------------------------------ texts inside it
def strings_in(path: Path, limit: int = MAX_STRINGS) -> list[str]:
    """Readable texts in the file (ASCII and UTF-16, 6 characters or more), each once, in the order found."""
    size = path.stat().st_size
    chunks = []
    with open(path, "rb") as f:
        chunks.append(f.read(HEAD_BYTES))
        if size > HEAD_BYTES + TAIL_BYTES:
            f.seek(size - TAIL_BYTES)
            chunks.append(f.read(TAIL_BYTES))
        elif size > HEAD_BYTES:
            chunks.append(f.read())
    seen: set[str] = set()
    out: list[str] = []
    for data in chunks:
        for m in re.finditer(rb"[\x20-\x7e]{6,400}", data):
            _keep(m.group().decode("ascii"), seen, out)
            if len(out) >= limit * 3:
                break
        for m in re.finditer(rb"(?:[\x20-\x7e]\x00){6,400}", data):
            _keep(m.group().decode("utf-16-le", errors="replace"), seen, out)
            if len(out) >= limit * 3:
                break
        for m in re.finditer(rb"(?:[\x00-\xff][\x04\xac-\xd7]|[\x20-\x7e]\x00){5,200}", data):   # Russian, Korean
            if m.start() % 2:
                continue                                      # UTF-16 texts start at an even offset
            try:
                t = m.group().decode("utf-16-le")
            except UnicodeDecodeError:
                continue
            if real_words(t):
                _keep(t, seen, out)
    return out[: limit * 3]


_NATIVE_WORD = re.compile(r"[\u0410-\u044f\u0401\u0451]{2,}|[\uac00-\ud7a3]{2,}")
_STUBS = ("This program cannot be run in DOS mode", "This program must be run under Win32")


def real_words(t: str) -> bool:
    """A Russian or Korean text, not machine code that happens to decode as one: words with spaces between them, no
    character three times in a row, and nothing but letters, digits, spaces and punctuation."""
    t = t.strip()
    if " " not in t or re.search(r"(.)\1\1", t):
        return False
    if len(_NATIVE_WORD.findall(t)) < 2:
        return False
    return all(ch.isalnum() or ch.isspace() or ch in ".,:;!?'\"()[]-–—%/«»…#&+=*_<>@" for ch in t)


def _keep(t: str, seen: set, out: list) -> None:
    t = t.strip()
    if len(t) < 6 or t in seen or any(x in t for x in _STUBS):
        return
    letters = sum(ch.isalpha() for ch in t)
    if letters < len(t) * 0.45 and not (_URL.match(t) or _PATH.match(t) or _REG.match(t)):
        return
    if re.search(r"(.)\1{5,}", t) or re.fullmatch(r"[A-Za-z0-9+/=]{20,}", t):
        return                                              # padding, base64 blobs
    seen.add(t)
    out.append(t)


def sort_strings(strings: list[str], limit_each: int = 400) -> dict[str, list[str]]:
    """The texts in groups a person (and a model) can read."""
    groups = {"messages": [], "options": [], "urls": [], "paths": [], "registry": [], "files": [], "names": []}
    for t in strings:
        if _URL.match(t):
            g = "urls"
        elif _REG.match(t):
            g = "registry"
        elif _PATH.match(t):
            g = "paths"
        elif _OPTION.match(t):
            g = "options"
        elif _FILE.match(t):
            g = "files"
        elif " " in t and len(_WORDS.findall(t)) >= 2 or re.search(r"[\u0400-\u04ff\uac00-\ud7a3\u4e00-\u9fff]", t):
            g = "messages"
        elif re.fullmatch(r"[A-Za-z_][\w.:]{5,80}", t):
            g = "names"
        else:
            continue
        if len(groups[g]) < limit_each:
            groups[g].append(t[:300])
    return groups


# ------------------------------------------------------------------------------------------------ what it is made with
def made_with(info: PEInfo, strings: list[str], folder_files: list[str]) -> list[tuple[str, str]]:
    """(what, why) guesses, the strongest first."""
    dlls = set(info.imports)
    blob = "\n".join(strings[:20000])
    files = {f.lower().replace("\\", "/") for f in folder_files}
    names = {f.rsplit("/", 1)[-1] for f in files}
    sec = {s.name for s in info.sections}
    out: list[tuple[str, str]] = []

    def add(what, why):
        if what not in [w for w, _ in out]:
            out.append((what, why))
    if info.dotnet or "mscoree.dll" in dlls:
        add(".NET (C#, VB.NET or F#)", "it has a .NET (CLR) header" if info.dotnet else "it uses mscoree.dll")
        if "PresentationFramework" in blob or "System.Windows.Markup" in blob:
            add("WPF (a .NET window toolkit)", "it names PresentationFramework")
        if "System.Windows.Forms" in blob:
            add("Windows Forms (.NET)", "it names System.Windows.Forms")
        if "Microsoft.Maui" in blob:
            add(".NET MAUI", "it names Microsoft.Maui")
        if "Avalonia" in blob:
            add("Avalonia (.NET)", "it names Avalonia")
    if any(re.fullmatch(r"python3\d*\.dll", x) for x in dlls | names) or "_MEIPASS" in blob or "PyInstaller" in blob:
        why = "it carries PyInstaller's loader" if ("_MEIPASS" in blob or "PyInstaller" in blob) else "it uses python3x.dll"
        add("Python" + (" (packed with PyInstaller)" if "PyInstaller" in blob or "_MEIPASS" in blob else ""), why)
    if "Nuitka" in blob:
        add("Python (compiled with Nuitka)", "it names Nuitka")
    if any(f.endswith("resources/app.asar") or f.endswith("/app.asar") for f in files) or "electron.asar" in blob.lower():
        add("Electron (JavaScript, HTML, CSS)", "resources/app.asar is next to it")
    if any(re.fullmatch(r"qt[56]core\w*\.dll", x) for x in dlls | names):
        add("Qt (C++ or Python)", "it uses Qt's core library (Qt5Core / Qt6Core)")
    if "jvm.dll" in dlls or any(n.endswith(".jar") for n in names) or "Launch4j" in blob:
        add("Java", "a Java runtime or .jar files are used")
    if "Go build ID:" in blob or "runtime.goexit" in blob:
        add("Go", "it carries Go's build ID")
    if "/rustc/" in blob or "rust_panic" in blob or "RUST_BACKTRACE" in blob:
        add("Rust", "it carries Rust's runtime texts")
    if "Embarcadero" in blob or "Borland" in blob or {"CODE", "DATA"} <= sec and "TForm" in blob:
        add("Delphi / C++Builder", "it names Embarcadero/Borland or Delphi forms")
    if "flutter_windows.dll" in dlls | names:
        add("Flutter (Dart)", "it uses flutter_windows.dll")
    if "unityplayer.dll" in dlls | names:
        add("Unity (a game engine)", "it uses UnityPlayer.dll")
    if "UnrealEngine" in blob or "UE4" in blob and "Unreal" in blob:
        add("Unreal Engine", "it names Unreal Engine")
    if "webview2loader.dll" in dlls | names:
        add("a WebView2 app (web pages in a window)", "it uses WebView2Loader.dll")
    if "tauri" in blob.lower() and "webview2loader.dll" in dlls | names:
        add("Tauri (Rust with a web view)", "it names Tauri")
    if "Inno Setup" in blob:
        add("an installer made with Inno Setup", "it names Inno Setup")
    if "Nullsoft" in blob or "NSIS Error" in blob:
        add("an installer made with NSIS", "it names Nullsoft/NSIS")
    if "InstallShield" in blob:
        add("an InstallShield installer", "it names InstallShield")
    if "AUTOHOTKEY SCRIPT" in blob.upper():
        add("AutoHotkey", "it carries an AutoHotkey script")
    if "pkg/prelude" in blob or "nexe" in blob:
        add("Node.js (packed with pkg or nexe)", "it carries a packed Node.js")
    if any(x.startswith(("vcruntime", "msvcp")) for x in dlls):
        add("Visual C++ (Microsoft's compiler)", "it uses the Visual C++ runtime (vcruntime/msvcp)")
    if any(x.startswith(("libstdc++", "libgcc")) for x in dlls) or "mingw" in blob.lower():
        add("C/C++ with MinGW (GCC)", "it uses GCC's runtime")
    if {"UPX0", "UPX1"} & sec:
        add("packed with UPX", "its sections are named UPX0/UPX1 (texts inside are hidden until it runs)")
    return out


def dll_meaning(dlls) -> list[str]:
    out = []
    for d in sorted(dlls):
        h = DLL_HINTS.get(d.lower())
        if h:
            out.append(f"{d}: {h}")
    return out


# ------------------------------------------------------------------------------------------------ the folder
def folder_files(folder: Path, limit: int = MAX_FOLDER_FILES, depth: int = 4) -> list[tuple[str, int]]:
    out = []
    for dirpath, dirnames, filenames in os.walk(folder):
        d = len(Path(dirpath).relative_to(folder).parts)
        if d >= depth:
            dirnames[:] = []
        dirnames.sort()
        for fn in sorted(filenames):
            full = Path(dirpath) / fn
            try:
                out.append((full.relative_to(folder).as_posix(), full.stat().st_size))
            except OSError:
                continue
            if len(out) >= limit:
                return out
    return out


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)


# ------------------------------------------------------------------------------------------------ the documents
def learn_program(exe: Path, progress=None) -> tuple[dict[str, str], dict]:
    """Markdown documents about the program (``@program/…``) and a short summary dict."""
    exe = Path(exe).resolve()
    folder = exe.parent
    say = progress or (lambda _t: None)
    say("Reading the program's header…")
    info = read_pe(exe)
    say("Reading the texts inside the program…")
    texts = strings_in(exe)
    say("Looking at the files next to it…")
    files = folder_files(folder)
    names = [f for f, _ in files]
    made = made_with(info, texts, names)
    groups = sort_strings(texts)
    v = info.version
    title = v.get("ProductName") or v.get("FileDescription") or exe.stem
    base = f"@program/{exe.name}"
    docs: dict[str, str] = {}
    net = None
    if info.dotnet:
        say("Reading its .NET structure…")
        from .dotnet import describe as dn_describe
        from .dotnet import frameworks as dn_frameworks
        from .dotnet import read_dotnet
        net = read_dotnet(exe)
        if net:
            docs[f"{base}/dotnet.md"] = dn_describe(net, exe.name)
            made = [(fw, "it references that framework's libraries") for fw in dn_frameworks(net)
                    if fw not in [w for w, _ in made]] + made

    ov = [f"# {title}: overview", "",
          f"This is what Gaday DevGuide read from the program file `{exe.name}` (in `{folder}`). It was read only: "
          "not run, not unpacked, not decompiled.", "",
          "## Version information"]
    keys = ("ProductName", "FileDescription", "CompanyName", "ProductVersion", "FileVersion", "LegalCopyright",
            "OriginalFilename", "InternalName", "Comments", "LegalTrademarks")
    shown = False
    for k in keys:
        if v.get(k):
            ov.append(f"- {k}: {v[k]}")
            shown = True
    for k in ("FileVersion#", "ProductVersion#"):
        if v.get(k) and v[k] != "0.0.0.0":
            ov.append(f"- {k[:-1]} (numbers): {v[k]}")
            shown = True
    if not shown:
        ov.append("- The program carries no version information.")
    ov += ["", "## The file",
           f"- Size: {_size(info.size)}",
           f"- Kind: {'a library (DLL)' if info.is_dll else info.subsystem}",
           f"- For: {info.machine}",
           f"- Built: {info.built or 'unknown'} (the time the compiler wrote; some builds put a fixed or fake time here)",
           f"- Digital signature: {'yes (present; DevGuide does not check it)' if info.signed else 'none'}",
           f"- Asks for administrator rights when it starts: {'yes' if info.admin else 'no'}"]
    if info.overlay > 4096:
        ov.append(f"- Extra data after the program code: {_size(info.overlay)} (installers and packed apps keep their "
                  "files there)")
    ov += ["", "## What it is made with"]
    ov += [f"- {w}: {why}." for w, why in made] or ["- No clear sign (likely C or C++ compiled to Windows code)."]
    if net:
        ns = sorted({t["ns"] for t in net["types"] if t["ns"]})
        ov += ["", "## .NET",
               f"- A .NET assembly ({net['assembly']} {net['version']}) with {net['type_count']} types in "
               f"{len(ns)} namespaces" + (f" ({', '.join(ns[:8])}{', …' if len(ns) > 8 else ''})" if ns else "")
               + f". Its classes, methods and properties: `{base}/dotnet.md`."]
    ov += ["", "## What it uses (from the libraries it loads)"]
    meaning = dll_meaning(info.imports)
    ov += [f"- {m}" for m in meaning] or ["- Only Windows' basic libraries."]
    if groups["options"]:
        ov += ["", "## Command-line options found in it", "These look like options; the program's help may describe them."]
        ov += [f"- `{o}`" for o in groups["options"][:60]]
    ov += ["", "## Sections"] + [f"- {s.name or '(no name)'}: {_size(s.raw_size)} on disk, entropy {s.entropy}"
                                  + (" (packed or encrypted data)" if s.entropy >= 7.2 else "") for s in info.sections]
    if info.manifest:
        ov += ["", "## Its manifest", "```xml", info.manifest[:4000], "```"]
    docs[f"{base}/overview.md"] = "\n".join(ov)

    lib = [f"# {title}: libraries it uses", ""]
    for dll in sorted(info.imports):
        funcs = info.imports[dll]
        hint = DLL_HINTS.get(dll, "")
        lib.append(f"## {dll}" + (f" ({hint})" if hint else ""))
        lib.append(", ".join(funcs[:MAX_FUNCS_PER_DLL]) + (f", … ({len(funcs)} in all)" if len(funcs) > MAX_FUNCS_PER_DLL else ""))
        lib.append("")
    if info.exports:
        lib += ["## Functions it offers to other programs (exports)", ", ".join(info.exports[:600]), ""]
    if not info.imports and info.dotnet:
        lib.append("A .NET program lists its libraries inside its .NET metadata; see the texts for the names it uses.")
    docs[f"{base}/libraries.md"] = "\n".join(lib)

    tx = [f"# {title}: texts inside the program", "",
          "Texts found in the program file (messages, menu texts, options, addresses, files, registry keys). They show "
          "what the program can say and do; they are not in any order.", ""]
    heads = {"messages": "Messages and menu texts", "options": "Command-line options", "urls": "Web addresses",
             "paths": "Folders and paths", "registry": "Registry keys", "files": "File names", "names": "Names (settings, classes, functions)"}
    for g, h in heads.items():
        if groups[g]:
            tx += [f"## {h}", ""] + [f"- {t}" for t in groups[g]] + [""]
    docs[f"{base}/texts.md"] = "\n".join(tx)

    fl = [f"# The folder of {exe.name}: {folder}", "", f"{len(files)} files" + (" (the first ones only)"
                                                                               if len(files) >= MAX_FOLDER_FILES else "") + ":", ""]
    fl += [f"- {f} ({_size(n)})" for f, n in files[:1500]]
    others = [f for f, _ in files if f.lower().endswith((".exe", ".dll")) and (folder / f).resolve() != exe][:MAX_OTHER_BINARIES]
    if others:
        fl += ["", "## The other programs and libraries here"]
        for o in others:
            try:
                oi = read_pe(folder / o, full=False)
            except (NotAProgram, OSError, struct.error):
                continue
            ov2 = oi.version
            desc = ov2.get("FileDescription") or ov2.get("ProductName") or ""
            ver = ov2.get("FileVersion") or ov2.get("FileVersion#") or ""
            fl.append(f"- {o}: {desc} {ver}".rstrip() + (" (.NET)" if oi.dotnet else "")
                      + f" — {'library' if oi.is_dll else oi.subsystem}")
    docs["@program/folder.md"] = "\n".join(fl)


    summary = {"title": title, "version": v.get("ProductVersion") or v.get("FileVersion") or v.get("ProductVersion#", ""),
               "company": v.get("CompanyName", ""), "made_with": [w for w, _ in made][:4], "kind": info.subsystem,
               "bits": info.bits, "folder_files": len(files), "texts": len(texts)}
    if net:
        summary["dotnet_types"] = net["type_count"]
        summary["made_with"] = [w for w, _ in made][:4]
    return docs, summary
