"""Exception hierarchy for the Gaday backend."""
from __future__ import annotations


class GadayError(Exception):
    """Base class for all Gaday errors."""


class OllamaUnavailable(GadayError):
    """The Ollama service could not be reached (stopped, not installed, wrong URL)."""


class OllamaAPIError(GadayError):
    """Ollama answered with an error."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class ModelNotFoundError(OllamaAPIError):
    """The requested model is not installed / does not exist."""


class OutOfMemoryError(OllamaAPIError):
    """Ollama reported that the model does not fit in available memory."""


class GenerationCancelled(GadayError):
    """The caller cancelled a streaming operation."""


class ModelPullError(GadayError):
    """A model download finished without the model becoming available."""


class StorageError(GadayError):
    """Database problem (corruption, unsupported schema, bad backup)."""


class EmptyAnswer(GadayError):
    """A model finished without writing any answer text (0.38). Carries what Ollama did report, so Gaday can say why."""

    def __init__(self, model: str, *, thought: int = 0, done_reason: str | None = None, eval_count: int | None = None,
                 tool_calls: bool = False):
        super().__init__(f"{model} returned no answer text")
        self.model = model
        self.thought = thought                # characters of thinking it wrote
        self.done_reason = done_reason        # "stop", "length", …
        self.eval_count = eval_count          # tokens it generated (thinking included)
        self.tool_calls = tool_calls          # it asked for a tool although none was offered
