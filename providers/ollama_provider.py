"""Ollama local model provider — reuses OpenAI-compatible API endpoint."""

from providers.openai_provider import OpenAIProvider


class OllamaProvider(OpenAIProvider):
    """Ollama exposes an OpenAI-compatible /v1 API at localhost:11434.

    No separate SDK needed — just point the OpenAI client at Ollama's endpoint.
    """

    name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434/v1"):
        super().__init__(api_key="ollama", base_url=base_url)
