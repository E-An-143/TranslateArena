"""DeepSeek's Chat Completions endpoint and thinking options."""
from arena.config import DEEPSEEK_BASE_URL, DEFAULT_REASONING_EFFORT
from .base_provider import ProviderError
from .chat_completions import ChatCompletionsProvider

class DeepSeekProvider(ChatCompletionsProvider):
    name = "DeepSeek"
    base_url = DEEPSEEK_BASE_URL
    requires_key = True

    def _completion_payload(self, model, messages, *, stream, json_output):
        payload = super()._completion_payload(model, messages, stream=stream, json_output=json_output)
        # Use the API's output budget at maximum reasoning effort.
        payload.update(thinking={"type": "enabled"}, reasoning_effort=DEFAULT_REASONING_EFFORT)
        if stream:
            payload["stream_options"] = {"include_usage": True}
        if json_output:
            payload["response_format"] = {"type": "json_object"}
        return payload

    async def test_connection(self, key, model=None):
        data, _ = await self._request("GET", "/models", key)
        try:
            return [item["id"] for item in data["data"] if isinstance(item.get("id"), str)]
        except (KeyError, TypeError, AttributeError):
            raise ProviderError("连接成功，但模型列表格式无法识别。") from None
