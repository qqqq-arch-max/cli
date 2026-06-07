"""Multi-provider abstraction layer — registry and factory."""

import os
from providers.base import Provider, ChatMessage, ChatResponse
from providers.openai_provider import OpenAIProvider
from providers.claude_provider import ClaudeProvider
from providers.gemini_provider import GeminiProvider
from providers.ollama_provider import OllamaProvider


# Registry: name → (class, env_var_for_api_key, default_model)
PROVIDER_REGISTRY: dict[str, tuple[type[Provider], str, str]] = {
    "openai":   (OpenAIProvider,  "OPENAI_API_KEY",       "gpt-4o"),
    "claude":   (ClaudeProvider,  "ANTHROPIC_API_KEY",    "claude-sonnet-4-6"),
    "gemini":   (GeminiProvider,  "GOOGLE_API_KEY",       "gemini-2.5-pro"),
    "ollama":   (OllamaProvider,  "",                     "llama3"),
}

# Active provider singleton
_provider: Provider | None = None
_provider_name: str = ""


def get_provider(name: str = "", api_key: str = "", base_url: str = "") -> Provider:
    """Get or create a cached provider instance by name.

    On first call or provider switch, creates a new instance.
    Subsequent calls with same name return the cached instance.
    """
    global _provider, _provider_name
    name = name or "openai"

    if name == _provider_name and _provider is not None:
        return _provider

    entry = PROVIDER_REGISTRY.get(name)
    if not entry:
        raise ValueError(f"Unknown provider: {name}. Options: {list(PROVIDER_REGISTRY)}")

    cls, env_var, _ = entry

    if name == "ollama":
        _provider = cls(base_url=base_url or "http://localhost:11434/v1")
    elif name == "openai" and base_url:
        _provider = cls(api_key=api_key, base_url=base_url)
    else:
        key = api_key or os.environ.get(env_var, "")
        _provider = cls(api_key=key)

    _provider_name = name
    return _provider


def default_model(provider_name: str) -> str:
    """Get the default model for a given provider."""
    entry = PROVIDER_REGISTRY.get(provider_name)
    return entry[2] if entry else "gpt-4o"


def reset_provider():
    """Clear the cached provider instance (for config changes)."""
    global _provider, _provider_name
    _provider = None
    _provider_name = ""
