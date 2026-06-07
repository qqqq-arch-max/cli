"""Anthropic Claude provider."""

from providers.base import Provider, ChatMessage, ChatResponse


class ClaudeProvider(Provider):
    name = "claude"

    def __init__(self, api_key: str = ""):
        from anthropic import Anthropic
        self._client = Anthropic(api_key=api_key)

    def _split_messages(self, messages: list[ChatMessage]) -> tuple[str, list[dict]]:
        """Separate system prompt from conversation messages."""
        system = ""
        conv = []
        for m in messages:
            if m.role == "system":
                system += m.content + "\n"
            else:
                conv.append({"role": m.role, "content": m.content})
        return system.strip(), conv

    def chat(self, messages: list[ChatMessage], model: str,
             max_tokens: int = 4096, temperature: float = 0.7) -> ChatResponse:
        system, conv = self._split_messages(messages)

        kwargs: dict = {
            "model": model,
            "messages": conv,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system:
            kwargs["system"] = system

        resp = self._client.messages.create(**kwargs)
        text = ""
        for block in resp.content:
            if block.type == "text":
                text += block.text

        usage = None
        if resp.usage:
            usage = {
                "prompt_tokens": resp.usage.input_tokens,
                "completion_tokens": resp.usage.output_tokens,
            }
        return ChatResponse(content=text, model=resp.model, usage=usage)

    def chat_stream(self, messages: list[ChatMessage], model: str,
                    max_tokens: int = 4096, temperature: float = 0.7):
        system, conv = self._split_messages(messages)

        kwargs = {
            "model": model,
            "messages": conv,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if system:
            kwargs["system"] = system

        with self._client.messages.stream(**kwargs) as stream:
            for text in stream.text_stream:
                yield text
