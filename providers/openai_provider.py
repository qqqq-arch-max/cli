"""OpenAI-compatible provider (OpenAI, DeepSeek, vLLM, API proxies, etc.)."""

from providers.base import Provider, ChatMessage, ChatResponse


class OpenAIProvider(Provider):
    name = "openai"

    def __init__(self, api_key: str = "", base_url: str = ""):
        from openai import OpenAI
        url = (base_url or "https://api.openai.com/v1").rstrip("/")
        self._client = OpenAI(api_key=api_key or "not-needed", base_url=url)
        self._base_url = url

    def chat(self, messages: list[ChatMessage], model: str,
             max_tokens: int = 4096, temperature: float = 0.7) -> ChatResponse:
        resp = self._client.chat.completions.create(
            model=model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            max_tokens=max_tokens,
            temperature=temperature,
        )
        choice = resp.choices[0]
        usage = None
        if resp.usage:
            usage = {
                "prompt_tokens": resp.usage.prompt_tokens,
                "completion_tokens": resp.usage.completion_tokens,
            }
        return ChatResponse(
            content=choice.message.content or "",
            model=resp.model or model,
            usage=usage,
        )

    def chat_stream(self, messages: list[ChatMessage], model: str,
                    max_tokens: int = 4096, temperature: float = 0.7):
        stream = self._client.chat.completions.create(
            model=model,
            messages=[{"role": m.role, "content": m.content} for m in messages],
            max_tokens=max_tokens,
            temperature=temperature,
            stream=True,
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                yield chunk.choices[0].delta.content
