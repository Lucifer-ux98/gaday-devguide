import pytest

from app.backend.ollama_client import OllamaClient
from tests.fake_ollama import FakeOllama


@pytest.fixture
def fake():
    """A stand-in for Ollama's HTTP API on a free local port (tests/fake_ollama.py)."""
    f = FakeOllama().start()
    yield f
    f.stop()


@pytest.fixture
def client(fake):
    c = OllamaClient(fake.url, retries=0, executable_finder=lambda: "/usr/bin/ollama")
    yield c
    c.close()
