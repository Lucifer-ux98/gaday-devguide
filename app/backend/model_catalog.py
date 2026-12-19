"""Model discovery and *exact* download sizes, without hard-coded model tags.

Sources
- Exact sizes + existence check: the Ollama registry manifest
  (GET {registry}/v2/{namespace}/{name}/manifests/{tag}), the same OCI-style
  document `ollama pull` reads. Size = config blob + all layers.
- Discovery: ollama.com has no documented catalog API, so names and tags are read
  from the public HTML pages by extracting links of the form /library/<name> and
  /library/<name>:<tag>. This is best-effort: if the site changes or the machine
  is offline, callers get ``CatalogUnavailable`` and the UI falls back to letting
  the user type a model identifier, which is still verified through the manifest.

Both are verified only against recorded fixtures in tests, NOT against the live
services (the build environment has no access) - see scripts/smoke_ollama.py --catalog.
Cloud-hosted tags are filtered out: they run on remote servers, not locally.
"""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote

import httpx

from .errors import GadayError
from .hardware import FitEstimate, FitLevel, HardwareProfile, estimate_fit

REGISTRY_URL = "https://registry.ollama.ai"
SITE_URL = "https://ollama.com"
MANIFEST_ACCEPT = "application/vnd.docker.distribution.manifest.v2+json"
CACHE_TTL_SECONDS = 24 * 3600
PAGE_TTL_SECONDS = 10 * 60

_ID_RE = re.compile(r"^(?:(?P<ns>[a-z0-9][a-z0-9._-]*)/)?(?P<name>[a-z0-9][a-z0-9._-]*)(?::(?P<tag>[A-Za-z0-9][A-Za-z0-9._-]*))?$")


class CatalogUnavailable(GadayError):
    """ollama.com / the registry could not be reached or returned something unusable."""


class UnknownModel(GadayError):
    """The registry has no such model/tag."""


@dataclass(frozen=True)
class ModelId:
    namespace: str   # 'library' for official models
    name: str
    tag: str         # 'latest' when omitted

    @property
    def short(self) -> str:
        base = self.name if self.namespace == "library" else f"{self.namespace}/{self.name}"
        return f"{base}:{self.tag}"

    @property
    def is_cloud(self) -> bool:
        return "cloud" in self.tag.lower()


def parse_model_id(text: str) -> ModelId:
    """Validate a user-typed identifier before it is ever placed in a URL."""
    m = _ID_RE.match((text or "").strip())
    if not m:
        raise ValueError(f"'{text}' is not a valid Ollama model identifier (example: llama3.2:3b)")
    return ModelId(m.group("ns") or "library", m.group("name"), m.group("tag") or "latest")


@dataclass(frozen=True)
class CatalogEntry:
    model: ModelId
    download_bytes: int      # everything `ollama pull` will fetch
    weights_bytes: int       # the model-weights layer(s) only


@dataclass(frozen=True)
class Recommendation:
    entry: CatalogEntry
    fit: FitEstimate
    reason: str


class _LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            for k, v in attrs:
                if k == "href" and v:
                    self.hrefs.append(v)


def _hrefs(html: str) -> list[str]:
    p = _LinkCollector()
    p.feed(html)
    return p.hrefs


def parse_model_names(html: str) -> list[str]:
    """Official model names from /library/<name> links, in page order, de-duplicated."""
    seen: dict[str, None] = {}
    for h in _hrefs(html):
        m = re.fullmatch(r"(?:https://ollama\.com)?/library/([a-z0-9][a-z0-9._-]*)/?", h)
        if m:
            seen.setdefault(m.group(1))
    return list(seen)


def parse_tags(html: str, name: str) -> list[str]:
    """Tags from /library/<name>:<tag> links, in page order, de-duplicated."""
    seen: dict[str, None] = {}
    pat = re.compile(rf"(?:https://ollama\.com)?/library/{re.escape(name)}:([A-Za-z0-9][A-Za-z0-9._-]*)")
    for h in _hrefs(html):
        m = pat.match(h)
        if m:
            seen.setdefault(m.group(1))
    return list(seen)


def parse_manifest(data: dict, model: ModelId) -> CatalogEntry:
    try:
        layers = data["layers"]
        total = int(data.get("config", {}).get("size", 0)) + sum(int(l["size"]) for l in layers)
        weights = sum(int(l["size"]) for l in layers if "model" in str(l.get("mediaType", "")))
    except (KeyError, TypeError, ValueError) as e:
        raise CatalogUnavailable(f"Unexpected manifest format for {model.short}") from e
    if total <= 0:
        raise CatalogUnavailable(f"Manifest for {model.short} reports no data")
    return CatalogEntry(model, total, weights or total)


def is_simple_tag(tag: str) -> bool:
    """Plain size/name tags ('8b', 'latest', 'instruct'). Hyphenated tags are quantisation or format
    variants ('8b-q4_K_M', '9b-mlx-bf16', '16b-lite-base-q3_K_S'): many of them, rarely what a
    first-time user wants, and some are Apple-only formats."""
    return "-" not in tag and "mlx" not in tag.lower()


CATEGORY_QUERY = {                      # category -> (free-text query, capability filter)
    "general": ("", None),
    "coding": ("coder", None),
    "reasoning": ("", "thinking"),
    "vision": ("", "vision"),
}


class ModelCatalog:
    def __init__(self, http: httpx.Client | None = None, cache_path: str | Path | None = None,
                 registry_url: str = REGISTRY_URL, site_url: str = SITE_URL):
        self._http = http or httpx.Client(timeout=httpx.Timeout(15.0), follow_redirects=True,
                                          headers={"User-Agent": "Gaday/0.2"})
        self._registry, self._site = registry_url.rstrip("/"), site_url.rstrip("/")
        self._cache_path = Path(cache_path) if cache_path else None
        self._lock = threading.Lock()
        self._cache: dict[str, dict] = {}
        self._pages: dict[str, tuple[float, str]] = {}      # short-lived page cache (in memory only)
        self._flight: dict[str, threading.Lock] = {}        # one request per key at a time
        if self._cache_path and self._cache_path.is_file():
            try:
                self._cache = json.loads(self._cache_path.read_text("utf-8"))
            except (OSError, ValueError):
                self._cache = {}

    # -- exact size / verification ---------------------------------------------

    def _key_lock(self, key: str) -> threading.Lock:
        with self._lock:
            return self._flight.setdefault(key, threading.Lock())

    def resolve(self, model_id: str | ModelId, *, use_cache: bool = True) -> CatalogEntry:
        mid = parse_model_id(model_id) if isinstance(model_id, str) else model_id
        key = f"manifest:{mid.namespace}/{mid.name}:{mid.tag}"
        with self._key_lock(key):                       # two screens asking at once make one request
            return self._resolve_locked(mid, key, use_cache)

    def _resolve_locked(self, mid: ModelId, key: str, use_cache: bool) -> CatalogEntry:
        with self._lock:
            hit = self._cache.get(key)
        if use_cache and hit and time.time() - hit["t"] < CACHE_TTL_SECONDS:
            return CatalogEntry(mid, hit["total"], hit["weights"])
        url = f"{self._registry}/v2/{mid.namespace}/{mid.name}/manifests/{quote(mid.tag, safe='')}"
        try:
            r = self._http.get(url, headers={"Accept": MANIFEST_ACCEPT})
        except httpx.HTTPError as e:
            raise CatalogUnavailable(f"Cannot reach the Ollama registry: {e}") from e
        if r.status_code == 404:
            raise UnknownModel(f"'{mid.short}' does not exist in the Ollama registry.")
        if r.status_code != 200:
            raise CatalogUnavailable(f"Registry answered HTTP {r.status_code} for {mid.short}")
        try:
            entry = parse_manifest(r.json(), mid)
        except ValueError as e:
            raise CatalogUnavailable("Registry returned invalid JSON") from e
        with self._lock:
            self._cache[key] = {"t": time.time(), "total": entry.download_bytes, "weights": entry.weights_bytes}
        self._save()
        return entry

    # -- discovery -------------------------------------------------------------

    def _get_html(self, path: str, params: dict | None = None) -> str:
        key = f"page:{path}?{sorted((params or {}).items())}"
        with self._key_lock(key):
            with self._lock:
                hit = self._pages.get(key)
            if hit and time.time() - hit[0] < PAGE_TTL_SECONDS:
                return hit[1]
            text = self._fetch_html(path, params)
            with self._lock:
                self._pages[key] = (time.time(), text)
            return text

    def _fetch_html(self, path: str, params: dict | None = None) -> str:
        try:
            r = self._http.get(f"{self._site}{path}", params=params)
        except httpx.HTTPError as e:
            raise CatalogUnavailable(f"Cannot reach ollama.com: {e}") from e
        if r.status_code != 200:
            raise CatalogUnavailable(f"ollama.com answered HTTP {r.status_code}")
        return r.text

    def search(self, query: str = "", capability: str | None = None, limit: int = 12) -> list[str]:
        params = {k: v for k, v in (("q", query), ("c", capability)) if v}
        names = parse_model_names(self._get_html("/search", params))
        if not names:
            raise CatalogUnavailable("ollama.com returned no models in a format this app understands.")
        return names[:limit]

    def popular_library(self, limit: int = 60) -> list[str]:
        """Official models by all-time pulls (/library?sort=popular): the well-known, proven models.
        (ollama.com's *search* page default is closer to 'trending', which favours very new, obscure models.)"""
        names = parse_model_names(self._get_html("/library", {"sort": "popular"}))
        if len(names) < 5:
            raise CatalogUnavailable("ollama.com's library page was not in a format this app understands.")
        return names[:limit]

    def embedding_names(self) -> set[str]:
        """Models that only produce embeddings (cannot chat); best effort, empty when unavailable."""
        try:
            return set(parse_model_names(self._get_html("/search", {"c": "embedding"})))
        except CatalogUnavailable:
            return set()

    def list_tags_detailed(self, name: str) -> tuple[list[str], int]:
        """(tags that run locally, number of cloud-only tags that were left out)."""
        mid = parse_model_id(name)
        tags = parse_tags(self._get_html(f"/library/{mid.name}/tags"), mid.name)
        local = [t for t in tags if not ModelId("library", mid.name, t).is_cloud]
        return local, len(tags) - len(local)

    def list_tags(self, name: str) -> list[str]:
        return self.list_tags_detailed(name)[0]

    def recommend(self, hw: HardwareProfile, category: str = "general", *, models: int = 6,
                  context_tokens: int = 4096) -> list[Recommendation]:
        """For each popular model in the category, offer the largest tag that fits the GPU
        (or, failing that, the smallest tag), with exact download sizes."""
        q, cap = CATEGORY_QUERY.get(category, ("", None))
        if category == "general":
            try:
                names = self.popular_library(models * 8)
            except CatalogUnavailable:
                names = self.search(q, cap, limit=models * 8)
        else:
            names = self.search(q, cap, limit=models * 8)
        embedding_only = self.embedding_names()
        # over-fetch: cloud-only and embedding-only models get dropped
        names = [n for n in names if "embed" not in n.lower() and n not in embedding_only][: models * 3]

        def best_for(name: str) -> Recommendation | None:
            try:
                local, cloud = self.list_tags_detailed(name)
            except CatalogUnavailable:
                local, cloud = [], 0
            if cloud and not local:
                return None                              # cloud-only: runs on remote servers, not locally
            tags = ([t for t in local if is_simple_tag(t)] or local)[:8]
            ids = [ModelId("library", name, t) for t in tags] or [ModelId("library", name, "latest")]
            entries: list[CatalogEntry] = []
            for mid in ids:
                try:
                    entries.append(self.resolve(mid))
                except (CatalogUnavailable, UnknownModel):
                    continue
            if not entries:
                return None
            scored = [(e, estimate_fit(e.weights_bytes, hw, context_tokens)) for e in entries]
            fitting = [s for s in scored if s[1].level is FitLevel.GPU_FULL]
            if fitting:
                e, f = max(fitting, key=lambda s: s[0].weights_bytes)
                return Recommendation(e, f, "Largest variant expected to fit entirely in GPU memory.")
            usable = [s for s in scored if s[1].level is not FitLevel.TOO_LARGE]
            if usable:
                e, f = min(usable, key=lambda s: s[0].weights_bytes)
                return Recommendation(e, f, "Smallest variant that can run; " + f.note.lower())
            e, f = min(scored, key=lambda s: s[0].weights_bytes)
            return Recommendation(e, f, "Even the smallest variant is estimated to exceed available memory.")

        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(best_for, names))
        return [r for r in results if r][:models]

    def _save(self) -> None:
        if not self._cache_path:
            return
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache_path.with_suffix(".tmp")
            with self._lock:
                tmp.write_text(json.dumps(self._cache), "utf-8")
            tmp.replace(self._cache_path)
        except OSError:
            pass  # cache is an optimisation only
