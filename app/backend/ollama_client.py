"""Thin, defensive client for the local Ollama HTTP API.

Endpoints used (verified against ollama/docs/api.md):
  GET  /api/version      GET  /api/tags      POST /api/show     GET /api/ps
  POST /api/pull         DELETE /api/delete  POST /api/chat     POST /api/generate (load/unload)

All methods are blocking and meant to run on worker threads, never the Qt UI thread.
Streaming methods accept a ``threading.Event`` for cancellation; cancellation is
checked between streamed lines (immediate while generating or downloading, but it
can wait for the current chunk while a model is still loading).
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from threading import Event
from typing import Any, Callable, Iterator

import httpx

from .errors import (
    GenerationCancelled, ModelNotFoundError, ModelPullError, OllamaAPIError,
    OllamaUnavailable, OutOfMemoryError,
)

DEFAULT_BASE_URL = "http://127.0.0.1:11434"


# --------------------------------------------------------------------------- #
# Data types
# --------------------------------------------------------------------------- #


def normalize_model_name(name: str) -> str:
    """'llama3.2' -> 'llama3.2:latest' (Ollama's implicit tag)."""
    name = name.strip()
    if not name:
        raise ValueError("model name is empty")
    last = name.rsplit("/", 1)[-1]
    return name if ":" in last else f"{name}:latest"


class SetupState(str, Enum):
    NOT_INSTALLED = "not_installed"
    NOT_RUNNING = "not_running"
    NO_MODELS = "no_models"
    READY = "ready"


@dataclass(frozen=True)
class ModelSummary:
    name: str
    size: int
    digest: str
    modified_at: str
    family: str = ""
    families: tuple[str, ...] = ()
    parameter_size: str = ""
    quantization_level: str = ""


@dataclass
class OllamaStatus:
    state: SetupState
    base_url: str
    version: str | None = None
    models: list[ModelSummary] = field(default_factory=list)
    executable: str | None = None
    error: str | None = None
    installed_version: str | None = None      # the version of ollama(.exe) on disk (0.38); differs after an update

    @property
    def stale_server(self) -> bool:
        """The Ollama that is running is not the one installed (it was updated but the old one still runs)."""
        return bool(self.version and self.installed_version and not same_version(self.version, self.installed_version))

    @property
    def message(self) -> str:
        return {
            SetupState.NOT_INSTALLED: "Ollama is not installed. Install it from ollama.com to run models locally.",
            SetupState.NOT_RUNNING: "Ollama is installed but not running. Start it and retry.",
            SetupState.NO_MODELS: "Ollama is running, but no models are installed yet. Download one to get started.",
            SetupState.READY: f"Ollama {self.version or ''} is ready with {len(self.models)} model(s).".replace("  ", " "),
        }[self.state]


@dataclass(frozen=True)
class RunningModel:
    name: str
    size: int
    size_vram: int
    expires_at: str = ""

    @property
    def gpu_fraction(self) -> float:
        return (self.size_vram / self.size) if self.size else 0.0


@dataclass
class ModelDetails:
    name: str
    capabilities: list[str] | None  # None => server too old to report capabilities
    families: tuple[str, ...]
    family: str
    parameter_size: str
    quantization_level: str
    model_info: dict[str, Any]
    template: str = ""


@dataclass
class ChatStats:
    total_duration_ns: int = 0
    load_duration_ns: int = 0
    prompt_eval_count: int = 0
    prompt_eval_duration_ns: int = 0
    eval_count: int = 0
    eval_duration_ns: int = 0

    @property
    def tokens_per_second(self) -> float | None:
        if self.eval_count and self.eval_duration_ns:
            return self.eval_count / (self.eval_duration_ns / 1e9)
        return None


@dataclass
class ChatChunk:
    content: str = ""
    thinking: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    done: bool = False
    done_reason: str | None = None
    stats: ChatStats | None = None


@dataclass
class PullProgress:
    status: str
    digest: str | None = None
    total: int | None = None
    completed: int | None = None
    overall_fraction: float | None = None  # across all layers seen so far (0..1)
    overall_total: int = 0
    overall_completed: int = 0

    @property
    def done(self) -> bool:
        return self.status == "success"


# --------------------------------------------------------------------------- #
# Error classification
# --------------------------------------------------------------------------- #

_OOM_MARKERS = (
    "requires more system memory", "out of memory", "unable to allocate",
    "memory layout cannot be allocated", "cuda error: out of memory",
)


def classify_error(message: str, status_code: int | None = None) -> OllamaAPIError:
    low = message.lower()
    if any(m in low for m in _OOM_MARKERS):
        return OutOfMemoryError(message, status_code)
    if status_code == 404 or ("model" in low and "not found" in low):
        return ModelNotFoundError(message, status_code)
    return OllamaAPIError(message, status_code)


def _error_from_response(resp: httpx.Response) -> OllamaAPIError:
    try:
        body = resp.json()
        msg = body.get("error") if isinstance(body, dict) else None
    except ValueError:
        msg = None
    return classify_error(msg or resp.text.strip() or f"HTTP {resp.status_code}", resp.status_code)


# --------------------------------------------------------------------------- #
# Installation detection
# --------------------------------------------------------------------------- #


def find_ollama_executable() -> str | None:
    """Locate ollama(.exe) on PATH or in its default Windows install locations."""
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform == "win32":
        candidates = []
        for env, sub in (("LOCALAPPDATA", r"Programs\Ollama\ollama.exe"),
                         ("ProgramFiles", r"Ollama\ollama.exe")):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / sub)
        for c in candidates:
            if c.is_file():
                return str(c)
    return None


_CLIENT_V = re.compile(r"client version is\s+v?([0-9][\w.\-+]*)", re.I)
_SERVER_V = re.compile(r"ollama version is\s+v?([0-9][\w.\-+]*)", re.I)


def parse_cli_version(text: str) -> str | None:
    """The version of the ollama program itself from the output of ``ollama -v``. When the running server is another
    version it prints "ollama version is <server>" and "Warning: client version is <program>"; otherwise only the first."""
    m = _CLIENT_V.search(text or "") or _SERVER_V.search(text or "")
    return m.group(1) if m else None


def same_version(a: str, b: str) -> bool:
    norm = lambda v: str(v).strip().lstrip("vV").split("+")[0]
    return norm(a) == norm(b)


_EXE_VERSIONS: dict[tuple, str | None] = {}


def installed_ollama_version(exe: str | None, timeout: float = 6.0) -> str | None:
    """``ollama -v`` of the installed program, cached until the file changes (an update replaces it). None if unknown."""
    if not exe:
        return None
    try:
        st = os.stat(exe)
    except OSError:
        return None
    key = (exe, st.st_mtime_ns, st.st_size)
    if key in _EXE_VERSIONS:
        return _EXE_VERSIONS[key]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        r = subprocess.run([exe, "-v"], capture_output=True, text=True, timeout=timeout, creationflags=flags,
                           stdin=subprocess.DEVNULL)
        v = parse_cli_version((r.stdout or "") + "\n" + (r.stderr or ""))
    except (OSError, subprocess.SubprocessError, ValueError):
        v = None
    _EXE_VERSIONS[key] = v
    return v


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #


log = logging.getLogger(__name__)

_CRASH = ("process has terminated", "llama runner process", "runner process has terminated", "cuda error",
          "exit status 0xc0000409", "unexpected eof", "connection was forcibly closed")


def is_runner_crash(e: Exception) -> bool:
    """Ollama's model process died (driver error, out of graphics memory); a new request starts a fresh one."""
    low = str(e).lower()
    return any(k in low for k in _CRASH)


class OllamaClient:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        *,
        request_timeout: float = 10.0,
        stream_read_timeout: float = 300.0,
        retries: int = 2,
        executable_finder: Callable[[], str | None] = find_ollama_executable,
        installed_version: Callable[[str | None], str | None] = installed_ollama_version,
    ):
        self.base_url = base_url.rstrip("/")
        self.request_timeout = request_timeout
        self.stream_read_timeout = stream_read_timeout
        self.retries = retries
        self._find_exe = executable_finder
        self._exe_version = installed_version
        self.last_status: OllamaStatus | None = None
        self.launcher: Callable[[list[str]], bool] | None = None
        self._http = httpx.Client(base_url=self.base_url, timeout=request_timeout)

    def close(self) -> None:
        self._http.close()

    # -- low level ---------------------------------------------------------

    def _request(self, method: str, path: str, *, json_body: dict | None = None,
                 timeout: float | None = None, retry: bool = False) -> httpx.Response:
        attempts = (self.retries + 1) if retry else 1
        last: Exception | None = None
        for i in range(attempts):
            try:
                resp = self._http.request(method, path, json=json_body,
                                          timeout=timeout or self.request_timeout)
            except (httpx.ConnectError, httpx.ConnectTimeout) as e:
                last = e
                if i < attempts - 1:
                    time.sleep(0.2 * (2 ** i))
                continue
            except httpx.TimeoutException as e:
                raise OllamaUnavailable(f"Ollama did not respond in time: {e}") from e
            except httpx.HTTPError as e:
                raise OllamaUnavailable(f"Cannot talk to Ollama at {self.base_url}: {e}") from e
            if resp.status_code >= 400:
                raise _error_from_response(resp)
            return resp
        raise OllamaUnavailable(f"Cannot connect to Ollama at {self.base_url}") from last

    def _stream_lines(self, path: str, payload: dict, cancel: Event | None) -> Iterator[dict]:
        """0.68: the reply is read on a helper thread, so Stop works at once, also while Ollama is still loading the
        model or reading the prompt (thinking orbs, no words yet), when no line arrives to check Stop on."""
        if cancel is None:
            yield from self._read_lines(path, payload, None, None)
            return
        import queue
        import threading
        q: queue.Queue = queue.Queue(maxsize=512)
        stop = threading.Event()                      # the caller stopped reading (Stop, or it had enough)
        holder: dict = {}
        END = object()

        def reader():
            try:
                for obj in self._read_lines(path, payload, cancel, holder, stop):
                    while not stop.is_set():
                        try:
                            q.put(obj, timeout=0.2)
                            break
                        except queue.Full:
                            continue
                    if stop.is_set():
                        return
                q.put(END)
            except BaseException as e:                # handed to the caller's thread
                q.put(e)
        t = threading.Thread(target=reader, name="ollama-stream", daemon=True)
        t.start()
        try:
            while True:
                try:
                    item = q.get(timeout=0.1)
                except queue.Empty:
                    if cancel.is_set():
                        raise GenerationCancelled() from None
                    continue
                if item is END:
                    return
                if isinstance(item, BaseException):
                    raise item
                if cancel.is_set():
                    raise GenerationCancelled()
                yield item
        finally:
            stop.set()
            resp = holder.get("resp")
            if resp is not None and t.is_alive():     # Ollama stops working on a reply whose connection is closed
                threading.Thread(target=lambda: _quiet_close(resp), name="ollama-stream-close", daemon=True).start()

    def _read_lines(self, path: str, payload: dict, cancel: Event | None, holder: dict | None,
                    stop=None) -> Iterator[dict]:
        timeout = httpx.Timeout(connect=5.0, read=self.stream_read_timeout, write=30.0, pool=5.0)
        try:
            with self._http.stream("POST", path, json=payload, timeout=timeout) as resp:
                if holder is not None:
                    holder["resp"] = resp
                if resp.status_code >= 400:
                    resp.read()
                    raise _error_from_response(resp)
                for line in resp.iter_lines():
                    if (cancel is not None and cancel.is_set()) or (stop is not None and stop.is_set()):
                        raise GenerationCancelled()
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError as e:
                        raise OllamaAPIError(f"Malformed response from Ollama: {line[:120]!r}") from e
                    if isinstance(obj, dict) and obj.get("error"):
                        raise classify_error(str(obj["error"]))
                    yield obj
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            raise OllamaUnavailable(f"Cannot connect to Ollama at {self.base_url}") from e
        except httpx.TimeoutException as e:
            raise OllamaUnavailable(f"Ollama stopped responding: {e}") from e
        except (httpx.RemoteProtocolError, httpx.ReadError, httpx.StreamClosed) as e:
            if (cancel is not None and cancel.is_set()) or (stop is not None and stop.is_set()):
                raise GenerationCancelled() from None
            raise OllamaUnavailable(f"Connection to Ollama was lost: {e}") from e

    # -- service / installation -------------------------------------------

    def version(self) -> str:
        return str(self._request("GET", "/api/version", retry=True).json().get("version", ""))

    def is_reachable(self) -> bool:
        try:
            self._request("GET", "/api/version", timeout=2.0)
            return True
        except (OllamaUnavailable, OllamaAPIError):
            return False

    def status(self) -> OllamaStatus:
        """Single call the UI uses to decide what the first-run wizard must show."""
        exe = self._find_exe()
        try:
            version = self.version()
        except OllamaUnavailable as e:
            state = SetupState.NOT_RUNNING if exe else SetupState.NOT_INSTALLED
            return OllamaStatus(state, self.base_url, executable=exe, error=str(e))
        except OllamaAPIError as e:
            return OllamaStatus(SetupState.NOT_RUNNING, self.base_url, executable=exe, error=str(e))
        try:
            models = self.list_models()
        except (OllamaUnavailable, OllamaAPIError) as e:
            return OllamaStatus(SetupState.NOT_RUNNING, self.base_url, version, executable=exe, error=str(e))
        state = SetupState.READY if models else SetupState.NO_MODELS
        try:
            installed = self._exe_version(exe)
        except Exception:                                  # knowing the installed version is a nicety, never a failure
            installed = None
        st = OllamaStatus(state, self.base_url, version, models, exe, installed_version=installed)
        self.last_status = st
        return st

    def stale_note(self) -> str:
        """A sentence for the person when the running Ollama is older (or newer) than the installed one, else ""."""
        st = self.last_status
        if st is None or not st.stale_server:
            return ""
        return (f"Ollama was updated to {st.installed_version}, but the Ollama that is running is still {st.version}. "
                "Models that need the new version answer with nothing or fail on the old one: restart Ollama "
                "(Settings → Engines → Restart Ollama now, or quit Ollama from its tray icon and open it again).")

    def start_service(self, wait_seconds: float = 20.0, cancel: Event | None = None) -> bool:
        """Launch ``ollama serve`` detached and wait until the API answers."""
        if self.is_reachable():
            return True
        exe = self._find_exe()
        if not exe:
            return False
        if self.launcher is not None:                  # Gaday's engine manager: no window, stopped when Gaday closes (0.21)
            if not self.launcher([exe, "serve"]):
                return False
        else:
            kwargs: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                                      "stderr": subprocess.DEVNULL}
            if sys.platform == "win32":
                kwargs["creationflags"] = 0x08000000 | 0x00000008  # CREATE_NO_WINDOW | DETACHED_PROCESS
            else:
                kwargs["start_new_session"] = True
            try:
                subprocess.Popen([exe, "serve"], **kwargs)
            except OSError:
                return False
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            if self.is_reachable():
                return True
            if cancel is not None and cancel.is_set():   # Gaday is closing: stop waiting at once (0.22.1)
                return False
            time.sleep(0.5)
        return False

    # -- models ------------------------------------------------------------

    def list_models(self) -> list[ModelSummary]:
        data = self._request("GET", "/api/tags", retry=True).json()
        out: list[ModelSummary] = []
        for m in data.get("models") or []:
            d = m.get("details") or {}
            out.append(ModelSummary(
                name=m.get("name") or m.get("model", ""),
                size=int(m.get("size", 0)),
                digest=m.get("digest", ""),
                modified_at=m.get("modified_at", ""),
                family=d.get("family", "") or "",
                families=tuple(d.get("families") or ()),
                parameter_size=d.get("parameter_size", "") or "",
                quantization_level=d.get("quantization_level", "") or "",
            ))
        return out

    def has_model(self, name: str) -> bool:
        want = normalize_model_name(name)
        return any(normalize_model_name(m.name) == want for m in self.list_models())

    def show(self, name: str) -> ModelDetails:
        data = self._request("POST", "/api/show", json_body={"model": name}, timeout=30.0).json()
        d = data.get("details") or {}
        caps = data.get("capabilities")
        return ModelDetails(
            name=name,
            capabilities=list(caps) if isinstance(caps, list) else None,
            families=tuple(d.get("families") or ()),
            family=d.get("family", "") or "",
            parameter_size=d.get("parameter_size", "") or "",
            quantization_level=d.get("quantization_level", "") or "",
            model_info=data.get("model_info") or {},
            template=data.get("template", "") or "",
        )

    def running_models(self) -> list[RunningModel]:
        data = self._request("GET", "/api/ps").json()
        return [RunningModel(m.get("name") or m.get("model", ""), int(m.get("size", 0)),
                             int(m.get("size_vram", 0)), m.get("expires_at", ""))
                for m in data.get("models") or []]

    def delete_model(self, name: str) -> None:
        self._request("DELETE", "/api/delete", json_body={"model": name}, timeout=30.0)

    def load_model(self, name: str, keep_alive: str | int = "5m") -> None:
        """Warm a model into memory (empty request per the API docs)."""
        self._request("POST", "/api/generate", json_body={"model": name, "keep_alive": keep_alive},
                      timeout=self.stream_read_timeout)

    def unload_model(self, name: str) -> None:
        self._request("POST", "/api/generate", json_body={"model": name, "keep_alive": 0}, timeout=30.0)

    # -- pull --------------------------------------------------------------

    def pull(self, name: str, cancel: Event | None = None) -> Iterator[PullProgress]:
        """Stream download progress. Cancelled pulls resume when pulled again (per API docs)."""
        layers: dict[str, tuple[int, int]] = {}  # digest -> (completed, total)
        high_water = 0.0  # progress must never move backwards when new layers are announced
        for obj in self._stream_lines("/api/pull", {"model": name, "stream": True}, cancel):
            digest, total, completed = obj.get("digest"), obj.get("total"), obj.get("completed")
            if digest and total:
                prev = layers.get(digest, (0, 0))
                layers[digest] = (int(completed if completed is not None else prev[0]), int(total))
            tot = sum(t for _, t in layers.values())
            done = sum(c for c, _ in layers.values())
            fraction = None
            if tot:
                high_water = max(high_water, done / tot)
                fraction = high_water
            if obj.get("status") == "success":
                fraction = 1.0
            yield PullProgress(
                status=obj.get("status", ""), digest=digest, total=total, completed=completed,
                overall_fraction=fraction, overall_total=tot, overall_completed=done,
            )

    def pull_and_verify(
        self, name: str, cancel: Event | None = None,
        on_progress: Callable[[PullProgress], None] | None = None,
    ) -> ModelSummary:
        """Pull, then confirm the model really appears in the installed list."""
        success = False
        for p in self.pull(name, cancel):
            if on_progress:
                on_progress(p)
            success = success or p.done
        if not success:
            raise ModelPullError(f"Download of {name} ended without a success status.")
        want = normalize_model_name(name)
        for m in self.list_models():
            if normalize_model_name(m.name) == want:
                return m
        raise ModelPullError(f"{name} reported success but is not in the installed model list.")

    # -- chat --------------------------------------------------------------

    def chat_stream(
        self,
        model: str,
        messages: list[dict],
        *,
        options: dict | None = None,
        keep_alive: str | int | None = None,
        tools: list[dict] | None = None,
        fmt: str | dict | None = None,
        think: bool | str | None = None,
        cancel: Event | None = None,
    ) -> Iterator[ChatChunk]:
        payload: dict[str, Any] = {"model": model, "messages": messages, "stream": True}
        if options:
            payload["options"] = options
        if keep_alive is not None:
            payload["keep_alive"] = keep_alive
        if tools:
            payload["tools"] = tools
        if fmt is not None:
            payload["format"] = fmt
        if think is not None:
            payload["think"] = think
        for obj in self._stream_recovering("/api/chat", payload, cancel):
            msg = obj.get("message") or {}
            done = bool(obj.get("done"))
            stats = None
            if done:
                stats = ChatStats(
                    total_duration_ns=int(obj.get("total_duration", 0)),
                    load_duration_ns=int(obj.get("load_duration", 0)),
                    prompt_eval_count=int(obj.get("prompt_eval_count", 0)),
                    prompt_eval_duration_ns=int(obj.get("prompt_eval_duration", 0)),
                    eval_count=int(obj.get("eval_count", 0)),
                    eval_duration_ns=int(obj.get("eval_duration", 0)),
                )
            yield ChatChunk(
                content=msg.get("content", "") or "", thinking=msg.get("thinking", "") or "",
                tool_calls=list(msg.get("tool_calls") or []), done=done,
                done_reason=obj.get("done_reason"), stats=stats,
            )

    CRASH_RETRY_WAIT_S = 3.0

    def _stream_recovering(self, path: str, payload: dict, cancel: Event | None):
        """Stream, but survive a crash of Ollama's model process (0.26.2).

        On Windows a graphics-driver hiccup can end Ollama's runner with "llama-server process has terminated: exit
        status 0xc0000409 ... CUDA error". Ollama starts a fresh runner on the next request, so when nothing has been
        received yet Gaday waits a moment and asks again; the second retry uses a smaller context window (less graphics
        memory). A crash after text has arrived is reported as it is."""
        tries = 0
        while True:
            got = False
            try:
                for obj in self._stream_lines(path, payload, cancel):
                    got = True
                    yield obj
                return
            except OllamaAPIError as e:
                if got or tries >= 2 or isinstance(e, OutOfMemoryError) or not is_runner_crash(e):
                    raise
                tries += 1
                log.warning("Ollama's model process crashed (%s); retry %d", str(e)[:200], tries)
                if cancel is not None:
                    if cancel.wait(self.CRASH_RETRY_WAIT_S):
                        raise GenerationCancelled("cancelled") from None
                else:
                    time.sleep(self.CRASH_RETRY_WAIT_S)
                if tries == 2:
                    opts = dict(payload.get("options") or {})
                    ctx = int(opts.get("num_ctx") or 0)
                    if ctx > 4096:
                        opts["num_ctx"] = max(4096, ctx // 2)
                        payload = {**payload, "options": opts}

    def embed(self, model: str, inputs: list[str], *, cancel: Event | None = None) -> list[list[float]]:
        """Vectors for ``inputs`` from an embedding model (``/api/embed``). One vector per input, same order."""
        if not inputs:
            return []
        if cancel is not None and cancel.is_set():
            raise GenerationCancelled("cancelled")
        resp = self._request("POST", "/api/embed", json_body={"model": model, "input": list(inputs), "truncate": True},
                             timeout=max(self.request_timeout, 120.0))
        try:
            vectors = resp.json().get("embeddings")
        except ValueError as e:
            raise OllamaAPIError("Ollama returned an unreadable answer to the embedding request.") from e
        if not isinstance(vectors, list) or len(vectors) != len(inputs) or not all(isinstance(v, list) and v for v in vectors):
            raise OllamaAPIError(f"'{model}' did not return one vector per text. It may not be an embedding model.")
        return vectors

    def chat(self, model: str, messages: list[dict], **kwargs: Any) -> tuple[str, ChatStats | None]:
        """Convenience: run a streamed chat to completion and return (text, stats)."""
        parts: list[str] = []
        stats = None
        for c in self.chat_stream(model, messages, **kwargs):
            parts.append(c.content)
            if c.done:
                stats = c.stats
        return "".join(parts), stats


def _quiet_close(resp) -> None:
    try:
        resp.close()
    except Exception:
        pass
