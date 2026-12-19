"""Local text extraction for attached files. Nothing here touches the network.

Supported: plain text / code / data files, PDF (text layer, and scanned pages through OCR when an engine is given),
Word .docx, spreadsheets (summarised with computed statistics).
Not supported (reported honestly, never silently ignored): legacy .doc, password-protected PDFs.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .errors import GadayError
from .ocr import (MIN_PAGE_CHARS, OcrError, OcrOptions, OcrResult, ocr_image_file, ocr_pdf_pages, read_sidecar, write_sidecar)

MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_EXTRACT_CHARS = 3_000_000

TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html", ".htm", ".yaml", ".yml",
    ".ini", ".toml", ".cfg", ".log", ".rst", ".tex", ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".c", ".h",
    ".cpp", ".hpp", ".cs", ".go", ".rs", ".rb", ".php", ".swift", ".kt", ".sql", ".sh", ".bat", ".ps1", ".css",
}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
DOC_EXTS = TEXT_EXTS | {".pdf", ".docx", ".xlsx"}
TABLE_DIGEST_BYTES = 8 * 1024          # bigger CSV/TSV files are summarised with real statistics instead of pasted raw


class DocumentError(GadayError):
    """The file cannot be used; the message is written for the end user."""


@dataclass
class ExtractedDocument:
    name: str
    text: str
    pages: int | None = None
    warnings: list[str] = field(default_factory=list)
    page_texts: list[tuple[int | None, str]] = field(default_factory=list)    # (page number, text) when the format has pages
    ocr_pages: int = 0                                                          # pages read by text recognition
    ocr_confidence: float | None = None                                         # 0-100, average over recognised pages

    @property
    def chars(self) -> int:
        return len(self.text)


def classify(path: str | Path) -> str | None:
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOC_EXTS:
        return "document"
    return None


def _decode(data: bytes, warnings: list[str]) -> str:
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        raise DocumentError("This file looks like binary data, not text.")
    for enc in ("utf-8-sig", "utf-16") if data.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig",):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            pass
    try:                                              # common for Korean text saved by older Windows programs
        text = data.decode("cp949")
        warnings.append("Read as Korean (cp949) text.")
        return text
    except UnicodeDecodeError:
        warnings.append("The text encoding was not recognised; some characters may be wrong.")
        return data.decode("utf-8", errors="replace")


def _read_pdf(path: Path, warnings: list[str], ocr: OcrOptions | None = None, use_sidecar: bool = False
              ) -> tuple[str, int, list[tuple[int | None, str]], int, float | None]:
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError
    except ImportError as e:  # pragma: no cover - dependency is in requirements.txt
        raise DocumentError("PDF support is not installed (run setup.bat again).") from e
    raw: list[tuple[int, str]] = []
    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                raise DocumentError("This PDF is password-protected. Remove the password and try again.")
        total = 0
        for i, page in enumerate(reader.pages, 1):
            t = (page.extract_text() or "").strip()
            total += len(t)
            raw.append((i, t))
            if total > MAX_EXTRACT_CHARS:
                warnings.append(f"Stopped reading after page {i} (very long document).")
                break
        n = len(reader.pages)
    except DocumentError:
        raise
    except (PdfReadError, ValueError, OSError, KeyError, TypeError, AttributeError, RecursionError) as e:
        raise DocumentError(f"This PDF could not be read ({type(e).__name__}). It may be damaged.") from e

    candidates = [no for no, t in raw if len(t) < MIN_PAGE_CHARS]          # pages that are pictures of text (or blank)
    scanned_like = bool(candidates) and len(candidates) >= max(1, int(0.2 * len(raw)))
    found: dict[int, "object"] = {}
    failed: dict[int, str] = {}
    skipped: list[int] = []
    engine_name = ""
    if candidates:
        cached = read_sidecar(path) if use_sidecar else None
        if cached:
            found.update({k: v for k, v in cached.pages.items() if k in candidates})
            engine_name = cached.engine
        need = [c for c in candidates if c not in found]
        if need and ocr is not None and ocr.engine is not None:
            try:
                res = ocr_pdf_pages(path, need, ocr.engine, max_pages=ocr.max_pages, progress=ocr.progress, cancel=ocr.cancel)
            except OcrError as e:
                warnings.append(f"OCR could not be run: {e}")
            else:
                found.update(res.pages)
                failed, skipped, engine_name = res.failed, res.skipped, res.engine
                if use_sidecar:
                    write_sidecar(path, OcrResult(res.engine, dict(found), failed, skipped))
        elif need and scanned_like and not found:
            warnings.append(f"This PDF is a scan: {len(candidates)} of {len(raw)} pages have no selectable text. Reading it needs text "
                            "recognition (OCR). Set it up in Library → Text recognition, then attach the file again.")

    # 0.70.4: pages of formulas, which come out of the PDF as broken symbols, are read again as pictures by a vision model
    from .ocr import FORMULA_MARK, formula_pages
    maths = [no for no in formula_pages(raw) if no not in candidates]
    fread: dict[int, str] = {}
    side = read_sidecar(path) if (use_sidecar and maths) else None
    if side is not None:                                     # read when the file was attached: kept beside Gaday's copy
        fread = {n: t for n, t in side.formulas.items() if n in maths}
    fresh = False
    if maths and not fread and ocr is not None and ocr.formula is not None:
        todo = maths[:ocr.max_formula_pages]
        try:
            res = ocr_pdf_pages(path, todo, ocr.formula, progress=ocr.progress, cancel=ocr.cancel)
            fread = {n: pg.text.strip() for n, pg in res.pages.items() if pg.text.strip()}
            fresh = bool(fread)
        except OcrError as e:
            warnings.append(f"The formulas could not be read with the vision model: {e}")
        if fread:
            warnings.append(f"{len(fread)} page(s) with formulas were read by {getattr(ocr.formula, 'name', 'a vision model')} "
                            "so the formulas are whole (written in LaTeX).")
        if len(maths) > len(todo):
            warnings.append(f"{len(maths) - len(todo)} more {FORMULA_MARK} were read as plain text only (page limit).")
    elif maths and not fread:
        warnings.append(f"{len(maths)} {FORMULA_MARK} were read as plain text, so formulas may be broken. A vision model "
                        "(Models; Library → Text recognition) reads them whole.")
    if fresh and use_sidecar:
        prev = read_sidecar(path)
        keep = prev if prev is not None else OcrResult(engine_name or getattr(ocr.formula, "name", "vision model"))
        if found:
            keep.pages.update(found)
        keep.formulas.update(fread)
        write_sidecar(path, keep)
    parts: list[tuple[int | None, str]] = []
    ocr_used = 0
    for no, t in raw:
        if no in fread:
            parts.append((no, f"--- page {no} (formulas read from the picture) ---\n{fread[no]}"))
            continue
        pg = found.get(no) if no in candidates else None
        if pg is not None and pg.text.strip():
            ocr_used += 1
            parts.append((no, f"--- page {no} (OCR) ---\n{pg.text.strip()}"))
        else:
            parts.append((no, f"--- page {no} ---\n{t}" if t else f"--- page {no} (no text) ---"))
    confs = [(pg.confidence, max(1, pg.words)) for no, pg in found.items() if pg.confidence is not None and pg.text.strip()]
    mean_conf = (sum(c * w for c, w in confs) / sum(w for _, w in confs)) if confs else None
    if ocr_used:
        msg = f"OCR ({engine_name or 'text recognition'}) read {ocr_used} scanned page(s)"
        if mean_conf is not None:
            msg += f"; average confidence {mean_conf:.0f}%"
        warnings.append(msg + ". OCR can misread characters: check names, numbers and dates against the original.")
        low = sorted(no for no, pg in found.items() if pg.confidence is not None and pg.confidence < 60 and pg.text.strip())
        if low:
            warnings.append("OCR found these pages hard to read (confidence below 60%): " + ", ".join(map(str, low[:12])) + ("…" if len(low) > 12 else "") + ".")
    if candidates and ocr is not None and ocr.engine is not None and scanned_like and not ocr_used and not failed and not skipped:
        warnings.append(f"OCR ran on {len(candidates)} page(s) without selectable text but found no readable text. The pages may be "
                        "blank, upside down, or too faint or small to read.")
    if skipped:
        warnings.append(f"OCR read the first {len(found)} scanned pages only; {len(skipped)} more were not read (page limit for this step).")
    if failed:
        warnings.append(f"OCR could not read {len(failed)} page(s): " + ", ".join(map(str, sorted(failed)[:12])) + ".")
    return "\n\n".join(t for _, t in parts), n, parts, ocr_used, mean_conf


def _read_docx(path: Path) -> str:
    try:
        import docx
    except ImportError as e:  # pragma: no cover
        raise DocumentError("Word support is not installed (run setup.bat again).") from e
    try:
        d = docx.Document(str(path))
    except Exception as e:
        raise DocumentError(f"This Word file could not be read ({type(e).__name__}). It may be damaged or an old .doc.") from e
    out = [p.text for p in d.paragraphs if p.text.strip()]
    for ti, table in enumerate(d.tables, 1):
        out.append(f"[table {ti}]")
        for row in table.rows:
            out.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(out)


def _table_digest(path: Path, warnings: list[str]) -> str:
    """Real, computed statistics plus the first rows of a spreadsheet/CSV, so a model reasons from facts, not from a truncated paste."""
    try:
        from app.tools.data_profile import coerce_numeric_text, load_table, profile_dataframe, profile_to_markdown
        df, info = load_table(path)
        df, notes = coerce_numeric_text(df)
        prof = profile_dataframe(df, info.notes + notes)
    except Exception as e:
        raise DocumentError(f"'{path.name}' could not be read as a table: {str(e)[:150]}") from e
    warnings.append("summarised: it is a big table, so the model gets statistics computed from every row, plus the first rows in full.")
    return (f"TABLE SUMMARY of {path.name} (all figures below were computed from the complete file)\n\n{profile_to_markdown(prof, info)}\n\n"
            f"FIRST {min(15, len(df))} ROWS (CSV):\n{df.head(15).to_csv(index=False)}")


_LONE = re.compile(r"[\ud800-\udfff]")


def clean_text(text: str) -> str:
    """0.70.3 (LB1): text from some PDFs carries halves of characters (maths letters such as 𝐀 come out as two "surrogate"
    halves): joined back where both halves are there, dropped where one is alone. Saving such text failed with "'utf-8'
    codec can't encode character '\\ud835' … surrogates not allowed"."""
    if not text or not _LONE.search(text):
        return text
    joined = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return _LONE.sub("", joined).replace("\ufffd", "")


def extract_text(path: str | Path, ocr: OcrOptions | None = None, *, use_sidecar: bool = False,
                 max_bytes: int | None = None) -> ExtractedDocument:
    """Text of a document. ``ocr`` lets scanned PDF pages be read; ``use_sidecar`` reads/writes the OCR cache beside Gaday's
    private copy of an attachment (never use it on a user's own files); ``max_bytes`` overrides the size limit."""
    p = Path(path)
    if not p.is_file():
        raise DocumentError(f"The file '{p.name}' could not be found.")
    if classify(p) != "document":
        raise DocumentError(f"'{p.suffix or p.name}' files are not supported as documents.")
    limit = max_bytes or MAX_FILE_BYTES
    if p.stat().st_size > limit:
        raise DocumentError(f"'{p.name}' is larger than {limit // (1024 * 1024)} MB.")
    warnings: list[str] = []
    pages = None
    page_texts: list[tuple[int | None, str]] = []
    ocr_pages, ocr_conf = 0, None
    ext = p.suffix.lower()
    try:
        if ext == ".pdf":
            text, pages, page_texts, ocr_pages, ocr_conf = _read_pdf(p, warnings, ocr, use_sidecar)
        elif ext == ".docx":
            text = _read_docx(p)
        elif ext == ".xlsx" or (ext in (".csv", ".tsv") and p.stat().st_size > TABLE_DIGEST_BYTES):
            text = _table_digest(p, warnings)
        else:
            text = _decode(p.read_bytes(), warnings)
    except OSError as e:
        raise DocumentError(f"'{p.name}' could not be opened: {e.strerror or e}") from e
    text = clean_text(re.sub(r"\r\n?", "\n", text).replace("\x00", ""))
    page_texts = [(n, clean_text(t)) for n, t in page_texts]
    return ExtractedDocument(p.name, text, pages, warnings, page_texts, ocr_pages, ocr_conf)


def extract_image_text(path: str | Path, ocr: OcrOptions) -> ExtractedDocument:
    """Read the text in a picture (photo of a page, screenshot) with OCR."""
    p = Path(path)
    if ocr is None or ocr.engine is None:
        raise DocumentError("Reading text from pictures needs text recognition (OCR), which is not set up.")
    if not p.is_file():
        raise DocumentError(f"The file '{p.name}' could not be found.")
    try:
        pg = ocr_image_file(p, ocr.engine, ocr.cancel)
    except OcrError as e:
        raise DocumentError(str(e)) from e
    warnings = []
    if pg.text.strip():
        msg = f"OCR ({getattr(ocr.engine, 'name', 'text recognition')}) read this picture"
        if pg.confidence is not None:
            msg += f"; confidence {pg.confidence:.0f}%"
        warnings.append(msg + ". OCR can misread characters: check names, numbers and dates against the original.")
    return ExtractedDocument(p.name, pg.text, 1, warnings, [(1, pg.text)] if pg.text.strip() else [], 1 if pg.text.strip() else 0, pg.confidence)


_CLOSE = re.compile(r"</\s*document\s*>", re.IGNORECASE)


def document_block(name: str, text: str) -> str:
    """Wrap file text so the model can tell it apart from instructions; the file cannot close the wrapper."""
    safe_name = re.sub(r'["<>\n\r]', "_", name)[:120]
    return f'<document name="{safe_name}">\n{_CLOSE.sub("< /document>", text)}\n</document>'
