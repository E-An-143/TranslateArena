"""Shared HTTP transport for the streaming model APIs."""
import asyncio
import logging
import random
import time

import httpx

from arena.config import REQUEST_TIMEOUT
from .base_provider import Completion, ProviderError

CONNECT_TIMEOUT = 30
RETRY_STATUSES = (429, 500, 502, 503, 504, 529)
RETRYABLE_NETWORK_ERRORS = (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError)


class RetryableStreamError(ProviderError):
    """The stream can be retried if it has emitted no output."""


async def sse_data(response):
    chunks = []
    async for line in response.aiter_lines():
        if line.startswith("data:"):
            chunks.append(line[5:].removeprefix(" "))
        elif not line and chunks:
            yield "\n".join(chunks)
            chunks.clear()
    if chunks:
        yield "\n".join(chunks)


class HttpProvider:
    base_url = ""
    requires_key = False

    def __init__(self, timeout: float = REQUEST_TIMEOUT, transport=None, retries: int = 2, *, base_url=None):
        self.timeout = timeout
        self.transport = transport
        self.retries = retries
        self.on_request = None
        if base_url is not None:
            self.base_url = base_url

    def _headers(self, key):
        if not self.base_url:
            raise ProviderError("尚未配置 Base URL，请前往设置", requests=0)
        key = (key or "").strip()
        if self.requires_key and not key:
            raise ProviderError(f"尚未配置 {self.name} API Key，请前往设置", requests=0)
        return {"Content-Type": "application/json", **self._auth_headers(key)}

    def _auth_headers(self, key):
        return {"Authorization": "Bearer " + key} if key else {}

    def _check_status(self, code):
        if code in (401, 403):
            raise ProviderError("API Key 无效或没有访问权限，请在设置中检查")
        if code == 402:
            raise ProviderError(f"{self.name} 账户余额不足，请检查账户")
        if code in (404, 405):
            raise ProviderError(f"接口不可用（HTTP {code}），请检查 API 格式、Base URL 和模型 ID")
        if code == 429:
            raise ProviderError("请求过于频繁，稍后可重试")
        if code >= 500:
            raise ProviderError(f"{self.name} 服务暂时不可用，稍后可重试")
        if code >= 300:
            raise ProviderError(f"{self.name} 拒绝了请求（HTTP {code}），请检查模型与输入长度")

    @staticmethod
    def _retry_delay(response, attempt):
        if response is not None:
            try:
                return min(10, max(0, float(response.headers.get("Retry-After", ""))))
            except ValueError:
                pass
        return min(8, 0.8 * 2 ** attempt + random.random() * 0.3)

    def _network_error(self, exc):
        if isinstance(exc, httpx.ConnectTimeout):
            message = f"连接 {self.name} 服务器超时，可以单独重试"
        elif isinstance(exc, httpx.TimeoutException):
            message = f"等待 {self.name} 响应超时，已保留预览内容，可以单独重试"
        elif isinstance(exc, httpx.ConnectError):
            message = f"无法建立到 {self.name} 的连接，请检查网络后单独重试"
        elif isinstance(exc, httpx.RemoteProtocolError):
            message = "服务器提前中断连接，已保留预览内容，可以单独重试"
        else:
            message = "连接中断，已保留预览内容，请检查网络后单独重试"
        # Record only the exception class. Request and response data can contain secrets.
        logging.getLogger("arena").warning("Network request failed kind=%s", type(exc).__name__)
        return ProviderError(message)

    def _client(self):
        timeout = httpx.Timeout(self.timeout, connect=min(CONNECT_TIMEOUT, self.timeout))
        return httpx.AsyncClient(base_url=self.base_url, timeout=timeout, transport=self.transport, trust_env=False)

    @staticmethod
    def _with_metrics(result, started, requests):
        result.requests = requests
        result.latency = time.monotonic() - started
        return result

    @staticmethod
    def _usage(value):
        if not isinstance(value, dict):
            return {}
        return {k: v for k, v in value.items() if isinstance(v, int) and not isinstance(v, bool) and v >= 0}

    def _result(self, finish_reason, text, reasoning, usage):
        if finish_reason in self.truncated_reasons:
            raise ProviderError("返回内容达到模型长度上限，请分段翻译，避免使用截断译文", usage=usage)
        if finish_reason is None:
            raise ProviderError(f"{self.name} 未返回完整结束标记，已保留预览内容，请重试", usage=usage)
        if finish_reason != self.success_reason:
            raise ProviderError("模型未完整生成译文，已保留预览内容，可以单独重试", usage=usage)
        text = text.strip()
        if not text:
            raise ProviderError("模型返回了空内容，已保留预览内容，请重试", usage=usage)
        return Completion(text, usage, reasoning=reasoning)

    async def _request(self, method, path, key, payload=None):
        headers = self._headers(key)
        started = time.monotonic()
        async with self._client() as client:
            for attempt in range(self.retries + 1):
                try:
                    if self.on_request:
                        self.on_request()
                    response = await client.request(method, path, headers=headers, json=payload)
                    if response.status_code in RETRY_STATUSES and attempt < self.retries:
                        await asyncio.sleep(self._retry_delay(response, attempt))
                        continue
                    self._check_status(response.status_code)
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

    async def complete(self, *, key, model, messages, json_output=False):
        if not model:
            raise ProviderError("尚未配置模型 ID，请前往设置", requests=0)
        payload = self._completion_payload(model, messages, stream=False, json_output=json_output)
        started = time.monotonic()
        data, requests = await self._request("POST", self.completion_path, key, payload)
        try:
            return self._with_metrics(self._read_completion(data), started, requests)
        except ProviderError as exc:
            self._with_metrics(exc, started, requests)
            raise

    async def stream_complete(self, *, key, model, messages, on_delta, json_output=False):
        headers = self._headers(key)
        if not model:
            raise ProviderError("尚未配置模型 ID，请前往设置", requests=0)
        headers["Accept"] = "text/event-stream"
        payload = self._completion_payload(model, messages, stream=True, json_output=json_output)
        started = time.monotonic()
        async with self._client() as client:
            for attempt in range(self.retries + 1):
                received_content = False

                def forward(delta):
                    nonlocal received_content
                    received_content = received_content or bool(delta.reasoning or delta.text)
                    on_delta(delta)

                try:
                    if self.on_request:
                        self.on_request()
                    async with client.stream("POST", self.completion_path, headers=headers, json=payload) as response:
                        if response.status_code in RETRY_STATUSES and attempt < self.retries:
                            delay = self._retry_delay(response, attempt)
                        else:
                            self._check_status(response.status_code)
                            result = await self._read_stream(response, forward)
                            return self._with_metrics(result, started, attempt + 1)
                    await asyncio.sleep(delay)
                except httpx.HTTPError as exc:
                    if not received_content and isinstance(exc, RETRYABLE_NETWORK_ERRORS) and attempt < self.retries:
                        await asyncio.sleep(self._retry_delay(None, attempt))
                        continue
                    raise self._with_metrics(self._network_error(exc), started, attempt + 1) from None
                except ProviderError as exc:
                    if not received_content and isinstance(exc, RetryableStreamError) and attempt < self.retries:
                        await asyncio.sleep(self._retry_delay(None, attempt))
                        continue
                    self._with_metrics(exc, started, attempt + 1)
                    raise

    async def test_connection(self, key, model=None):
        # Compatible gateways can implement generation without exposing model metadata.
        await self.stream_complete(key=key, model=model, on_delta=lambda _: None,
                                   messages=[{"role": "user", "content": "Reply only with OK."}])
        return [model]
