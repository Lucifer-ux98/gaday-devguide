"""Gaday DevGuide never sends Ollama more than the model's context holds ("the prompt is longer than the context
length currently available to the model"): tokens counted per script, the tools' descriptions and the answer's room
kept free, the least needed parts shortened first, the model's own limit respected, and one more try with less when
Ollama still says it is too long."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pytest

TOO_LONG = ("the prompt is longer than the context length currently available to the model; shorten the prompt, "
            "adjust the context length in settings, or use a model with a longer context length")


@pytest.fixture(autouse=True)
def gdg_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GDG_DATA_DIR", str(tmp_path / "gdg_data"))


@dataclass
class Chunk:
    content: str = ""
    tool_calls: list = field(default_factory=list)


@dataclass
class Details:
    model_info: dict


class FakeOllama:
    """Each turn: a list of chunks, or an exception. ``limit`` is the context the model really has: a request that
    does not fit fails as Ollama does."""

    def __init__(self, turns, limit: int = 0, made_for: int = 0):
        self.turns, self.limit, self.made_for = list(turns), limit, made_for
        self.seen: list[dict] = []

    def show(self, model):
        return Details({"general.architecture": "gemma3", "gemma3.context_length": self.made_for} if self.made_for
                       else {})

    def chat_stream(self, model, messages, options=None, keep_alive=None, tools=None, cancel=None, think=None):
        from gdg.guide import TOOLS_TOKENS, message_tokens
        used = message_tokens(messages) + (TOOLS_TOKENS if tools else 0)
        self.seen.append({"messages": messages, "options": dict(options or {}), "tools": tools, "tokens": used})
        if self.limit and used > min(self.limit, options.get("num_ctx", self.limit)):
            raise RuntimeError(TOO_LONG)
        turn = self.turns.pop(0) if self.turns else [Chunk("An answer about `src/shop.py`.")]
        if isinstance(turn, Exception):
            raise turn
        yield from turn


def _guide(tmp_path, client, **kw):
    from gdg.guide import Guide
    from gdg.learn import learn, open_index
    from gdg.projects import ProjectStore
    root = tmp_path / "shop"
    (root / "src").mkdir(parents=True)
    (root / "src" / "shop.py").write_text("".join(f"def f{i}(x):\n    return x + {i}  # " + "word " * 30 + "\n\n"
                                                  for i in range(300)), encoding="utf-8")
    (root / "README.md").write_text("# Shop\n" + "Long text about the shop. " * 400, encoding="utf-8")
    p = learn(ProjectStore().add("folder", str(root)))
    return Guide(client, open_index(p), "gemma3:4b", project=p, **kw)


KOREAN = "이 프로젝트에서 계산은 어디에서 하나요? 세금은 어떻게 더하나요? " * 40
RUSSIAN = "Где в проекте считается итог и как добавляется налог? " * 40


def test_tokens_are_counted_per_script():
    from gdg.guide import estimate_tokens
    assert 25 <= estimate_tokens("x" * 100) <= 35                      # English and code: ~3.5 characters a token
    assert estimate_tokens("가" * 100) >= 75                            # Korean: more than half a token a character
    assert 40 <= estimate_tokens("ж" * 100) <= 50                       # Russian: ~2.5 characters a token
    assert estimate_tokens("") == 0


def test_the_budget_keeps_room_for_the_answer_and_the_tools():
    from gdg.guide import TOOLS_TOKENS, answer_room, prompt_budget
    assert answer_room(4096) == 1024 and answer_room(16384) == 3500
    assert prompt_budget(4096, tools=True) == 4096 - 1024 - TOOLS_TOKENS > 1500
    assert prompt_budget(4096, tools=False) == 3072
    assert 600 < TOOLS_TOKENS < 2500


def test_the_least_needed_parts_go_first():
    from gdg.guide import fit, message_tokens
    first = ("Where is tax?\n---\nWhat a first search of the project found (it may be incomplete):\n\n"
             + "passage " * 300 + "\n\nThe code most connected to this question in the call graph:\n" + "sig " * 200
             + "\n\nThe start of the project's map:\n" + "map " * 400)
    msgs = [{"role": "system", "content": "You are DevGuide."}]
    for i in range(4):
        msgs += [{"role": "user", "content": f"old question {i} " + "q " * 200, "_history": True},
                 {"role": "assistant", "content": f"old answer {i} " + "a " * 800, "_history": True}]
    msgs.append({"role": "user", "content": first})
    total = message_tokens(msgs)
    fit(msgs, total - 150)                                             # a little over: only the ranking hints go
    c = msgs[-1]["content"]
    assert "most connected" not in c and "map map" in c and len(msgs) == 10
    fit(msgs, message_tokens(msgs) - 500)                              # more: the map is cut, then the oldest turn
    assert len(msgs[-1]["content"]) < len(c)
    assert msgs[1]["content"].startswith("old question 1") or msgs[1]["content"].startswith("old question 0")
    fit(msgs, 700)                                                     # much more: history gone, first search short
    assert msgs[0]["content"] == "You are DevGuide." and msgs[-1]["content"].startswith("Where is tax?")
    assert not any(m.get("_history") for m in msgs)
    assert message_tokens(msgs) <= 700


def test_even_a_huge_question_is_cut_to_fit():
    from gdg.guide import fit, message_tokens
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": KOREAN * 20}]
    fit(msgs, 1500)
    assert message_tokens(msgs) <= 1500 and msgs[1]["content"].endswith("(shortened to fit the model's context)")


@pytest.mark.parametrize("ctx", [4096, 8192])
def test_every_request_fits_a_small_context_with_a_long_conversation(tmp_path, ctx):
    from gdg.guide import TOOLS_TOKENS, message_tokens
    history = [(KOREAN, "답: " + "세금은 src/shop.py 에서 더합니다. " * 150), (RUSSIAN, "Ответ: " + "налог считается " * 300)] * 3
    client = FakeOllama([
        [Chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": "src/shop.py"}}}])],
        [Chunk(tool_calls=[{"function": {"name": "search_project", "arguments": {"query": "tax total"}}}])],
        [Chunk("세금은 `src/shop.py` 의 f1 에서 더합니다.")],
    ], limit=ctx)
    g = _guide(tmp_path, client, num_ctx=ctx, history=history)
    done = list(g.ask(KOREAN))[-1]
    assert done.kind == "done" and "src/shop.py" in done.text
    for req in client.seen:
        assert req["tokens"] <= ctx, req["tokens"]
        assert req["options"]["num_ctx"] == ctx
    assert message_tokens(client.seen[0]["messages"]) + TOOLS_TOKENS <= ctx


def test_ollamas_too_long_error_is_answered_with_less(tmp_path):
    client = FakeOllama([RuntimeError(TOO_LONG), [Chunk("Tax is added in `src/shop.py`.")]])
    g = _guide(tmp_path, client, num_ctx=8192)
    events = list(g.ask("Where is tax added?"))
    assert events[-1].kind == "done" and "src/shop.py" in events[-1].text
    assert any(e.kind == "status" and "did not fit the model's context" in e.text for e in events)
    assert client.seen[1]["tokens"] < client.seen[0]["tokens"]           # the second try sent less
    assert client.seen[1]["options"]["num_ctx"] == 8192                  # not a smaller context: a shorter prompt


def test_it_gives_up_cleanly_when_nothing_fits(tmp_path):
    from gdg.guide import CONTEXT_RETRIES, is_context_error
    client = FakeOllama([RuntimeError(TOO_LONG)] * 10)
    g = _guide(tmp_path, client, num_ctx=8192)
    with pytest.raises(RuntimeError) as e:
        list(g.ask("Where is tax added?"))
    assert is_context_error(e.value) and len(client.seen) == CONTEXT_RETRIES + 1


def test_the_models_own_limit_is_respected(tmp_path):
    client = FakeOllama([[Chunk("Answer from `src/shop.py`.")]], made_for=8192)
    g = _guide(tmp_path, client, num_ctx=16384)
    list(g.ask("Where is tax?"))
    assert client.seen[0]["options"]["num_ctx"] == 8192 and g.num_ctx == 8192
    client2 = FakeOllama([[Chunk("Answer.")]], made_for=131072)
    g2 = _guide(tmp_path / "b", client2, num_ctx=16384)
    list(g2.ask("Where is tax?"))
    assert client2.seen[0]["options"]["num_ctx"] == 16384               # a bigger limit does not raise it


def test_the_last_try_fits_too(tmp_path, monkeypatch):
    from gdg import guide as G
    monkeypatch.setattr(G, "MAX_ROUNDS", 1)
    client = FakeOllama([
        [Chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": "src/shop.py"}}}])],
        [Chunk(tool_calls=[{"function": {"name": "read_file", "arguments": {"path": "README.md"}}}])],
        RuntimeError(TOO_LONG),
        [Chunk("f1 in `src/shop.py` adds it.")],
    ], limit=4096)
    g = _guide(tmp_path, client, num_ctx=4096)
    done = list(g.ask("Where is tax?"))[-1]
    assert done.kind == "done"
    assert all(req["tokens"] <= 4096 for req in client.seen[:-2])


def test_the_two_errors_are_told_apart():
    from gdg.guide import is_context_error, is_memory_error
    assert is_context_error(TOO_LONG) and not is_memory_error(TOO_LONG)
    assert is_context_error("input length exceeds the context size of the model")
    mem = "model requires more system memory (12 GiB) than is available (8 GiB)"
    assert is_memory_error(mem) and not is_context_error(mem)
    assert not is_context_error("model 'x' not found")


def test_the_model_limit_is_read_from_ollama():
    from gdg.guide import model_context_limit
    assert model_context_limit(FakeOllama([], made_for=32768), "m") == 32768
    assert model_context_limit(FakeOllama([]), "m") == 0

    class Broken:
        def show(self, m):
            raise ConnectionError("down")
    assert model_context_limit(Broken(), "m") == 0
    assert Path(__file__).name == "test_gdg_context.py"
