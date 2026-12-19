"""Official-route Ollama installation (Windows).

Downloads OllamaSetup.exe from ollama.com (Ollama's documented Windows installer;
it installs per-user and needs no administrator rights), verifies its Authenticode
signature, runs it, then confirms Ollama is actually reachable. We never bundle or
redistribute Ollama, and nothing here runs without the caller having obtained consent.

Not exercised against the real installer in CI: see docs/STATUS.md.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Callable

import httpx

from app.winproc import no_window

from .errors import GenerationCancelled, GadayError
from .ollama_client import OllamaClient, find_ollama_executable

INSTALLER_URL = "https://ollama.com/download/OllamaSetup.exe"
MIN_INSTALLER_BYTES = 5 * 1024 * 1024        # a real installer is far larger; guards HTML error pages
MAX_INSTALLER_BYTES = 2 * 1024 ** 3


class InstallerError(GadayError):
    pass


@dataclass(frozen=True)
class SignatureResult:
    checked: bool
    valid: bool
    signer: str = ""
    detail: str = ""
    status: str = ""          # Authenticode status word, e.g. Valid / NotSigned / HashMismatch


def download_installer(
    dest: Path | None = None, *, url: str = INSTALLER_URL, http: httpx.Client | None = None,
    on_progress: Callable[[int, int | None], None] | None = None, cancel: Event | None = None,
) -> Path:
    """Stream the installer to disk; reject anything that is not a plausible Windows executable."""
    dest = dest or Path(tempfile.mkdtemp(prefix="gaday-")) / "OllamaSetup.exe"
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(".part")
    own = http is None
    http = http or httpx.Client(timeout=httpx.Timeout(30.0, read=60.0), follow_redirects=True)
    try:
        with http.stream("GET", url) as r:
            if r.status_code != 200:
                raise InstallerError(f"Download failed: HTTP {r.status_code} from {url}")
            total = int(r.headers["content-length"]) if r.headers.get("content-length", "").isdigit() else None
            done, first = 0, True
            with part.open("wb") as f:
                for chunk in r.iter_bytes(1 << 16):
                    if cancel is not None and cancel.is_set():
                        raise GenerationCancelled()
                    if first:
                        first = False
                        if not chunk.startswith(b"MZ"):
                            raise InstallerError("The downloaded file is not a Windows executable; refusing to run it.")
                    f.write(chunk)
                    done += len(chunk)
                    if done > MAX_INSTALLER_BYTES:
                        raise InstallerError("Download is unexpectedly large; aborting.")
                    if on_progress:
                        on_progress(done, total)
        if done < MIN_INSTALLER_BYTES:
            raise InstallerError(f"Downloaded file is only {done} bytes; this is not the Ollama installer.")
        if total is not None and done != total:
            raise InstallerError("Download was incomplete.")
        part.replace(dest)
        return dest
    except httpx.HTTPError as e:
        raise InstallerError(f"Could not download the installer: {e}") from e
    finally:
        if own:
            http.close()
        if part.exists():
            part.unlink(missing_ok=True)


# The path is passed through an environment variable, NOT as an argument: with
# `powershell -Command <script> <arg>` the extra argument is appended to the command text and
# $args stays empty, which made the first version of this check silently print nothing.
_SIG_SCRIPT = (
    "$ErrorActionPreference = 'Stop'; "
    "$s = Get-AuthenticodeSignature -LiteralPath $env:GADAY_SIG_PATH; "
    "$o = [ordered]@{ Status = [string]$s.Status; Message = [string]$s.StatusMessage; Subject = '' }; "
    "if ($s.SignerCertificate) { $o.Subject = [string]$s.SignerCertificate.Subject }; "
    "$o | ConvertTo-Json -Compress"
)


def verify_signature(path: Path, run: Callable = subprocess.run) -> SignatureResult:
    """Windows Authenticode check via PowerShell. Elsewhere: reported as not checked."""
    if sys.platform != "win32":
        return SignatureResult(False, False, detail="Signature check is only available on Windows.")
    env = {**os.environ, "GADAY_SIG_PATH": str(path)}
    try:
        out = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _SIG_SCRIPT],
                  capture_output=True, text=True, timeout=90, env=env, creationflags=no_window())
    except (OSError, subprocess.SubprocessError) as e:
        return SignatureResult(False, False, detail=f"Could not start PowerShell to verify the signature: {e}")
    stdout = getattr(out, "stdout", "") or ""
    m = re.search(r"\{.*\}", stdout, re.DOTALL)          # tolerate BOMs / stray lines around the JSON
    try:
        data = json.loads(m.group(0)) if m else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        err = (getattr(out, "stderr", "") or "").strip().replace("\n", " ")[:200]
        return SignatureResult(False, False, detail=f"PowerShell returned no signature information "
                                                    f"(exit {getattr(out, 'returncode', '?')}). {err}".strip())
    status = data.get("Status")
    detail = f"Authenticode status: {status}"
    if status != "Valid" and data.get("Message"):
        detail += f" ({data['Message']})"
    return SignatureResult(True, status == "Valid", data.get("Subject") or "", detail, str(status or ""))


def run_installer(path: Path, *, silent: bool = True, timeout: float = 900.0, run: Callable = subprocess.run) -> int:
    """Run the Inno Setup installer. Silent mode still shows a progress window; no admin needed."""
    args = [str(path)] + (["/SILENT", "/NORESTART"] if silent else [])
    try:
        return run(args, timeout=timeout).returncode
    except (OSError, subprocess.SubprocessError) as e:
        raise InstallerError(f"Could not run the installer: {e}") from e


def install_ollama(
    *, client: OllamaClient | None = None, on_status: Callable[[str], None] = lambda s: None,
    on_progress: Callable[[int, int | None], None] | None = None, cancel: Event | None = None,
    silent: bool = True, require_valid_signature: bool = True,
    download=download_installer, verify=verify_signature, runner=run_installer, wait_seconds: float = 30.0,
) -> str:
    """Full flow. Returns the path of the installed executable. Raises InstallerError on any failure."""
    if sys.platform != "win32" and download is download_installer:
        raise InstallerError("Automatic Ollama installation is only supported on Windows. "
                             "Install it from https://ollama.com/download.")
    client = client or OllamaClient()
    on_status("Downloading the official Ollama installer…")
    path = download(on_progress=on_progress, cancel=cancel)
    try:
        on_status("Verifying the installer's digital signature…")
        sig = verify(path)
        if require_valid_signature and not (sig.checked and sig.valid):
            raise InstallerError(f"The installer's signature could not be confirmed ({sig.detail}). "
                                 "It was not run. Download Ollama manually from https://ollama.com/download.")
        on_status("Installing Ollama (this takes a minute)…")
        code = runner(path, silent=silent)
        if code != 0 and silent:
            on_status("Silent install did not finish; opening the normal installer…")
            code = runner(path, silent=False)
        if code != 0:
            raise InstallerError(f"The Ollama installer exited with code {code}.")
    finally:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    on_status("Starting Ollama…")
    exe = find_ollama_executable()
    deadline = time.monotonic() + wait_seconds
    while exe is None and time.monotonic() < deadline:     # PATH/file may appear a moment after setup exits
        time.sleep(0.5)
        exe = find_ollama_executable()
    if exe is None:
        raise InstallerError("The installer finished but Ollama was not found. Try restarting your PC, then retry.")
    if not client.start_service():
        raise InstallerError("Ollama was installed but did not start. Open it from the Start menu, then retry.")
    on_status("Ollama is ready.")
    return exe
