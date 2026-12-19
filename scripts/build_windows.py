"""Build Gaday.exe, check it, and package it into a Windows installer. One command, stdlib only:

    python scripts/build_windows.py                 # full build -> dist/installer/GadayAI-Setup-<version>.exe
    python scripts/build_windows.py --skip-installer   # just the program folder + portable zip
    python scripts/build_windows.py --yes           # install Inno Setup via winget without asking

Steps: 1 install build tools  2 PyInstaller  3 copy the Visual C++ runtime next to the program (Windows)
       4 SELF-TEST the packaged program  5 LAUNCH-TEST it  6 optional code signing  7 portable zip
       8 compile the installer with Inno Setup  9 SHA-256 checksums.
Any failed check stops the build, so a broken program never becomes an installer.

Code signing: set GADAY_SIGN_THUMBPRINT to your certificate's thumbprint (a regular code-signing certificate on a hardware
token appears in Windows' certificate store; signtool signs with SHA-256 and a timestamp, and the signature is verified),
or GADAY_SIGN_CMD to any signing command with {file} where the file name goes (a cloud signing service). The program,
the installer and its uninstaller are signed. Gaday Connect is sold to individuals: never publish it unsigned.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IS_WIN = sys.platform == "win32"
EXE_NAME = "Gaday.exe" if IS_WIN else "Gaday"
DIST_NAME = "Gaday"                    # the program folder in dist\
PRODUCT = "Gaday AI"                   # installer, file properties, the portable zip's folder
SETUP_BASE = "GadayAI"                 # GadayAI-Setup-<version>.exe
APP_GUID = "6F1D2B7E-4C3A-4E58-9A0B-7D1E5C2A8B31"   # the installer's AppId: NEVER change it (Windows upgrades by it)
APP_MODEL_ID = "Gaday.AI.Desktop"      # Windows taskbar grouping
DATA_DIR_NAME = "Gaday"                # %APPDATA%\Gaday


def inno_defines(version: str, app_dir: Path, out_dir: Path) -> list[str]:
    """The /D values for packaging/gaday.iss."""
    return [f"/DAppVersion={version}", f"/DSourceDir={app_dir}", f"/DOutputDir={out_dir}", f"/DAppName={PRODUCT}",
            f"/DAppExe={DIST_NAME}.exe", f"/DAppGuid={APP_GUID}", f"/DAppModelId={APP_MODEL_ID}",
            f"/DSetupBase={SETUP_BASE}", f"/DDataDirName={DATA_DIR_NAME}"]
VC_DLLS = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll", "msvcp140_2.dll", "concrt140.dll")


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


class BuildError(RuntimeError):
    pass


# ------------------------------------------------------------------ pure helpers (unit tested)

def read_version(root: Path = ROOT) -> str:
    m = re.search(r'__version__\s*=\s*"([^"]+)"', (root / "app" / "version.py").read_text(encoding="utf-8"))
    if not m:
        raise BuildError("Could not read the version from app/version.py")
    return m.group(1)


def version_tuple(version: str) -> tuple[int, int, int, int]:
    nums = [int(x) for x in re.findall(r"\d+", version)[:4]]
    return tuple((nums + [0, 0, 0, 0])[:4])          # type: ignore[return-value]


def version_info_text(version: str, company: str = "Gaday", product: str | None = None) -> str:
    product = product or PRODUCT
    """Text for PyInstaller's --version-file: what Windows shows in the exe's Properties → Details."""
    t = version_tuple(version)
    dotted = ".".join(str(x) for x in t)
    return f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', '{company}'),
      StringStruct('FileDescription', '{product}'),
      StringStruct('FileVersion', '{dotted}'),
      StringStruct('InternalName', '{DIST_NAME}'),
      StringStruct('OriginalFilename', '{DIST_NAME}.exe'),
      StringStruct('ProductName', '{product}'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""


def find_iscc(env=None, which=shutil.which, exists=os.path.exists) -> str | None:
    env = os.environ if env is None else env
    found = which("ISCC") or which("ISCC.exe")
    if found:
        return found
    for var, sub in (("ProgramFiles(x86)", "Inno Setup 6"), ("ProgramFiles", "Inno Setup 6"),
                     ("LOCALAPPDATA", r"Programs\Inno Setup 6")):
        base = env.get(var)
        if base:
            cand = os.path.join(base, sub, "ISCC.exe")
            if exists(cand):
                return cand
    return None


def ensure_vc_runtime(app_dir: Path, search_dirs: list[Path]) -> list[str]:
    """Copy the Visual C++ runtime DLLs next to the program so it also runs on a PC that lacks the redistributable
    ("app-local deployment"). Never overwrites a file PyInstaller already included. Returns the names copied."""
    target = app_dir / "_internal" if (app_dir / "_internal").is_dir() else app_dir
    copied = []
    for name in VC_DLLS:
        if (target / name).exists() or (app_dir / name).exists():
            continue
        for d in search_dirs:
            src = Path(d) / name
            if src.is_file():
                shutil.copy2(src, target / name)
                copied.append(name)
                break
    return copied


def check_dist(app_dir: Path, nuitka: bool = False) -> list[str]:
    """Problems that would make the packaged program incomplete (empty list = fine). PyInstaller keeps everything in
    _internal; Nuitka keeps it next to the exe."""
    problems = []
    if not (app_dir / EXE_NAME).is_file():
        problems.append(f"{EXE_NAME} was not produced")
    internal = app_dir if nuitka else app_dir / "_internal"
    if not internal.is_dir():
        problems.append("the _internal folder is missing")
    else:
        names = {p.name.lower() for p in internal.rglob("*") if p.is_file()}
        for needle in ("cacert.pem", "gaday.ico", "default.docx", "skill.md", "logo.png", "server.py", "phone.html", "sw.js", "ru.json"):
            if needle not in names:
                problems.append(f"data file missing from the build: {needle}")
        if IS_WIN and not any(n.startswith("qwindows") for n in names):
            problems.append("the Qt Windows platform plug-in (qwindows.dll) is missing")
        if IS_WIN and "libportaudio64bit.dll" not in names and "libportaudioarm64.dll" not in names:
            problems.append("the PortAudio DLL is missing, so voice would not work")
    return problems


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_portable_zip(app_dir: Path, out_zip: Path) -> Path:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(app_dir.rglob("*")):
            if f.is_file():
                z.write(f, Path(PRODUCT) / f.relative_to(app_dir))
    return out_zip


# --------------------------------------------------------------------------------- steps

def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run([str(c) for c in cmd], cwd=ROOT, **kw)


def pick_python(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    venv = ROOT / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")
    if venv.exists():
        return venv
    log("No .venv found; running the normal setup first (installs the Python packages).")
    if run([sys.executable, "scripts/bootstrap.py", "--skip-ollama"]).returncode != 0:
        raise BuildError("Setup failed. Run setup.bat first and fix any errors it shows.")
    if not venv.exists():
        raise BuildError("The .venv was not created.")
    return venv


def step_tools(py: Path) -> None:
    log("1/9 Installing build tools (PyInstaller)…")
    if run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", "requirements-build.txt"]).returncode != 0:
        raise BuildError("Could not install the build tools. Check your internet connection.")


def step_icon(py: Path) -> None:
    if not (ROOT / "assets" / "gaday.ico").is_file():
        run([py, "scripts/make_icon.py"], env={**os.environ, "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")})


def step_pyinstaller(py: Path, version: str, build_dir: Path, dist_dir: Path) -> Path:
    log("2/9 Packaging with PyInstaller (this takes a few minutes)…")
    build_dir.mkdir(parents=True, exist_ok=True)
    vf = build_dir / "version_info.txt"
    vf.write_text(version_info_text(version), encoding="utf-8")
    shutil.rmtree(dist_dir / DIST_NAME, ignore_errors=True)
    r = run([py, "-m", "PyInstaller", "packaging/gaday.spec", "--noconfirm", "--clean",
             "--distpath", dist_dir, "--workpath", build_dir / "pyinstaller"],
            env={**os.environ, "GADAY_VERSION_FILE": str(vf), "GADAY_EXE_BASE": DIST_NAME})
    if r.returncode != 0:
        raise BuildError("PyInstaller failed. The messages above say why.")
    app_dir = dist_dir / DIST_NAME
    problems = check_dist(app_dir)
    if problems:
        raise BuildError("The packaged program is incomplete: " + "; ".join(problems))
    return app_dir


def vendor_key_ok(root: Path = ROOT) -> bool:
    """0.50: a build must carry the vendor's public key, or it accepts no license at all."""
    text = (root / "app" / "licensing" / "vendor_key.py").read_text(encoding="utf-8")
    return bool(re.search(r'PUBLIC_KEY\s*=\s*"[0-9a-f]{64}"', text))


# Data files the program reads at run time (the same list as packaging/gaday.spec).
NUITKA_PACKAGE_DATA = ("docx", "pypdf", "certifi", "matplotlib", "openpyxl", "pypdfium2_raw", "pypdfium2", "_sounddevice_data")
NUITKA_DATA_FILES = ("app/ui/orbs/LICENSE", "app/voice/engine/server.py", "app/voice/engine/wake.py",
                     "app/voice/engine/extra_tts.py", "app/voice/engine/video_frames.py",
                     "app/voice/engine/gguf_convert.py", "app/third_party/qwen3_tts_gguf-74feb58.zip", "app/remote/phone.html", "app/remote/sw.js", "app/i18n/ru.json", "app/i18n/qtbase_ru.qm",
                     "THIRD_PARTY_NOTICES.md", "README.md", "LICENSE")
NUITKA_DATA_DIRS = ("app/skills/builtin", "assets", "docs/model_exam")   # 0.61: not the developer documents


def nuitka_command(py: Path, version: str, out_dir: Path, root: Path = ROOT) -> list:
    """The Nuitka command line: Gaday compiled to machine code (standalone folder, no console window)."""
    t = ".".join(str(x) for x in version_tuple(version))
    cmd = [str(py), "-m", "nuitka", "--standalone", "--assume-yes-for-downloads", "--enable-plugin=pyside6",
           f"--output-dir={out_dir}", f"--output-filename={EXE_NAME}",
           "--include-package=app", "--include-package=pygments.lexers", "--include-package=pygments.styles",
           "--include-package=anthropic", "--include-package=segno", "--include-package=comtypes",
           "--nofollow-import-to=pytest", "--nofollow-import-to=tkinter", "--nofollow-import-to=IPython",
           "--company-name=Gaday", f"--product-name={PRODUCT}", f"--file-version={t}", f"--product-version={t}",
           f"--file-description={PRODUCT}", "--copyright=Gaday"]
    if IS_WIN:
        cmd += ["--windows-console-mode=disable", f"--windows-icon-from-ico={root / 'assets' / 'gaday.ico'}"]
    cmd += [f"--include-package-data={p}" for p in NUITKA_PACKAGE_DATA]
    cmd += [f"--include-data-files={root / f}={f}" for f in NUITKA_DATA_FILES]
    cmd += [f"--include-data-dir={root / d}={d}" for d in NUITKA_DATA_DIRS]
    cmd.append(str(root / "packaging" / "gaday_launcher_nuitka.py"))
    return cmd


def step_nuitka(py: Path, version: str, build_dir: Path, dist_dir: Path) -> Path:
    log("2/9 Compiling with Nuitka (machine code; the first build takes 20-60 minutes)…")
    if run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", "nuitka>=2.4", "ordered-set", "zstandard"]).returncode != 0:
        raise BuildError("Could not install Nuitka. Check your internet connection.")
    out = build_dir / "nuitka"
    shutil.rmtree(out, ignore_errors=True)
    if run(nuitka_command(py, version, out)).returncode != 0:
        raise BuildError("Nuitka failed. The messages above say why (it needs a C compiler: on Windows it offers to "
                         "download one, or install Visual Studio Build Tools).")
    built = out / "gaday_launcher_nuitka.dist"
    app_dir = dist_dir / DIST_NAME
    shutil.rmtree(app_dir, ignore_errors=True)
    shutil.move(str(built), str(app_dir))
    problems = check_dist(app_dir, nuitka=True)
    if problems:
        raise BuildError("The compiled program is incomplete: " + "; ".join(problems))
    return app_dir


def step_vc_runtime(app_dir: Path) -> None:
    if not IS_WIN:
        return
    log("3/9 Adding the Visual C++ runtime files so the program also runs on PCs that lack them…")
    dirs = [Path(sys.base_prefix), Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"]
    copied = ensure_vc_runtime(app_dir, dirs)
    log("      copied: " + (", ".join(copied) if copied else "nothing needed (already included)"))


def _exit_meaning(code: int) -> str:
    c = code & 0xFFFFFFFF
    known = {0xC0000005: "a crash: access violation", 0xC0000409: "a crash: stack buffer overrun / fail-fast",
             0xC0000374: "a crash: heap corruption", 3: "aborted (for example 'QThread: Destroyed while thread is still running')",
             1: "an error"}
    return known.get(c, f"0x{c:08X}")


def _report_ok(report: str) -> bool:
    return "RESULT: ALL CHECKS PASSED" in report


def step_selftest(app_dir: Path, build_dir: Path) -> None:
    log("4/9 Self-test of the packaged program…")
    build_dir.mkdir(parents=True, exist_ok=True)
    out = build_dir / "selftest.txt"
    out.unlink(missing_ok=True)
    env = {**os.environ, "GADAY_NO_BLUR": "1", "GADAY_NO_ENGINE_START": "1"}
    if not IS_WIN:
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        r = subprocess.run([str(app_dir / EXE_NAME), "--self-test", "--self-test-out", str(out)], env=env, timeout=240,
                           capture_output=True, text=True)
    except subprocess.TimeoutExpired as e:
        raise BuildError("The packaged program's self-test did not finish in 4 minutes.") from e
    report = out.read_text(encoding="utf-8") if out.exists() else "(no report was written)"
    print(report)
    if not _report_ok(report):
        raise BuildError("The packaged program failed its self-test, so no installer was made. Details above.")
    if r.returncode != 0:
        raise BuildError(f"Every check passed, but the packaged program then ended with exit code {r.returncode} "
                         f"({_exit_meaning(r.returncode)}) instead of 0, so no installer was made.\n"
                         f"Its error output:\n{(r.stderr or '(none)')[-1500:]}")


def step_launch_test(app_dir: Path) -> None:
    log("5/9 Launch test (the program starts, opens its window, and quits by itself)…")
    data = Path(tempfile.mkdtemp(prefix="gaday-launch-"))
    env = {**os.environ, "GADAY_DATA_DIR": str(data), "GADAY_AUTOQUIT_MS": "2500", "GADAY_NO_BLUR": "1",
           "GADAY_NO_ENGINE_START": "1"}
    if not IS_WIN:
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        r = subprocess.run([str(app_dir / EXE_NAME)], env=env, timeout=120, capture_output=True, text=True)
    except subprocess.TimeoutExpired as e:
        raise BuildError("The packaged program did not start and quit within 2 minutes.") from e
    logf = data / "logs" / "gaday.log"
    text = logf.read_text(encoding="utf-8", errors="replace") if logf.exists() else ""
    if r.returncode != 0 or "starting Gaday AI" not in text or not (data / "gaday.db").exists():
        raise BuildError(f"Launch test failed (exit {r.returncode}). Log:\n{text[-1500:]}\n{r.stderr[-800:]}")
    shutil.rmtree(data, ignore_errors=True)


TIMESTAMP_URL = "http://timestamp.digicert.com"


def find_signtool() -> str | None:
    """signtool.exe from the Windows SDK (newest first), or on PATH."""
    found = shutil.which("signtool")
    if found:
        return found
    for base in (os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), os.environ.get("ProgramFiles", r"C:\Program Files")):
        kits = Path(base) / "Windows Kits" / "10" / "bin"
        if kits.is_dir():
            for d in sorted(kits.iterdir(), reverse=True):
                exe = d / "x64" / "signtool.exe"
                if exe.is_file():
                    return str(exe)
    return None


def sign_command() -> str | None:
    """0.66: how to sign, with {file} where the file goes. GADAY_SIGN_CMD wins (any tool: a cloud signing service, a
    token's own tool); otherwise GADAY_SIGN_THUMBPRINT names a certificate in Windows' certificate store (a hardware token
    shows its certificate there) and signtool signs with it, SHA-256 and a timestamp."""
    cmd = os.environ.get("GADAY_SIGN_CMD")
    if cmd:
        return cmd
    thumb = re.sub(r"[^0-9A-Fa-f]", "", os.environ.get("GADAY_SIGN_THUMBPRINT", ""))
    if not thumb:
        return None
    tool = find_signtool()
    if not tool:
        raise BuildError("GADAY_SIGN_THUMBPRINT is set but signtool.exe was not found. Install the Windows SDK's signing "
                         "tools (winget install Microsoft.WindowsSDK.10.0.26100) or set GADAY_SIGN_CMD.")
    ts = os.environ.get("GADAY_SIGN_TIMESTAMP", TIMESTAMP_URL)
    return f'"{tool}" sign /sha1 {thumb} /fd sha256 /tr {ts} /td sha256 /d "{PRODUCT}" {{file}}'


def sign(path: Path) -> None:
    cmd = sign_command()
    if not cmd:
        return
    log(f"      signing {path.name}")
    if subprocess.run(cmd.replace("{file}", f'"{path}"'), shell=True, cwd=ROOT).returncode != 0:
        raise BuildError(f"Signing {path.name} failed. Check GADAY_SIGN_CMD / GADAY_SIGN_THUMBPRINT (is the token plugged in?).")
    tool = find_signtool() if IS_WIN else None
    if tool and subprocess.run([tool, "verify", "/pa", "/q", str(path)], capture_output=True).returncode != 0:
        raise BuildError(f"{path.name} was signed but Windows does not accept the signature (signtool verify /pa failed).")


def step_inno(version: str, app_dir: Path, out_dir: Path, assume_yes: bool) -> Path | None:
    log("8/9 Building the installer with Inno Setup…")
    iscc = find_iscc()
    if not iscc and IS_WIN and shutil.which("winget"):
        ans = "y" if assume_yes else (input("Inno Setup (the free installer builder) is not installed. Install it now with winget? [y/N] ").strip().lower()
                                      if sys.stdin and sys.stdin.isatty() else "n")
        if ans in ("y", "yes"):
            run(["winget", "install", "-e", "--id", "JRSoftware.InnoSetup", "--accept-package-agreements", "--accept-source-agreements"])
            iscc = find_iscc()
    if not iscc:
        log("      Inno Setup was not found. Install it from https://jrsoftware.org/isdl.php and run this again.")
        log("      (The portable zip is ready; only the installer .exe was skipped.)")
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    extra = []
    signing = sign_command()
    if signing:                                        # 0.66: the uninstaller is signed too (Inno's SignTool)
        extra = [f"/Sgadaysign={signing.replace('{file}', '$f')}", "/DSignIt=1"]
    r = run([iscc, *inno_defines(version, app_dir, out_dir), *extra, "packaging/gaday.iss"])
    exe = out_dir / f"{SETUP_BASE}-Setup-{version}.exe"
    if r.returncode != 0 or not exe.exists():
        raise BuildError("Inno Setup failed. The messages above say why.")
    return exe


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the Gaday installer")
    ap.add_argument("--skip-installer", action="store_true", help="stop after the program folder and portable zip")
    ap.add_argument("--yes", action="store_true", help="install Inno Setup via winget without asking")
    ap.add_argument("--python", help="Python to build with (default: .venv)")
    ap.add_argument("--nuitka", action="store_true", help="compile to machine code with Nuitka instead of PyInstaller "
                    "(much harder to read back or crack; slower to build)")
    a = ap.parse_args(argv)
    try:
        version = read_version()
        if not vendor_key_ok():
            raise BuildError("This copy has no vendor key, so the program would accept no license. Run "
                             "vendor\\license_maker.bat use-key (it writes your public key into this copy; after each new "
                             "version), then build again. Only the very first time, when you have no key yet: init.")
        build_dir, dist_dir = ROOT / "build", ROOT / "dist"
        log(f"Building {PRODUCT} {version}")
        py = pick_python(a.python)
        step_tools(py)
        step_icon(py)
        app_dir = step_nuitka(py, version, build_dir, dist_dir) if a.nuitka else step_pyinstaller(py, version, build_dir, dist_dir)
        step_vc_runtime(app_dir)
        step_selftest(app_dir, build_dir)
        step_launch_test(app_dir)
        signing = sign_command()
        log("6/9 Code signing…" + ("" if signing else " skipped (no GADAY_SIGN_THUMBPRINT or GADAY_SIGN_CMD set; Windows "
                                                      "will show a SmartScreen warning)"))
        if signing:
            sign(app_dir / EXE_NAME)
        log("7/9 Portable zip…")
        zip_path = make_portable_zip(app_dir, dist_dir / f"{SETUP_BASE}-{version}-portable.zip")
        outputs = [zip_path]
        if not a.skip_installer:
            exe = step_inno(version, app_dir, dist_dir / "installer", a.yes)
            if exe:
                sign(exe)
                outputs.insert(0, exe)
        log("9/9 Checksums")
        for f in outputs:
            digest = sha256(f)
            Path(str(f) + ".sha256").write_text(f"{digest}  {f.name}\n", encoding="utf-8")
            log(f"      {f.name}  {f.stat().st_size / 1e6:.0f} MB  sha256 {digest[:16]}…")
        log("DONE. Files are in " + str(dist_dir))
        if IS_WIN and sys.stdin and sys.stdin.isatty():
            os.startfile(str(outputs[0].parent))      # type: ignore[attr-defined]
        return 0
    except BuildError as e:
        log("FAILED: " + str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
