"""Google Gemini provider."""

from providers.base import Provider, ChatMessage, ChatResponse


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, api_key: str = ""):
        from google import genai
        self._client = genai.Client(api_key=api_key)

    def _to_gemini(self, messages: list[ChatMessage]) -> list[dict]:
        """Convert ChatMessage list to Gemini contents format."""
        parts = []
        for m in messages:
            role = "model" if m.role == "assistant" else "user"
            parts.append({"role": role, "parts": [{"text": m.content}]})
        return parts

    def chat(self, messages: list[ChatMessage], model: str,
             max_tokens: int = 4096, temperature: float = 0.7) -> ChatResponse:
        system = ""
        conv = []
        for m in messages:
            if m.role == "system":
                system += m.content + "\n"
            else:
                conv.append(m)

        gemini_msgs = self._to_gemini(conv)
        config = {
            "max_output_tokens": max_tokens,
            "temperature": temperature,
        }
        if system.strip():
            config["system_instruction"] = system.strip()

        resp = self._client.models.generate_content(
            model=model,
            contents=gemini_msgs,
            config=config,
        )
        return ChatResponse(content=resp.text or "", model=model)

    def chat_stream(self, messages: list[ChatMessage], model: str,
                    max_tokens: int = 4096, temperature: float = 0.7):
        system = ""
        conv = []
        for m in messages:
            if m.role == "system":
                system += m.content + "\n"
            else:
                conv.append(m)

        gemini_msgs = self._to_gemini(conv)
        config = {
            "max_output_tokens": max_tokens,
            "temperature": temperature,
        }
        if system.strip():
            config["system_instruction"] = system.strip()

        stream = self._client.models.generate_content_stream(
            model=model,
            contents=gemini_msgs,
            config=config,
        )
        for chunk in stream:
            if chunk.text:
                yield chunk.text
