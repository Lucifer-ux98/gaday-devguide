"""Load a table and describe it. Every number here is computed by pandas/numpy; no language model is involved.

Handles what real files look like: CSV/TSV with unknown delimiter and encoding (UTF-8, UTF-16, Korean cp949, Latin-1),
Excel workbooks (any sheet), JSON; numbers stored as text ("1,234", "12%", "$5"); dates stored as text; empty columns.
"""
from __future__ import annotations

import csv
import math
import re
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore", category=UserWarning)
warnings.filterwarnings("ignore", category=FutureWarning)

ENCODINGS = ("utf-8-sig", "utf-16", "cp949", "latin-1")
MAX_ROWS = 2_000_000


class DataLoadError(Exception):
    """The file cannot be read as a table; the message is for the end user."""


@dataclass
class LoadInfo:
    path: str
    kind: str                     # csv | excel | json
    encoding: str | None = None
    delimiter: str | None = None
    sheet: str | None = None
    sheets: list[str] = field(default_factory=list)
    truncated: bool = False
    notes: list[str] = field(default_factory=list)


def _read_csv(path: Path, info: LoadInfo, max_rows: int) -> pd.DataFrame:
    raw = path.read_bytes()[:200_000]
    last: Exception | None = None
    for enc in ENCODINGS:
        try:
            sample = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        if enc == "utf-16" and not raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            continue                                   # only believe UTF-16 when it announces itself
        try:
            delim = csv.Sniffer().sniff(sample[:50_000], delimiters=",;\t|").delimiter
        except csv.Error:
            delim = "\t" if path.suffix.lower() == ".tsv" else ","
        try:
            df = pd.read_csv(path, encoding=enc, sep=delim, nrows=max_rows + 1, low_memory=False, skipinitialspace=True)
        except (UnicodeDecodeError, pd.errors.ParserError, pd.errors.EmptyDataError) as e:
            last = e
            continue
        info.encoding, info.delimiter = enc, delim
        if enc == "cp949":
            info.notes.append("Read as Korean (cp949) text.")
        return df
    raise DataLoadError(f"Could not read '{path.name}' as a table ({last or 'unknown format'}).")


def load_table(path: str | Path, sheet: str | int | None = None, max_rows: int = MAX_ROWS) -> tuple[pd.DataFrame, LoadInfo]:
    p = Path(path)
    if not p.is_file():
        raise DataLoadError(f"'{p.name}' was not found.")
    ext = p.suffix.lower()
    try:
        if ext in (".csv", ".tsv", ".txt"):
            info = LoadInfo(str(p), "csv")
            df = _read_csv(p, info, max_rows)
        elif ext in (".xlsx", ".xlsm"):
            info = LoadInfo(str(p), "excel")
            xl = pd.ExcelFile(p, engine="openpyxl")
            info.sheets = list(xl.sheet_names)
            chosen = info.sheets[sheet] if isinstance(sheet, int) else (sheet or info.sheets[0])
            if chosen not in info.sheets:
                raise DataLoadError(f"The workbook has no sheet named '{chosen}'. Sheets: {', '.join(info.sheets)}")
            info.sheet = chosen
            df = pd.read_excel(xl, sheet_name=chosen, nrows=max_rows + 1)
            if len(info.sheets) > 1:
                info.notes.append(f"The workbook has {len(info.sheets)} sheets; analysed '{chosen}'.")
        elif ext in (".json", ".jsonl"):
            info = LoadInfo(str(p), "json")
            df = pd.read_json(p, lines=(ext == ".jsonl"))
        else:
            raise DataLoadError(f"'{ext}' files are not supported. Use CSV, TSV, Excel (.xlsx) or JSON.")
    except DataLoadError:
        raise
    except Exception as e:
        raise DataLoadError(f"Could not read '{p.name}': {type(e).__name__}: {str(e)[:150]}") from e
    if len(df) > max_rows:
        df = df.iloc[:max_rows]
        info.truncated = True
        info.notes.append(f"Only the first {max_rows:,} rows were read.")
    df = df.dropna(axis=1, how="all")
    df.columns = [str(c).strip() for c in df.columns]
    seen: dict[str, int] = {}
    renamed = []
    for c in df.columns:
        k = seen.get(c, 0)
        seen[c] = k + 1
        renamed.append(c if k == 0 else f"{c}.{k}")
    if renamed != list(df.columns):
        info.notes.append("Duplicate column names were renamed (second copy gets .1, and so on).")
        df.columns = renamed
    if df.empty or df.shape[1] == 0:
        raise DataLoadError(f"'{p.name}' has no data rows.")
    return df, info


def _texty(s: pd.Series) -> bool:
    """Text column under either pandas representation (classic ``object`` or the newer string dtype)."""
    return s.dtype == object or pd.api.types.is_string_dtype(s)


_NUMTEXT = re.compile(r"^\s*[-+]?[$€£₩¥]?\s*[\d.,\s]+%?\s*$")


def coerce_numeric_text(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Columns of numbers stored as text ("1,234", "12%", "$5") become numbers. Reported, never silent."""
    notes, out = [], df.copy()
    for c in out.columns:
        s = out[c]
        if not _texty(s):
            continue
        vals = s.dropna().astype(str)
        if len(vals) < 3 or not vals.map(lambda v: bool(_NUMTEXT.match(v))).mean() >= 0.95:
            continue
        cleaned = s.astype(str).str.replace(r"[$€£₩¥%\s]", "", regex=True).str.replace(",", "", regex=False)
        num = pd.to_numeric(cleaned.where(s.notna()), errors="coerce")
        if num.notna().sum() >= 0.95 * s.notna().sum():
            out[c] = num
            pct = " (a % sign was removed)" if vals.str.contains("%").any() else ""
            notes.append(f"'{c}' held numbers stored as text and was converted to numbers{pct}.")
    return out, notes


def _num(x) -> float | None:
    try:
        f = float(x)
    except (TypeError, ValueError):
        return None
    return None if (math.isnan(f) or math.isinf(f)) else f


@dataclass
class ColumnProfile:
    name: str
    kind: str                     # numeric | integer | boolean | datetime | categorical | text | id | constant
    dtype: str
    n_missing: int
    pct_missing: float
    n_unique: int
    examples: list[str]
    stats: dict = field(default_factory=dict)
    outliers: dict | None = None
    top: list[tuple[str, int]] = field(default_factory=list)


@dataclass
class DatasetProfile:
    rows: int
    cols: int
    memory_mb: float
    duplicate_rows: int
    missing_cells_pct: float
    columns: list[ColumnProfile]
    correlations: list[dict]
    collinear: list[dict]
    warnings: list[str]
    notes: list[str]

    def column(self, name: str) -> ColumnProfile:
        return next(c for c in self.columns if c.name == name)

    def to_dict(self) -> dict:
        return asdict(self)


def _looks_like_datetime(s: pd.Series) -> bool:
    vals = s.dropna().astype(str).head(200)
    if len(vals) < 3 or not vals.str.contains(r"[-/:]").mean() > 0.9:
        return False
    parsed = pd.to_datetime(vals, errors="coerce")
    return parsed.notna().mean() >= 0.9


def _classify(name: str, s: pd.Series, n: int) -> str:
    nn = s.dropna()
    nun = nn.nunique()
    if nun <= 1:
        return "constant"
    if pd.api.types.is_bool_dtype(s):
        return "boolean"
    if pd.api.types.is_datetime64_any_dtype(s):
        return "datetime"
    if pd.api.types.is_numeric_dtype(s):
        integer_like = pd.api.types.is_integer_dtype(s) or bool((nn % 1 == 0).all())
        by_name = bool(re.search(r"(^|[_\s])(id|no|num|number|code|index|idx)($|[_\s])", name, re.I))
        counter = nn.is_monotonic_increasing and len(nn) > 1 and bool((nn.diff().dropna() == 1).all())     # 1, 2, 3, ...
        if integer_like and n >= 20 and nun / max(1, len(nn)) >= 0.98 and (by_name or counter):
            return "id"
        if nun == 2 and set(nn.unique()) <= {0, 1}:
            return "boolean"
        return "integer" if integer_like else "numeric"
    strs = nn.astype(str)
    if set(strs.str.lower().unique()) <= {"true", "false", "yes", "no", "y", "n", "t", "f"}:
        return "boolean"
    if _looks_like_datetime(s):
        return "datetime"
    if nun / max(1, len(nn)) >= 0.98 and n >= 20 and re.search(r"(^|[_\s])(id|no|code|key)($|[_\s])", name, re.I):
        return "id"
    if nun <= max(50, int(0.05 * n)) or nun <= 12:
        return "categorical"
    return "text"


def profile_dataframe(df: pd.DataFrame, notes: list[str] | None = None) -> DatasetProfile:
    n = len(df)
    cols, warns = [], []
    num_cols = []
    for c in df.columns:
        s = df[c]
        kind = _classify(c, s, n)
        nn = s.dropna()
        miss = int(s.isna().sum())
        examples = [str(v)[:40] for v in nn.drop_duplicates().head(3).tolist()]
        cp = ColumnProfile(c, kind, str(s.dtype), miss, round(100 * miss / n, 2) if n else 0.0, int(nn.nunique()), examples)
        if kind in ("numeric", "integer"):
            num_cols.append(c)
            q1, med, q3 = (_num(x) for x in nn.quantile([0.25, 0.5, 0.75]))
            cp.stats = {"mean": _num(nn.mean()), "std": _num(nn.std()), "min": _num(nn.min()), "q1": q1, "median": med, "q3": q3,
                        "max": _num(nn.max()), "skew": _num(nn.skew()) if len(nn) > 2 else None,
                        "zeros": int((nn == 0).sum()), "negative": int((nn < 0).sum())}
            if q1 is not None and q3 is not None and q3 > q1:
                iqr = q3 - q1
                lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
                mad = float((nn - nn.median()).abs().median())
                robust = int((0.6745 * (nn - nn.median()).abs() / mad > 3.5).sum()) if mad > 0 else 0
                cp.outliers = {"iqr_low": _num(lo), "iqr_high": _num(hi), "n_iqr": int(((nn < lo) | (nn > hi)).sum()), "n_robust_z": robust}
        elif kind in ("categorical", "boolean"):
            vc = nn.astype(str).value_counts().head(5)
            cp.top = [(str(k), int(v)) for k, v in vc.items()]
        elif kind == "datetime":
            parsed = pd.to_datetime(nn, errors="coerce")
            cp.stats = {"min": str(parsed.min())[:19], "max": str(parsed.max())[:19]}
        cols.append(cp)
        if cp.pct_missing > 30:
            warns.append(f"'{c}' is {cp.pct_missing:.0f}% empty.")
        if kind == "constant":
            warns.append(f"'{c}' has the same value in every row, so it carries no information.")
        if kind == "id":
            warns.append(f"'{c}' looks like an identifier (unique per row); it is left out of statistics and models.")
        if s.dtype == object and kind not in ("boolean", "datetime"):      # mixed types only occur in classic object columns
            types = nn.map(lambda v: type(v).__name__).nunique()
            if types > 1:
                warns.append(f"'{c}' mixes different kinds of values (for example numbers and words).")

    dup = int(df.duplicated().sum())
    if dup:
        warns.append(f"{dup:,} rows are exact duplicates of another row.")
    if n < 30:
        warns.append(f"Only {n} rows: statistics and models will be unreliable.")
    elif n < 100:
        warns.append(f"Only {n} rows: treat any model result with caution.")

    corr, collinear = [], []
    use = [c for c in num_cols if df[c].nunique() > 1][:40]
    if len(use) >= 2:
        sub = df[use].apply(pd.to_numeric, errors="coerce")
        p, sp = sub.corr(method="pearson"), sub.corr(method="spearman")
        for i, a in enumerate(use):
            for b in use[i + 1:]:
                r, rs = _num(p.loc[a, b]), _num(sp.loc[a, b])
                strength = max(abs(r or 0), abs(rs or 0))        # Spearman too: one extreme value can hide a perfect relationship from Pearson
                if strength >= 0.5:
                    corr.append({"a": a, "b": b, "pearson": r, "spearman": rs, "strength": strength})
                    if strength >= 0.9:
                        collinear.append({"a": a, "b": b, "pearson": r, "spearman": rs})
        corr.sort(key=lambda d: -d["strength"])
        corr = corr[:15]
    if collinear:
        warns.append("Some columns are almost copies of each other (rank or linear correlation above 0.9): " +
                     ", ".join(f"{d['a']}~{d['b']}" for d in collinear[:4]) + ".")
    cells = n * max(1, len(df.columns))
    return DatasetProfile(n, len(df.columns), round(float(df.memory_usage(deep=True).sum()) / 1048576, 2), dup,
                          round(100 * float(df.isna().sum().sum()) / cells, 2), cols, corr, collinear, warns, list(notes or []))


def profile_to_markdown(p: DatasetProfile, info: LoadInfo | None = None, max_cols: int = 60) -> str:
    L = [f"**{p.rows:,} rows × {p.cols} columns** · {p.missing_cells_pct:.1f}% of cells empty · {p.duplicate_rows:,} duplicate rows"]
    if info and info.sheet:
        L.append(f"Sheet: {info.sheet}")
    L += ["", "| Column | Kind | Missing | Unique | Summary |", "|---|---|---|---|---|"]
    for c in p.columns[:max_cols]:
        if c.stats and c.kind in ("numeric", "integer"):
            s = c.stats
            summ = f"mean {s['mean']:.4g}, median {s['median']:.4g}, range {s['min']:.4g} to {s['max']:.4g}"
            if c.outliers and c.outliers["n_iqr"]:
                summ += f"; {c.outliers['n_iqr']} outlier(s)"
        elif c.top:
            summ = ", ".join(f"{k} ({v})" for k, v in c.top[:3])
        elif c.kind == "datetime":
            summ = f"{c.stats.get('min')} to {c.stats.get('max')}"
        else:
            summ = ", ".join(c.examples)
        L.append(f"| {c.name} | {c.kind} | {c.pct_missing:.1f}% | {c.n_unique:,} | {summ} |")
    if p.cols > max_cols:
        L.append(f"| … | | | | {p.cols - max_cols} more columns |")
    if p.correlations:
        L += ["", "Strongest relationships between numeric columns:"]
        L += [f"- {d['a']} and {d['b']}: Pearson {d['pearson']:+.2f}" + (f", Spearman {d['spearman']:+.2f}" if d.get("spearman") is not None else "")
              for d in p.correlations[:8]]
    if p.warnings or p.notes:
        L += ["", "Things to know:"] + [f"- {w}" for w in [*p.notes, *p.warnings]]
    return "\n".join(L)


def profile_file(path: str | Path, sheet: str | int | None = None) -> tuple[DatasetProfile, LoadInfo]:
    """Read a file and describe it (what the Data analysis screen shows as soon as you pick a file)."""
    df, info = load_table(path, sheet)
    df, num_notes = coerce_numeric_text(df)
    return profile_dataframe(df, info.notes + num_notes), info
