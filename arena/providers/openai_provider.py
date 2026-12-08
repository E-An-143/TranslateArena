"""OpenAI-compatible Chat Completions at a configured address."""
from arena.config import LEGACY_API_DEFAULTS
from .chat_completions import ChatCompletionsProvider


class OpenAIProvider(ChatCompletionsProvider):
    name = "OpenAI 兼容接口"

    def _completion_payload(self, model, messages, *, stream, json_output):
        payload = super()._completion_payload(model, messages, stream=stream, json_output=json_output)
        # Preserve the old request options for existing direct OpenAI configurations.
        if self.base_url == LEGACY_API_DEFAULTS["openai"][0]:
            if not model.removeprefix("ft:").startswith(("gpt-3.5", "gpt-4")):
                payload["messages"] = [{**message, "role": "developer"} if message["role"] == "system" else message
                                       for message in messages]
            if stream:
                payload["stream_options"] = {"include_usage": True}
            if json_output:
                payload["response_format"] = {"type": "json_object"}
        return payload
