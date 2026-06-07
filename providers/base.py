"""Provider abstract base class with unified chat interface."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ChatMessage:
    """Unified chat message across all providers."""
    role: str        # "user" | "assistant" | "system"
    content: str


@dataclass
class ChatResponse:
    """Unified chat response across all providers."""
    content: str
    model: str = ""
    usage: dict | None = None   # {"prompt_tokens": N, "completion_tokens": M}


class Provider(ABC):
    """Unified interface for all AI model providers.

    Each provider implementation handles:
    - Message format conversion
    - API authentication
    - Response parsing into ChatResponse
    """

    name: str = "base"

    @abstractmethod
    def chat(self, messages: list[ChatMessage], model: str,
             max_tokens: int = 4096, temperature: float = 0.7) -> ChatResponse:
        """Non-streaming chat. Returns the complete response."""
        ...

    @abstractmethod
    def chat_stream(self, messages: list[ChatMessage], model: str,
                    max_tokens: int = 4096, temperature: float = 0.7):
        """Streaming chat. Yields text chunks (str)."""
        ...
