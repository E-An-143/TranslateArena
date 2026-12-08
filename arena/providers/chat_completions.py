"""Chat Completions protocol shared by DeepSeek and OpenAI."""
import json

from arena.config import CHAT_COMPLETIONS_PATH
from .base_provider import CompletionDelta, ProviderError
from .http_provider import HttpProvider, RetryableStreamError, sse_data


class ChatCompletionsProvider(HttpProvider):
    completion_path = CHAT_COMPLETIONS_PATH
    success_reason = "stop"
    truncated_reasons = ("length",)

    def _completion_payload(self, model, messages, *, stream, json_output):
        # The judge prompt requests JSON. Generic servers need only the base protocol fields.
        return {"model": model, "messages": messages, "stream": stream}

    @staticmethod
    def _delta(data):
        thought, text = data.get("reasoning_content"), data.get("content")
        thought = "" if thought is None else thought
        text = "" if text is None else text
        if not isinstance(thought, str) or not isinstance(text, str):
            raise ValueError
        return CompletionDelta(thought, text)

    def _read_completion(self, data):
        try:
            choice = data["choices"][0]
            message = choice["message"]
            finish_reason = "refusal" if message.get("refusal") else choice.get("finish_reason")
            delta = self._delta(message)
            usage = self._usage(data.get("usage"))
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise ProviderError(f"{self.name} 返回格式不完整，请重试。") from None
        return self._result(finish_reason, delta.text, delta.reasoning, usage)

    async def _read_stream(self, response, on_delta):
        reasoning, content, usage = [], [], {}
        finish_reason = None
        refused = False

        async for data in sse_data(response):
            if data == "[DONE]":
                return self._result("refusal" if refused else finish_reason,
                                    "".join(content), "".join(reasoning), usage)
            try:
                packet = json.loads(data)
                if not isinstance(packet, dict) or "error" in packet:
                    raise ValueError
                usage.update(self._usage(packet.get("usage")))
                choices = packet["choices"]
                if not isinstance(choices, list):
                    raise ValueError
                if not choices:
                    continue  # Usage-only chunk.
                choice = choices[0]
                message = choice.get("delta")
                if message is None:
                    message = {}
                delta = self._delta(message)
                refused = refused or bool(message.get("refusal"))
                reason = choice.get("finish_reason")
                if reason is not None:
                    finish_reason = reason
            except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                raise ProviderError(f"{self.name} 流式返回格式不完整，已保留预览内容，请重试", usage=usage) from None
            if delta.reasoning:
                reasoning.append(delta.reasoning)
            if delta.text:
                content.append(delta.text)
            if delta.reasoning or delta.text:
                on_delta(delta)

        raise RetryableStreamError("翻译连接在完成前中断，已保留预览内容，可以单独重试", usage=usage)
