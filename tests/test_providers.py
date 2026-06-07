"""Tests for multi-provider abstraction layer."""

import pytest
import os
from providers.base import ChatMessage, ChatResponse, Provider
from providers import (
    PROVIDER_REGISTRY, get_provider, default_model, reset_provider,
    OpenAIProvider, ClaudeProvider, GeminiProvider, OllamaProvider,
)


class TestRegistry:
    """Provider registry and factory tests."""

    def test_all_providers_registered(self):
        assert "openai" in PROVIDER_REGISTRY
        assert "claude" in PROVIDER_REGISTRY
        assert "gemini" in PROVIDER_REGISTRY
        assert "ollama" in PROVIDER_REGISTRY

    def test_default_models(self):
        assert default_model("openai") == "gpt-4o"
        assert default_model("claude") == "claude-sonnet-4-6"
        assert default_model("gemini") == "gemini-2.5-pro"
        assert default_model("ollama") == "llama3"

    def test_unknown_provider_raises(self):
        with pytest.raises(ValueError, match="Unknown provider"):
            get_provider("nonexistent")

    def test_unknown_default_model_returns_fallback(self):
        assert default_model("nonexistent") == "gpt-4o"

    def test_get_provider_returns_cached_instance(self):
        reset_provider()
        p1 = get_provider("openai", api_key="test-key")
        p2 = get_provider("openai")
        assert p1 is p2

    def test_switch_provider_creates_new_instance(self):
        reset_provider()
        p1 = get_provider("openai", api_key="test-a")
        p2 = get_provider("claude", api_key="test-b")
        assert p1 is not p2
        assert isinstance(p1, OpenAIProvider)
        assert isinstance(p2, ClaudeProvider)

    def test_reset_provider(self):
        get_provider("openai", api_key="test")
        reset_provider()
        p = get_provider("claude", api_key="test")
        assert isinstance(p, ClaudeProvider)

    def test_default_provider_is_openai(self):
        reset_provider()
        p = get_provider()
        assert isinstance(p, OpenAIProvider)


class TestChatMessage:
    """ChatMessage dataclass tests."""

    def test_create_user_message(self):
        m = ChatMessage(role="user", content="hello")
        assert m.role == "user"
        assert m.content == "hello"

    def test_create_system_message(self):
        m = ChatMessage(role="system", content="You are helpful")
        assert m.role == "system"

    def test_create_assistant_message(self):
        m = ChatMessage(role="assistant", content="Hi there!")
        assert m.role == "assistant"


class TestChatResponse:
    """ChatResponse dataclass tests."""

    def test_minimal_response(self):
        r = ChatResponse(content="hi")
        assert r.content == "hi"
        assert r.model == ""
        assert r.usage is None

    def test_full_response(self):
        r = ChatResponse(
            content="Hello!",
            model="gpt-4o",
            usage={"prompt_tokens": 10, "completion_tokens": 2},
        )
        assert r.content == "Hello!"
        assert r.model == "gpt-4o"
        assert r.usage["prompt_tokens"] == 10
        assert r.usage["completion_tokens"] == 2


class TestOpenAIProvider:
    """OpenAI provider tests (mock-based, no API calls)."""

    def test_provider_name(self):
        p = OpenAIProvider(api_key="test", base_url="https://test.com/v1")
        assert p.name == "openai"

    def test_creates_client(self):
        p = OpenAIProvider(api_key="test-key", base_url="https://api.test.com/v1")
        assert p._client is not None

    def test_default_base_url(self):
        p = OpenAIProvider(api_key="test")
        assert "api.openai.com" in str(p._client.base_url)

    @pytest.mark.integration
    def test_chat_with_mock(self, mocker=None):
        """Demonstrate Provider.chat() interface with mocked client."""
        p = OpenAIProvider(api_key="test-key")
        # Mock the underlying OpenAI client
        from unittest.mock import MagicMock
        mock_resp = MagicMock()
        mock_resp.choices = [MagicMock()]
        mock_resp.choices[0].message.content = "Mock response"
        mock_resp.model = "gpt-4o"
        mock_resp.usage = MagicMock()
        mock_resp.usage.prompt_tokens = 5
        mock_resp.usage.completion_tokens = 2
        p._client.chat.completions.create = MagicMock(return_value=mock_resp)

        msgs = [ChatMessage(role="user", content="hi")]
        resp = p.chat(msgs, model="gpt-4o")

        assert resp.content == "Mock response"
        assert resp.model == "gpt-4o"
        assert resp.usage["prompt_tokens"] == 5

    @pytest.mark.integration
    def test_chat_stream_with_mock(self):
        """Demonstrate Provider.chat_stream() interface with mocked client."""
        p = OpenAIProvider(api_key="test-key")
        from unittest.mock import MagicMock
        mock_chunk1 = MagicMock()
        mock_chunk1.choices = [MagicMock()]
        mock_chunk1.choices[0].delta.content = "Hello "
        mock_chunk2 = MagicMock()
        mock_chunk2.choices = [MagicMock()]
        mock_chunk2.choices[0].delta.content = "World"
        p._client.chat.completions.create = MagicMock(
            return_value=[mock_chunk1, mock_chunk2]
        )

        msgs = [ChatMessage(role="user", content="hi")]
        chunks = list(p.chat_stream(msgs, model="gpt-4o"))

        assert chunks == ["Hello ", "World"]


class TestOllamaProvider:
    """Ollama provider tests."""

    def test_is_openai_provider(self):
        p = OllamaProvider()
        assert isinstance(p, OpenAIProvider)

    def test_name(self):
        p = OllamaProvider()
        assert p.name == "ollama"

    def test_default_url(self):
        p = OllamaProvider()
        assert "11434" in str(p._client.base_url)

    def test_custom_url(self):
        p = OllamaProvider(base_url="http://192.168.1.100:11434/v1")
        assert "192.168.1.100" in str(p._client.base_url)


class TestClaudeProvider:
    """Anthropic Claude provider tests."""

    @pytest.fixture(autouse=True)
    def mock_anthropic(self, mocker):
        """Mock Anthropic SDK to avoid real API connections."""
        mock_client = mocker.MagicMock()
        mock_anthropic_cls = mocker.patch("anthropic.Anthropic")
        mock_anthropic_cls.return_value = mock_client
        return mock_client

    def test_provider_name(self):
        p = ClaudeProvider(api_key="test-key")
        assert p.name == "claude"

    def test_split_messages_separates_system(self):
        p = ClaudeProvider(api_key="test")
        msgs = [
            ChatMessage(role="system", content="You are helpful"),
            ChatMessage(role="user", content="Hello"),
        ]
        system, conv = p._split_messages(msgs)
        assert system == "You are helpful"
        assert len(conv) == 1
        assert conv[0]["role"] == "user"

    def test_split_messages_no_system(self):
        p = ClaudeProvider(api_key="test")
        msgs = [
            ChatMessage(role="user", content="Hello"),
            ChatMessage(role="assistant", content="Hi"),
        ]
        system, conv = p._split_messages(msgs)
        assert system == ""
        assert len(conv) == 2

    def test_split_messages_multiple_system(self):
        p = ClaudeProvider(api_key="test")
        msgs = [
            ChatMessage(role="system", content="Rule 1"),
            ChatMessage(role="system", content="Rule 2"),
            ChatMessage(role="user", content="Hello"),
        ]
        system, conv = p._split_messages(msgs)
        assert "Rule 1" in system
        assert "Rule 2" in system
        assert len(conv) == 1


class TestGeminiProvider:
    """Google Gemini provider tests."""

    def test_provider_name(self):
        p = GeminiProvider(api_key="test-key")
        assert p.name == "gemini"

    def test_to_gemini_format(self):
        p = GeminiProvider(api_key="test")
        msgs = [
            ChatMessage(role="user", content="Hello"),
            ChatMessage(role="assistant", content="Hi"),
        ]
        result = p._to_gemini(msgs)
        assert len(result) == 2
        assert result[0]["role"] == "user"
        assert result[0]["parts"][0]["text"] == "Hello"
        assert result[1]["role"] == "model"
        assert result[1]["parts"][0]["text"] == "Hi"
