from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import AsyncIterator, Literal


@dataclass
class Usage:
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


@dataclass
class StreamChunk:
    content: str
    index: int
    finish_reason: str | None = None
    usage: Usage | None = None
    reasoning_content: str | None = None


@dataclass
class ChatResult:
    content: str
    finish_reason: str
    usage: Usage
    model: str


@dataclass
class ModelInfo:
    id: str
    display_name: str
    context_window: int
    max_output_tokens: int
    supports_streaming: bool = True
    supports_reasoning: bool = False


Role = Literal["system", "user", "assistant", "tool"]


@dataclass
class Message:
    role: Role
    content: str
    name: str | None = None


class LLMProvider(ABC):
    """Abstract interface for LLM backends."""

    @abstractmethod
    async def chat(self, messages: list[Message], *, model: str, temperature: float = 0.7, max_tokens: int = 4096, timeout: int = 60) -> ChatResult:
        """Non-streaming chat completion."""
        ...

    @abstractmethod
    async def stream_chat(self, messages: list[Message], *, model: str, temperature: float = 0.7, max_tokens: int = 4096, timeout: int = 120) -> AsyncIterator[StreamChunk]:
        """Streaming chat completion. Yields chunks until done."""
        ...

    @abstractmethod
    def count_tokens(self, messages: list[Message], model: str) -> int:
        """Estimate token count for a set of messages."""
        ...

    @abstractmethod
    def supported_models(self) -> list[ModelInfo]:
        """List models supported by this provider."""
        ...

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique provider identifier, e.g. 'deepseek', 'openai_compat'."""
        ...
