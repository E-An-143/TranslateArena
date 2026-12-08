"""AMD Token Factory SystemOne decision model adapter."""
import json
import math
import time
from dataclasses import dataclass, field

import httpx

from arena.config import (AMD_TOKEN_FACTORY_BASE_URL, SYSTEMONE_ALLOWED_MODELS, SYSTEMONE_MAX_BODY_BYTES,
                          SYSTEMONE_PATH)
from .base_provider import ProviderError
from .http_provider import HttpProvider, RETRYABLE_NETWORK_ERRORS, RETRY_STATUSES


@dataclass
class SystemOneResult:
    model: str
    answers: dict
    usage: dict = field(default_factory=dict)
    diagnostics: dict = field(default_factory=dict)
    latency: float = 0.0
    requests: int = 1


def _extract_error_hint(response) -> str:
    """Inspect error metadata internally for classification without exposing raw payloads."""
    try:
        body = response.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    parts = []
    err = body.get("error")
    if isinstance(err, dict) and isinstance(err.get("message"), str):
        parts.append(err["message"])
    detail = body.get("detail")
    if isinstance(detail, str):
        parts.append(detail)
    elif isinstance(detail, dict):
        nested = detail.get("error")
        if isinstance(nested, dict) and isinstance(nested.get("message"), str):
            parts.append(nested["message"])
    elif isinstance(detail, list):
        for item in detail:
            if isinstance(item, dict) and isinstance(item.get("msg"), str):
                parts.append(item["msg"])
    return " ".join(parts).lower()


class SystemOneProvider(HttpProvider):
    name = "AMD Token Factory (SystemOne)"
    base_url = AMD_TOKEN_FACTORY_BASE_URL
    requires_key = True
    decision_path = SYSTEMONE_PATH

    def _check_decision_status(self, response, model: str):
        code = response.status_code
        if code == 400:
            hint = _extract_error_hint(response)
            if any(tok in hint for tok in ("token", "length", "context", "32768", "16384", "5 mb", "5mb", "too long", "exceed")):
                raise ProviderError(f"{model} 输入超过上下文长度上限，请缩短或分段原文")
            if "instruction" in hint:
                raise ProviderError(f"{model} 决策请求参数无效，请检查模型配置")
            raise ProviderError(f"{model} 请求被拒绝（HTTP 400），请检查输入长度与配置")
        if code == 422:
            raise ProviderError(f"{model} 决策请求格式被服务端拒绝（HTTP 422），请检查配置或稍后重试")
        self._check_status(code)

    async def _request_decision(self, key: str, encoded_body: bytes, model: str):
        headers = self._headers(key)
        started = time.monotonic()
        import asyncio
        async with self._client() as client:
            for attempt in range(self.retries + 1):
                try:
                    if self.on_request:
                        self.on_request()
                    response = await client.request("POST", self.decision_path, headers=headers, content=encoded_body)
                    if response.status_code in RETRY_STATUSES and attempt < self.retries:
                        await asyncio.sleep(self._retry_delay(response, attempt))
                        continue
                    self._check_decision_status(response, model)
                    try:
                        return response.json(), attempt + 1
                    except ValueError:
                        raise ProviderError(f"{self.name} 返回了无法读取的数据，请重试。") from None
                except httpx.HTTPError as exc:
                    if isinstance(exc, RETRYABLE_NETWORK_ERRORS) and attempt < self.retries:
                        await asyncio.sleep(self._retry_delay(None, attempt))
                        continue
                    raise self._with_metrics(self._network_error(exc), started, attempt + 1) from None
                except ProviderError as exc:
                    self._with_metrics(exc, started, attempt + 1)
                    raise

    async def complete(self, *, key: str, model: str, messages: list[dict], json_output: bool = False):
        raise ProviderError("SystemOne 仅支持结构化决策接口，不支持对话补全。", requests=0)

    async def stream_complete(self, *, key: str, model: str, messages: list[dict], on_delta, json_output: bool = False):
        raise ProviderError("SystemOne 仅支持结构化决策接口，不支持流式对话。", requests=0)

    async def decide(self, *, key: str, model: str, state, questions: dict) -> SystemOneResult:
        if model not in SYSTEMONE_ALLOWED_MODELS:
            raise ProviderError("仅支持 AMD Token Factory 的 Clef 和 d3 模型", requests=0)
        if not isinstance(questions, dict) or not questions:
            raise ProviderError("SystemOne 决策问题为空", requests=0)
        payload = {"model": model, "state": state, "questions": questions}
        encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(encoded) > SYSTEMONE_MAX_BODY_BYTES:
            raise ProviderError("请求内容超出 SystemOne 大小上限（5 MB），请分段翻译", requests=0)
        started = time.monotonic()
        data, requests = await self._request_decision(key, encoded, model)
        try:
            if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
                raise ProviderError(f"{self.name} 返回格式不完整，请重试。")
            usage = self._usage(data.get("usage"))
            raw_diag = data.get("diagnostics")
            diagnostics = raw_diag if isinstance(raw_diag, dict) else {}
            result = SystemOneResult(model=model, answers=data["answers"], usage=usage, diagnostics=diagnostics)
            return self._with_metrics(result, started, requests)
        except ProviderError as exc:
            self._with_metrics(exc, started, requests)
            raise

    async def test_connection(self, key: str, models: list[str] | None = None) -> list[str]:
        targets = [m for m in SYSTEMONE_ALLOWED_MODELS if models and m in models] or ["d3"]
        verified = []
        for model in targets:
            res = await self.decide(
                key=key,
                model=model,
                state="TranslateArena connectivity check.",
                questions={"ok": {"type": "noul", "instructions": "Is this a connectivity check?"}},
            )
            ok_ans = res.answers.get("ok")
            if not isinstance(ok_ans, dict):
                raise ProviderError(f"SystemOne ({model}) 测试返回格式不完整。")
            value = ok_ans.get("noul")
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or not -1e-6 <= value <= 1.0 + 1e-6):
                raise ProviderError(f"SystemOne ({model}) 测试返回概率无效。")
            verified.append(model)
        return verified
