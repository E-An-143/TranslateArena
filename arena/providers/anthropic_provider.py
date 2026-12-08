"""Anthropic-compatible Messages adapter with separate text and thinking deltas."""
import json

from arena.config import LEGACY_API_DEFAULTS, MESSAGES_PATH
from .base_provider import CompletionDelta, ProviderError
from .http_provider import HttpProvider, RetryableStreamError, sse_data

MAX_OUTPUT_TOKENS = 32_000


class AnthropicProvider(HttpProvider):
    name = "Anthropic 兼容接口"
    completion_path = MESSAGES_PATH
    success_reason = "end_turn"
    truncated_reasons = ("max_tokens", "model_context_window_exceeded")

    def _auth_headers(self, key):
        version = "2026-10-21" if self.base_url == LEGACY_API_DEFAULTS["anthropic"][0] else "2023-06-01"
        headers = {"anthropic-version": version}
        if key:
            headers["x-api-key"] = key
        return headers

    def _completion_payload(self, model, messages, *, stream, json_output):
        system = [message["content"] for message in messages if message["role"] == "system"]
        if json_output:
            # The judge validates the JSON and repairs it if necessary.
            system.append("Return only a valid JSON object.")
        payload = {"model": model, "stream": stream, "max_tokens": MAX_OUTPUT_TOKENS,
                   "messages": [message for message in messages if message["role"] != "system"]}
        if system:
            payload["system"] = "\n\n".join(system)
        return payload

    @staticmethod
    def _delta(block):
        kind = block["type"]
        if kind in ("text", "text_delta"):
            text = block["text"]
            if not isinstance(text, str):
                raise ValueError
            return CompletionDelta(text=text)
        if kind in ("thinking", "thinking_delta"):
            thought = block["thinking"]
            if not isinstance(thought, str):
                raise ValueError
            return CompletionDelta(reasoning=thought)
        return CompletionDelta()

    def _read_completion(self, data):
        try:
            blocks = [self._delta(block) for block in data["content"]]
            finish_reason = data.get("stop_reason")
            usage = self._usage(data.get("usage"))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ProviderError(f"{self.name} 返回格式不完整，请重试。") from None
        return self._result(finish_reason, "".join(block.text for block in blocks),
                            "".join(block.reasoning for block in blocks), usage)

    async def _read_stream(self, response, on_delta):
        reasoning, content, usage = [], [], {}
        finish_reason = None

        async for data in sse_data(response):
            try:
                packet = json.loads(data)
                kind = packet["type"]
                if not isinstance(kind, str):
                    raise ValueError
                if kind == "message_start":
                    usage.update(self._usage(packet["message"].get("usage")))
                elif kind == "message_delta":
                    usage.update(self._usage(packet.get("usage")))
                    reason = packet["delta"].get("stop_reason")
                    if reason is not None:
                        finish_reason = reason
                elif kind == "error":
                    error_type = packet["error"]["type"]
                    if error_type in ("overloaded_error", "api_error", "rate_limit_error"):
                        raise RetryableStreamError(f"{self.name} 服务繁忙，已保留预览内容，请重试", usage=usage)
                    raise ProviderError(f"{self.name} 流式请求失败，已保留预览内容，请重试", usage=usage)
                elif kind in ("content_block_start", "content_block_delta"):
                    delta = self._delta(packet["content_block"] if kind == "content_block_start" else packet["delta"])
                    if delta.reasoning:
                        reasoning.append(delta.reasoning)
                    if delta.text:
                        content.append(delta.text)
                    if delta.reasoning or delta.text:
                        on_delta(delta)
                elif kind == "message_stop":
                    return self._result(finish_reason, "".join(content), "".join(reasoning), usage)
            except (KeyError, TypeError, ValueError, AttributeError):
                raise ProviderError(f"{self.name} 流式返回格式不完整，已保留预览内容，请重试", usage=usage) from None

        raise RetryableStreamError("翻译连接在完成前中断，已保留预览内容，可以单独重试", usage=usage)
