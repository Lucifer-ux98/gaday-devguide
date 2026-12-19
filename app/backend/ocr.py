"""Text recognition (OCR) for scanned pages. Everything runs on this PC; nothing is uploaded.

Two engines share one small interface (``Recognizer.recognize(png_bytes) -> OcrPage``):

* ``TesseractEngine``: the Tesseract program (free; Korean and English by default). Fast and reports a confidence per page.
* ``VisionEngine``: a vision-capable model you already run in Ollama. Slower, no confidence, but needs nothing extra installed.

Pages are rendered with pdfium (``pypdfium2``). Results always say how sure the engine was, because OCR is never perfect:
a wrong digit in a contract or an invoice is exactly the mistake that matters.
"""
from __future__ import annotations

import base64
import io
import re
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Callable, Iterator, Protocol

from .errors import GadayError, GenerationCancelled

DEFAULT_LANGS = ("kor", "eng")
RENDER_DPI = 300
MAX_RENDER_SIDE = 4600            # pixels; keeps memory and time bounded on huge pages
LOW_CONFIDENCE = 60.0             # pages below this are called out to the user
MIN_PAGE_CHARS = 20               # a PDF page with less text than this is treated as an image
SIDECAR_SUFFIX = ".ocr.json"
SIDECAR_VERSION = 1


class OcrError(GadayError):
    """Text recognition could not be done; the message is written for the end user."""


@dataclass
class OcrPage:
    text: str
    confidence: float | None = None       # 0-100 average over recognised words; None if the engine does not say
    words: int = 0


class Recognizer(Protocol):
    name: str

    def recognize(self, image_png: bytes, cancel: Event | None = None) -> OcrPage: ...


# --------------------------------------------------------------------------- tesseract

def find_tesseract() -> str | None:
    """The Tesseract program: GADAY_TESSERACT, then PATH, then the places its Windows installer uses."""
    env = os.environ.get("GADAY_TESSERACT")
    if env and Path(env).is_file():
        return env
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    if sys.platform == "win32":
        bases = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramW6432"),
                 str(Path(os.environ["LOCALAPPDATA"]) / "Programs") if os.environ.get("LOCALAPPDATA") else None]
        for b in bases:
            if b:
                c = Path(b) / "Tesseract-OCR" / "tesseract.exe"
                if c.is_file():
                    return str(c)
    return None


def _no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _kill_tree(proc: subprocess.Popen) -> None:
    """Stop a program and everything it started (a child that keeps the output pipe open would otherwise block us)."""
    try:
        import psutil
        try:
            for child in psutil.Process(proc.pid).children(recursive=True):
                try:
                    child.kill()
                except psutil.Error:
                    pass
        except psutil.Error:
            pass
    except ImportError:  # pragma: no cover - psutil is a requirement
        pass
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        pass


def run_quietly(cmd: list[str], *, timeout: float, cancel: Event | None = None, env: dict | None = None) -> tuple[int, str, str]:
    """Run a program without a console window; stop it if ``cancel`` is set or the time runs out."""
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_no_window(),
                                env=env)
    except OSError as e:
        raise OcrError(f"Could not start '{Path(cmd[0]).name}': {e.strerror or e}") from e
    start = time.monotonic()
    while True:
        try:
            out, err = proc.communicate(timeout=0.2)
            return proc.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
        except subprocess.TimeoutExpired:
            pass
        if cancel is not None and cancel.is_set():
            _kill_tree(proc)
            raise GenerationCancelled("cancelled")
        if time.monotonic() - start > timeout:
            _kill_tree(proc)
            raise OcrError(f"Text recognition took longer than {int(timeout)} seconds and was stopped.")


def parse_tsv(tsv: str) -> OcrPage:
    """Tesseract's TSV output -> text in reading order (blank line between paragraphs) and the mean word confidence."""
    lines: list[str] = []
    confs: list[float] = []
    words_in_line: list[str] = []
    key = None          # (block, paragraph, line)
    last_par = None
    for row in tsv.splitlines()[1:]:
        cols = row.split("\t", 11)
        if len(cols) < 12 or cols[0] != "5":
            continue
        word = cols[11].strip()
        if not word:
            continue
        k = (cols[2], cols[3], cols[4])
        par = (cols[2], cols[3])
        if k != key:
            if words_in_line:
                lines.append(" ".join(words_in_line))
            if last_par is not None and par != last_par:
                lines.append("")
            words_in_line, key, last_par = [], k, par
        words_in_line.append(word)
        try:
            c = float(cols[10])
            if c >= 0:
                confs.append(c)
        except ValueError:
            pass
    if words_in_line:
        lines.append(" ".join(words_in_line))
    text = "\n".join(lines).strip()
    return OcrPage(text, (sum(confs) / len(confs)) if confs else None, len(confs))


class TesseractEngine:
    def __init__(self, exe: str | None = None, *, tessdata_dir: str | Path | None = None,
                 languages: tuple[str, ...] | list[str] = DEFAULT_LANGS, timeout: float = 180.0):
        self.exe = exe or find_tesseract()
        if not self.exe:
            raise OcrError("Tesseract is not installed.")
        self.tessdata_dir = str(tessdata_dir) if tessdata_dir else None
        self.wanted = tuple(languages)
        self.timeout = timeout
        self._available: list[str] | None = None

    def _cmd(self, *args: str) -> list[str]:
        cmd = [self.exe, *args]
        if self.tessdata_dir:
            cmd += ["--tessdata-dir", self.tessdata_dir]
        return cmd

    def available_languages(self) -> list[str]:
        if self._available is None:
            code, out, err = run_quietly(self._cmd("--list-langs"), timeout=30)
            if code != 0:
                raise OcrError(f"Tesseract did not start properly: {(err or out).strip()[:200]}")
            langs = [ln.strip() for ln in out.splitlines()[1:] if ln.strip() and not ln.startswith("Error")]
            self._available = [x for x in langs if x != "osd"]
        return self._available

    @property
    def languages(self) -> list[str]:
        """The wanted languages that are actually installed, in the wanted order."""
        have = set(self.available_languages())
        return [x for x in self.wanted if x in have]

    @property
    def missing_languages(self) -> list[str]:
        have = set(self.available_languages())
        return [x for x in self.wanted if x not in have]

    @property
    def name(self) -> str:
        try:
            return "Tesseract " + "+".join(self.languages)
        except OcrError:
            return "Tesseract"

    def recognize(self, image_png: bytes, cancel: Event | None = None) -> OcrPage:
        langs = self.languages
        if not langs:
            raise OcrError("Tesseract has none of the wanted languages installed (" + ", ".join(self.wanted) + ").")
        with tempfile.TemporaryDirectory(prefix="gaday_ocr_") as d:
            img = Path(d) / "page.png"
            img.write_bytes(image_png)
            cmd = self._cmd(str(img), "stdout", "-l", "+".join(langs), "-c", "tessedit_create_tsv=1")
            code, out, err = run_quietly(cmd, timeout=self.timeout, cancel=cancel)
        if code != 0:
            raise OcrError(f"Tesseract failed on a page: {(err or out).strip()[:200]}")
        return parse_tsv(out)


# --------------------------------------------------------------------------- vision model

VISION_PROMPT = ("Transcribe all the text in this image exactly as it is written, in reading order, in its original language. "
                 "Output only the transcription, nothing else. If there is no text, output nothing.")


FORMULA_PROMPT = (
    "Transcribe this page of a document exactly, in reading order and in its original language. Write every mathematical "
    "formula in LaTeX: inline ones between $ and $, displayed ones between $$ and $$, keeping every symbol, index, "
    "superscript, fraction, sum and equation number as printed. Keep tables as Markdown tables. Output only the "
    "transcription, nothing else.")
FORMULA_MARK = "formula page(s)"          # in a document's warnings: formulas that were not read by a vision model yet
_MATH_CHARS = re.compile(r"[\U0001D400-\U0001D7FF∑∏∫√∂∇≤≥≈≠±∞∈∉⊂⊆∪∩→⇒↦αβγδεζηθλμνξπρστφχψωΓΔΘΛΞΠΣΦΨΩ]")


def formula_pages(page_texts: list[tuple[int, str]], min_hits: int = 8) -> list[int]:
    """0.70.4: pages whose extracted text is mostly broken maths (letters like 𝑥, sums, roots, Greek): read them again
    as pictures so the formulas come out whole."""
    out = []
    for no, t in page_texts:
        hits = len(_MATH_CHARS.findall(t or ""))
        if hits >= min_hits and hits >= 0.01 * max(1, len(t or "")):
            out.append(no)
    return out


class VisionEngine:
    """Reads a page with a vision-capable Ollama model. No confidence is available."""

    def __init__(self, client, model: str, prompt: str = VISION_PROMPT, num_ctx: int = 4096):
        self.client, self.model, self.prompt, self.num_ctx = client, model, prompt, num_ctx
        self.name = f"vision model {model}"

    def recognize(self, image_png: bytes, cancel: Event | None = None) -> OcrPage:
        if cancel is not None and cancel.is_set():
            raise GenerationCancelled("cancelled")
        msg = {"role": "user", "content": self.prompt, "images": [base64.b64encode(image_png).decode()]}
        parts: list[str] = []
        try:
            for c in self.client.chat_stream(self.model, [msg], options={"temperature": 0, "num_ctx": self.num_ctx}, cancel=cancel):
                parts.append(c.content)
        except GenerationCancelled:
            raise
        except GadayError as e:
            raise OcrError(f"The vision model could not read a page: {e}") from e
        text = "".join(parts).strip()
        return OcrPage(text, None, len(text.split()))


# --------------------------------------------------------------------------- pages and images

def _png_bytes(img) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=False)
    return buf.getvalue()


def render_pdf_pages(path: str | Path, pages: list[int], dpi: int = RENDER_DPI) -> Iterator[tuple[int, bytes]]:
    """Yield (page number starting at 1, grey PNG bytes) for the requested pages."""
    try:
        import pypdfium2 as pdfium
    except ImportError as e:  # pragma: no cover - listed in requirements.txt
        raise OcrError("Page rendering is not installed (run setup.bat again).") from e
    try:
        pdf = pdfium.PdfDocument(str(path))
    except Exception as e:
        raise OcrError(f"The PDF could not be opened for text recognition ({type(e).__name__}). It may be damaged or password-protected.") from e
    try:
        n = len(pdf)
        for pno in pages:
            if not 1 <= pno <= n:
                continue
            page = pdf[pno - 1]
            try:
                w, h = page.get_size()
                scale = min(dpi / 72.0, MAX_RENDER_SIDE / max(w, h, 1.0))
                bitmap = page.render(scale=scale)
                img = bitmap.to_pil().convert("L")
                yield pno, _png_bytes(img)
            finally:
                page.close()
    finally:
        pdf.close()


def image_file_to_png(path: str | Path) -> bytes:
    """A picture (photo of a page, screenshot) prepared for recognition: upright, grey, not larger than needed."""
    try:
        from PIL import Image, ImageOps
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if max(im.size) > MAX_RENDER_SIDE:
                im.thumbnail((MAX_RENDER_SIDE, MAX_RENDER_SIDE))
            return _png_bytes(im.convert("L"))
    except Exception as e:
        raise OcrError(f"'{Path(path).name}' could not be opened as a picture ({type(e).__name__}).") from e


# --------------------------------------------------------------------------- whole documents

@dataclass
class OcrResult:
    engine: str
    pages: dict[int, OcrPage] = field(default_factory=dict)
    failed: dict[int, str] = field(default_factory=dict)
    skipped: list[int] = field(default_factory=list)     # not attempted (page limit)
    formulas: dict[int, str] = field(default_factory=dict)  # 0.70.4: pages of formulas read whole by a vision model

    @property
    def mean_confidence(self) -> float | None:
        vals = [(p.confidence, max(1, p.words)) for p in self.pages.values() if p.confidence is not None]
        if not vals:
            return None
        return sum(c * w for c, w in vals) / sum(w for _, w in vals)

    @property
    def low_confidence_pages(self) -> list[int]:
        return sorted(n for n, p in self.pages.items() if p.confidence is not None and p.confidence < LOW_CONFIDENCE and p.text)


@dataclass
class OcrOptions:
    """What ``extract_text`` needs to read scanned pages. ``engine=None`` means "no OCR available"."""
    engine: Recognizer | None
    max_pages: int | None = 60
    progress: Callable[[int, int], None] | None = None
    cancel: Event | None = None
    formula: "Recognizer | None" = None          # 0.70.4: a vision model that writes the formulas of a page out
    max_formula_pages: int = 30


def ocr_pdf_pages(path: str | Path, page_numbers: list[int], engine: Recognizer, *, max_pages: int | None = None,
                  progress: Callable[[int, int], None] | None = None, cancel: Event | None = None) -> OcrResult:
    todo = list(page_numbers)
    skipped: list[int] = []
    if max_pages is not None and len(todo) > max_pages:
        todo, skipped = todo[:max_pages], todo[max_pages:]
    res = OcrResult(engine=getattr(engine, "name", "OCR"), skipped=skipped)
    consecutive_failures, first_error = 0, ""
    for i, (pno, png) in enumerate(render_pdf_pages(path, todo), 1):
        if cancel is not None and cancel.is_set():
            raise GenerationCancelled("cancelled")
        if progress:
            progress(i - 1, len(todo))
        try:
            res.pages[pno] = engine.recognize(png, cancel)
            consecutive_failures = 0
        except GenerationCancelled:
            raise
        except OcrError as e:
            res.failed[pno] = str(e)
            consecutive_failures += 1
            first_error = first_error or str(e)
            if consecutive_failures >= 3 and not res.pages:        # systemic: do not repeat the same error for every page
                raise OcrError(first_error) from e
    if progress:
        progress(len(todo), len(todo))
    return res


def ocr_image_file(path: str | Path, engine: Recognizer, cancel: Event | None = None) -> OcrPage:
    return engine.recognize(image_file_to_png(path), cancel)


# --------------------------------------------------------------------------- cache next to Gaday's private copy

def sidecar_path(pdf: str | Path) -> Path:
    p = Path(pdf)
    return p.with_name(p.name + SIDECAR_SUFFIX)


def write_sidecar(pdf: str | Path, res: OcrResult) -> None:
    """Remember recognised pages so follow-up questions and regenerations never repeat minutes of work.
    Only ever used for Gaday's own private copies of attachments, never next to a user's files."""
    p = Path(pdf)
    try:
        st = p.stat()
        data = {"v": SIDECAR_VERSION, "size": st.st_size, "mtime_ns": st.st_mtime_ns, "engine": res.engine,
                "pages": {str(n): {"t": pg.text, "c": pg.confidence, "w": pg.words} for n, pg in res.pages.items()},
                "failed": {str(n): m for n, m in res.failed.items()}, "skipped": res.skipped,
                "formulas": {str(n): t for n, t in res.formulas.items()}}
        sidecar_path(p).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def read_sidecar(pdf: str | Path) -> OcrResult | None:
    p = Path(pdf)
    try:
        st = p.stat()
        data = json.loads(sidecar_path(p).read_text(encoding="utf-8"))
        if data.get("v") != SIDECAR_VERSION or data.get("size") != st.st_size or data.get("mtime_ns") != st.st_mtime_ns:
            return None
        res = OcrResult(engine=str(data.get("engine", "OCR")))
        for n, d in (data.get("pages") or {}).items():
            res.pages[int(n)] = OcrPage(str(d.get("t", "")), d.get("c"), int(d.get("w", 0)))
        res.failed = {int(n): str(m) for n, m in (data.get("failed") or {}).items()}
        res.skipped = [int(n) for n in data.get("skipped") or []]
        res.formulas = {int(n): str(t) for n, t in (data.get("formulas") or {}).items()}
        return res
    except (OSError, ValueError, TypeError, AttributeError):
        return None


# --------------------------------------------------------------------------- status for the UI

@dataclass
class OcrStatus:
    engine: str | None                  # "tesseract" | "vision" | None
    ready: bool
    detail: str
    executable: str | None = None
    languages: list[str] = field(default_factory=list)
    missing_languages: list[str] = field(default_factory=list)


def tesseract_status(tessdata_dir: str | Path | None = None, wanted=DEFAULT_LANGS) -> OcrStatus:
    exe = find_tesseract()
    if not exe:
        return OcrStatus(None, False, "Tesseract (the text-recognition program) is not installed.")
    try:
        eng = TesseractEngine(exe, tessdata_dir=tessdata_dir, languages=wanted)
        have, missing = eng.languages, eng.missing_languages
    except OcrError as e:
        return OcrStatus("tesseract", False, str(e), executable=exe)
    if not have:
        return OcrStatus("tesseract", False, "Tesseract is installed but has no Korean or English language data.", exe, [], missing)
    if missing:
        return OcrStatus("tesseract", True, f"Ready for {', '.join(have)}. Missing: {', '.join(missing)}.", exe, have, missing)
    return OcrStatus("tesseract", True, f"Ready ({', '.join(have)}).", exe, have, [])
