"""Build Gaday DevGuide (the gdg package): its own program and its own installer, separate from Gaday AI.

    python scripts/build_gdg.py                    # full build -> dist/installer/GadayDevGuide-Setup-<version>.exe
    python scripts/build_gdg.py --skip-installer   # just the program folder + portable zip
    python scripts/build_gdg.py --yes              # install Inno Setup via winget without asking

Steps: 1 build tools  2 PyInstaller (packaging/gdg.spec)  3 Visual C++ runtime next to the program (Windows)
       4 SELF-CHECK the packaged program (--check)  5 optional code signing  6 portable zip
       7 installer with Inno Setup (packaging/gdg.iss, no licence page)  8 SHA-256 checksums.
A failed check stops the build. DevGuide needs no licence key, so the vendor key is not checked.
Code signing works as for Gaday AI (GADAY_SIGN_THUMBPRINT or GADAY_SIGN_CMD).
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_windows as B

ROOT = B.ROOT
IS_WIN = B.IS_WIN
PRODUCT = "Gaday DevGuide"
DIST_NAME = "Gaday DevGuide"                     # dist\Gaday DevGuide\Gaday DevGuide.exe
EXE_NAME = DIST_NAME + (".exe" if IS_WIN else "")
SETUP_BASE = "GadayDevGuide"


def read_version(root: Path = ROOT) -> str:
    import re
    text = (root / "gdg" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([\d.]+)"', text)
    if not m:
        raise B.BuildError("gdg/__init__.py has no __version__.")
    return m.group(1)


def inno_defines(version: str, app_dir: Path, out_dir: Path) -> list[str]:
    return [f"/DAppVersion={version}", f"/DSourceDir={app_dir}", f"/DOutputDir={out_dir}"]


def check_dist(app_dir: Path) -> list[str]:
    problems = []
    if not (app_dir / EXE_NAME).is_file():
        problems.append(f"{EXE_NAME} is missing")
    internal = app_dir / "_internal" if (app_dir / "_internal").is_dir() else app_dir
    for rel in ("assets/gdg_logo.png", "assets/gdg.ico", "app/i18n/ru.json", "app/i18n/ko.json"):
        if not (internal / rel).is_file():
            problems.append(f"{rel} is missing")
    for bad in ("vendor", "LICENSE_KEYS", "issued_licenses.csv"):
        if any(p.name == bad for p in internal.rglob(bad)):
            problems.append(f"{bad} must not be in DevGuide")
    return problems


def step_pyinstaller(py: Path, version: str, build_dir: Path, dist_dir: Path) -> Path:
    B.log("2/8 Packaging with PyInstaller…")
    build_dir.mkdir(parents=True, exist_ok=True)
    vf = build_dir / "gdg_version_info.txt"
    info = B.version_info_text(version, product=PRODUCT)
    info = (info.replace(f"'InternalName', '{B.DIST_NAME}'", f"'InternalName', '{DIST_NAME}'")
            .replace(f"'OriginalFilename', '{B.DIST_NAME}.exe'", f"'OriginalFilename', '{DIST_NAME}.exe'"))
    vf.write_text(info, encoding="utf-8")
    shutil.rmtree(dist_dir / DIST_NAME, ignore_errors=True)
    r = B.run([py, "-m", "PyInstaller", "packaging/gdg.spec", "--noconfirm", "--clean",
               "--distpath", dist_dir, "--workpath", build_dir / "pyinstaller_gdg"],
              env={**os.environ, "GDG_VERSION_FILE": str(vf), "GDG_EXE_BASE": DIST_NAME})
    if r.returncode != 0:
        raise B.BuildError("PyInstaller failed. The messages above say why.")
    app_dir = dist_dir / DIST_NAME
    problems = check_dist(app_dir)
    if problems:
        raise B.BuildError("The packaged program is incomplete: " + "; ".join(problems))
    return app_dir


def step_check(app_dir: Path, build_dir: Path) -> None:
    B.log("4/8 Self-check of the packaged program…")
    report = build_dir / "gdg_check.txt"
    report.unlink(missing_ok=True)
    env = {**os.environ, "GDG_DATA_DIR": str(build_dir / "gdg_check_data")}
    try:
        r = subprocess.run([str(app_dir / EXE_NAME), "--check", str(report)], env=env, timeout=300)
    except subprocess.TimeoutExpired as e:
        raise B.BuildError("The self-check did not finish in 5 minutes.") from e
    text = report.read_text(encoding="utf-8") if report.is_file() else ""
    if r.returncode != 0 or "RESULT: ALL CHECKS PASSED" not in text:
        raise B.BuildError("The packaged program failed its self-check:\n" + (text or f"exit code {r.returncode}"))
    B.log("      all checks passed")


def make_portable_zip(app_dir: Path, out_zip: Path) -> Path:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(app_dir.rglob("*")):
            if f.is_file():
                z.write(f, Path(PRODUCT) / f.relative_to(app_dir))
    return out_zip


def step_inno(version: str, app_dir: Path, out_dir: Path, assume_yes: bool) -> Path | None:
    B.log("7/8 Building the installer with Inno Setup…")
    iscc = B.find_iscc()
    if not iscc and IS_WIN and shutil.which("winget"):
        ans = "y" if assume_yes else (input("Inno Setup is not installed. Install it now with winget? [y/N] ").strip().lower()
                                      if sys.stdin and sys.stdin.isatty() else "n")
        if ans in ("y", "yes"):
            B.run(["winget", "install", "-e", "--id", "JRSoftware.InnoSetup", "--accept-package-agreements",
                   "--accept-source-agreements"])
            iscc = B.find_iscc()
    if not iscc:
        B.log("      Inno Setup was not found. Install it from https://jrsoftware.org/isdl.php and run this again.")
        B.log("      (The portable zip is ready; only the installer .exe was skipped.)")
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    extra = []
    signing = B.sign_command()
    if signing:
        extra = [f"/Sgadaysign={signing.replace('{file}', '$f')}", "/DSignIt=1"]
    r = B.run([iscc, *inno_defines(version, app_dir, out_dir), *extra, "packaging/gdg.iss"])
    exe = out_dir / f"{SETUP_BASE}-Setup-{version}.exe"
    if r.returncode != 0 or not exe.exists():
        raise B.BuildError("Inno Setup failed. The messages above say why.")
    return exe


def pick_python(explicit: str | None) -> Path:
    """The Python to build with: --python, else .venv; without one, Gaday AI's setup makes it (in Gaday AI's tree), or
    in DevGuide's own repository a .venv is made here with requirements.txt."""
    if explicit or (ROOT / "scripts" / "bootstrap.py").is_file():
        return B.pick_python(explicit)
    venv = ROOT / ".venv" / ("Scripts/python.exe" if IS_WIN else "bin/python")
    if not venv.exists():
        B.log("No .venv found; making one and installing requirements.txt (a few minutes)…")
        if B.run([sys.executable, "-m", "venv", ".venv"]).returncode != 0 or \
                B.run([venv, "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", "requirements.txt"]).returncode != 0:
            raise B.BuildError("Could not make the .venv. Check your internet connection and Python (3.11 or newer).")
    return venv


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build the Gaday DevGuide installer")
    ap.add_argument("--skip-installer", action="store_true", help="stop after the program folder and portable zip")
    ap.add_argument("--yes", action="store_true", help="install Inno Setup via winget without asking")
    ap.add_argument("--python", help="Python to build with (default: .venv)")
    a = ap.parse_args(argv)
    try:
        version = read_version()
        build_dir, dist_dir = ROOT / "build", ROOT / "dist"
        B.log(f"Building {PRODUCT} {version}")
        py = pick_python(a.python)
        B.step_tools(py)
        if not (ROOT / "assets" / "gdg.ico").is_file():
            B.run([py, "tools/make_devguide_logo.py"])
        app_dir = step_pyinstaller(py, version, build_dir, dist_dir)
        B.step_vc_runtime(app_dir)
        step_check(app_dir, build_dir)
        signing = B.sign_command()
        B.log("5/8 Code signing…" + ("" if signing else " skipped (no GADAY_SIGN_THUMBPRINT or GADAY_SIGN_CMD set; "
                                                        "Windows will show a SmartScreen warning)"))
        if signing:
            B.sign(app_dir / EXE_NAME)
        B.log("6/8 Portable zip…")
        zip_path = make_portable_zip(app_dir, dist_dir / f"{SETUP_BASE}-{version}-portable.zip")
        outputs = [zip_path]
        if not a.skip_installer:
            exe = step_inno(version, app_dir, dist_dir / "installer", a.yes)
            if exe:
                B.sign(exe)
                outputs.insert(0, exe)
        B.log("8/8 Checksums")
        for f in outputs:
            digest = B.sha256(f)
            Path(str(f) + ".sha256").write_text(f"{digest}  {f.name}\n", encoding="utf-8")
            B.log(f"      {f.name}  {f.stat().st_size / 1e6:.0f} MB  sha256 {digest[:16]}…")
        B.log("DONE. Files are in " + str(dist_dir))
        if IS_WIN and sys.stdin and sys.stdin.isatty():
            os.startfile(str(outputs[0].parent))      # type: ignore[attr-defined]
        return 0
    except B.BuildError as e:
        B.log("FAILED: " + str(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
