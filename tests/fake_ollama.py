"""A tiny in-process fake of the Ollama HTTP API (real sockets, real streaming)."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable


def make_model(name, *, size=2_000_000_000, family="llama", params="3.2B", quant="Q4_K_M",
               capabilities=("completion",), context=8192, families=None):
    return {
        "name": name, "model": name, "size": size, "digest": f"sha256:{abs(hash(name)):x}",
        "modified_at": "2026-01-01T00:00:00Z",
        "details": {"family": family, "families": families or [family],
                    "parameter_size": params, "quantization_level": quant},
        "capabilities": list(capabilities) if capabilities is not None else None,
        "model_info": {"general.architecture": family, f"{family}.context_length": context},
    }


def fake_embedding(text: str, dim: int = 96) -> list[float]:
    """Deterministic stand-in for an embedding model: hashed character trigrams, so similar texts get similar vectors."""
    import hashlib
    import math
    t = " ".join(text.lower().split())
    v = [0.0] * dim
    for i in range(max(1, len(t) - 2)):
        h = int(hashlib.md5(t[i:i + 3].encode("utf-8")).hexdigest()[:8], 16)
        v[h % dim] += 1.0 if (h >> 8) & 1 else -1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class FakeOllama:
    def __init__(self):
        self.version = "0.99.0"
        self.models: dict[str, dict] = {}
        self.running_models: list[dict] = []
        # behaviour knobs
        self.reply_for: Callable[[str, list], list[str]] = lambda model, msgs: ["Hello", " from ", model]
        # (model, messages, tools) -> list of {"name":..., "arguments": dict|str} to call, or None to just answer. Only asked when the request lists tools.
        self.tool_calls_for: Callable[[str, list, list], list[dict] | None] = lambda model, msgs, tools: None
        self.tool_call_text = ""                                # text the model writes before it calls a tool
        self.chat_errors: dict[str, tuple[int, str]] = {}      # model -> (http status, message)
        self.chat_errors_once: dict[str, list[tuple[int, str]]] = {}   # model -> errors for the next requests, one each
        self.mid_stream_error: dict[str, str] = {}              # model -> error after first token
        self.token_delay = 0.0
        self.first_delay = 0.0          # 0.68: seconds before the first line (a model loading, a long prompt)
        self.pull_catalog: dict[str, int] = {}                  # name -> total bytes
        self.pull_installs = True                               # False => success but not installed
        self.pull_delay = 0.0
        self.chat_log: list[dict] = []
        # 0.38: thinking text a model writes before its answer, and the done_reason it ends with
        self.thinking_for: Callable[[str, dict], list[str]] = lambda model, body: []
        self.done_reason_for: Callable[[str, dict], str] = lambda model, body: "stop"
        self.show_unsupported_capabilities = False
        self.deleted: list[str] = []
        self.embed_log: list[dict] = []
        self.create_log: list[dict] = []                         # 0.70.7: /api/create (the Dev Guide's model)
        self.embed_error: tuple[int, str] | None = None
        self.embed_dim = 96
        # residency simulation (off by default so older tests that set running_models by hand are unaffected)
        self.track_residency = False
        self.unload_linger = 0                                  # /api/ps reads that still list a model after keep_alive 0
        self.ignore_unload: set[str] = set()                    # models that never leave (to test "could not verify")
        self._linger: dict[str, int] = {}
        self.max_resident = 0
        self.residency_log: list[tuple[str, str]] = []
        self._server: ThreadingHTTPServer | None = None
        self.port = 0

    # -- lifecycle -----------------------------------------------------------
    def start(self) -> "FakeOllama":
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _json(self, code, obj):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _body(self):
                n = int(self.headers.get("Content-Length") or 0)
                return json.loads(self.rfile.read(n) or b"{}")

            def _stream(self, lines, delay=0.0):
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                try:
                    for obj in lines:
                        self.wfile.write((json.dumps(obj) + "\n").encode())
                        self.wfile.flush()
                        if delay:
                            time.sleep(delay)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):
                if self.path == "/api/version":
                    return self._json(200, {"version": outer.version})
                if self.path == "/api/tags":
                    return self._json(200, {"models": [
                        {k: v for k, v in m.items() if k not in ("capabilities", "model_info")}
                        for m in outer.models.values()]})
                if self.path == "/api/ps":
                    if outer.track_residency:
                        for name in list(outer._linger):
                            outer._linger[name] -= 1
                            if outer._linger[name] < 0:
                                del outer._linger[name]
                                outer.running_models = [m for m in outer.running_models if m["name"] != name]
                    return self._json(200, {"models": outer.running_models})
                self._json(404, {"error": "not found"})

            def do_DELETE(self):
                name = self._body().get("model")
                if name in outer.models:
                    del outer.models[name]
                    outer.deleted.append(name)
                    return self._json(200, {})
                self._json(404, {"error": f"model '{name}' not found"})

            def do_POST(self):
                body = self._body()
                if self.path == "/api/show":
                    m = outer.models.get(body.get("model"))
                    if not m:
                        return self._json(404, {"error": f"model '{body.get('model')}' not found"})
                    out = {"details": m["details"], "model_info": m["model_info"], "template": ""}
                    if not outer.show_unsupported_capabilities and m["capabilities"] is not None:
                        out["capabilities"] = m["capabilities"]
                    return self._json(200, out)
                if self.path == "/api/generate":
                    if outer.track_residency:
                        name = body.get("model")
                        if body.get("keep_alive") == 0:
                            outer.residency_log.append(("unload", name))
                            if name not in outer.ignore_unload and any(m["name"] == name for m in outer.running_models):
                                outer._linger[name] = outer.unload_linger
                        else:
                            outer._resident(name)
                    return self._json(200, {"model": body.get("model"), "done": True})
                if self.path == "/api/pull":
                    return self._pull(body)
                if self.path == "/api/chat":
                    return self._chat(body)
                if self.path == "/api/embed":
                    return self._embed(body)
                if self.path == "/api/create":
                    outer.create_log.append(body)
                    base = outer.models.get(body.get("from") or "")
                    if base is None:
                        return self._json(404, {"error": f"pull model manifest: '{body.get('from')}' not found"})
                    name = body["model"] if ":" in body["model"] else body["model"] + ":latest"
                    outer.models[name] = dict(base, name=name, model=name)
                    return self._json(200, {"status": "success"})
                self._json(404, {"error": "not found"})

            def _embed(self, body):
                outer.embed_log.append(body)
                if outer.embed_error:
                    return self._json(*outer.embed_error[:1], {"error": outer.embed_error[1]})
                if body.get("model") not in outer.models:
                    return self._json(404, {"error": f"model '{body.get('model')}' not found"})
                texts = body.get("input") or []
                texts = [texts] if isinstance(texts, str) else texts
                self._json(200, {"model": body["model"], "embeddings": [fake_embedding(t, outer.embed_dim) for t in texts]})

            def _pull(self, body):
                name = body["model"]
                if name not in outer.pull_catalog:
                    return self._stream([{"error": "pull model manifest: file does not exist"}])
                total = outer.pull_catalog[name]
                def gen():
                    yield {"status": "pulling manifest"}
                    for digest, frac in (("sha256:aaa", 0.99), ("sha256:bbb", 0.01)):
                        size = int(total * frac)
                        for step in (0, size // 2, size):
                            yield {"status": f"pulling {digest[:10]}", "digest": digest,
                                   "total": size, "completed": step}
                    yield {"status": "verifying sha256 digest"}
                    yield {"status": "writing manifest"}
                    if outer.pull_installs:
                        full = name if ":" in name else name + ":latest"
                        outer.models[full] = make_model(full, size=total)
                    yield {"status": "success"}
                self._stream(gen(), outer.pull_delay)

            def _chat(self, body):
                model = body["model"]
                outer.chat_log.append(body)
                if model in outer.chat_errors:
                    code, msg = outer.chat_errors[model]
                    return self._json(code, {"error": msg})
                if outer.chat_errors_once.get(model):
                    code, msg = outer.chat_errors_once[model].pop(0)
                    return self._json(code, {"error": msg})
                if model not in outer.models:
                    return self._json(404, {"error": f"model '{model}' not found"})
                if outer.track_residency:
                    outer._resident(model)
                calls = outer.tool_calls_for(model, body.get("messages", []), body["tools"]) if body.get("tools") else None
                if calls:
                    def gen_calls():
                        if outer.tool_call_text:
                            yield {"model": model, "message": {"role": "assistant", "content": outer.tool_call_text}, "done": False}
                        yield {"model": model, "done": False, "message": {"role": "assistant", "content": "", "tool_calls": [
                            {"function": {"name": c["name"], "arguments": c["arguments"]}} for c in calls]}}
                        yield {"model": model, "message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
                               "total_duration": 5_000_000_000, "load_duration": 1_000_000_000, "prompt_eval_count": 12,
                               "prompt_eval_duration": 100_000_000, "eval_count": 5, "eval_duration": 50_000_000}
                    return self._stream(gen_calls(), outer.token_delay)
                tokens = outer.reply_for(model, body.get("messages", []))
                thoughts = outer.thinking_for(model, body)
                reason = outer.done_reason_for(model, body)
                def gen():
                    if outer.first_delay:
                        time.sleep(outer.first_delay)
                    for th in thoughts:
                        yield {"model": model, "message": {"role": "assistant", "content": "", "thinking": th}, "done": False}
                    for i, t in enumerate(tokens):
                        yield {"model": model, "message": {"role": "assistant", "content": t}, "done": False}
                        if i == 0 and model in outer.mid_stream_error:
                            yield {"error": outer.mid_stream_error[model]}
                            return
                    yield {"model": model, "message": {"role": "assistant", "content": ""},
                           "done": True, "done_reason": reason, "total_duration": 5_000_000_000,
                           "load_duration": 1_000_000_000, "prompt_eval_count": 12,
                           "prompt_eval_duration": 100_000_000, "eval_count": len(tokens) + len(thoughts),
                           "eval_duration": len(tokens) * 10_000_000}
                self._stream(gen(), outer.token_delay)

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=lambda: self._server.serve_forever(poll_interval=0.01), daemon=True).start()
        return self

    def _resident(self, name: str) -> None:
        if name in self.models and not any(m["name"] == name for m in self.running_models):
            size = self.models[name]["size"]
            self.running_models.append({"name": name, "model": name, "size": size, "size_vram": size, "expires_at": ""})
            self.residency_log.append(("load", name))
        self._linger.pop(name, None)
        self.max_resident = max(self.max_resident, len(self.running_models))

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def add(self, name, **kw):
        self.models[name] = make_model(name, **kw)
        return self.models[name]
