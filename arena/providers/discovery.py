"""Discover a generation protocol at the address supplied by the user."""
import asyncio
import re
from dataclasses import dataclass, field

import httpx

from arena.config import CHAT_COMPLETIONS_PATH, DEEPSEEK_BASE_URL, DEFAULT_MODEL, MESSAGES_PATH
from arena.models import normalize_model_ids
from .base_provider import ProviderError

PROBE_TIMEOUT = 5
REQUIRED_FIELDS = {"model", "messages", "max_tokens"}
MISSING_FIELD = re.compile(r"\b(?:model|messages|max_tokens)\b.*\b(?:required|missing|empty|must)\b|"
                           r"\b(?:required|missing|empty)\b.*\b(?:model|messages|max_tokens)\b", re.I)


@dataclass(frozen=True)
class ApiEndpoint:
    provider: str
    base_url: str
    explicit: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class ApiDiscovery:
    endpoint: ApiEndpoint
    models: list[str]
    model: str = ""


def endpoint_candidates(address, preferred=None):
    for provider, path in (("openai", CHAT_COMPLETIONS_PATH), ("anthropic", MESSAGES_PATH)):
        if address.endswith(path):
            base_url = address.removesuffix(path).rstrip("/")
            if provider == "openai" and base_url == DEEPSEEK_BASE_URL:
                provider = "deepseek"
            return (ApiEndpoint(provider, base_url, explicit=True),)

    if address == DEEPSEEK_BASE_URL:
        return (ApiEndpoint("deepseek", address),)

    path = httpx.URL(address).path.rstrip("/")
    bases = [address]
    if not re.fullmatch(r"v\d+[\w.-]*", path.rsplit("/", 1)[-1]):
        if path:
            bases.append(address + "/v1")
        else:
            bases.insert(0, address + "/v1")
    choices = [ApiEndpoint(provider, base) for base in bases for provider in ("openai", "anthropic")]
    if preferred in choices:
        choices.remove(preferred)
        choices.insert(0, preferred)
    return tuple(choices)


def _json(response):
    try:
        value = response.json()
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _is_generation_endpoint(response, endpoint):
    body = _json(response)
    if response.is_success:
        if endpoint.provider == "anthropic":
            return body.get("type") == "message" and isinstance(body.get("content"), list)
        return isinstance(body.get("choices"), list)
    if response.status_code not in (400, 422):
        return False
    if endpoint.explicit:
        return True
    error = body.get("error")
    if isinstance(error, dict):
        field, message = error.get("param"), error.get("message")
        if error.get("type") == "invalid_request_error" and (body.get("type") == "error") == (endpoint.provider == "anthropic"):
            return True
        if isinstance(field, str) and field.split(".")[0] in REQUIRED_FIELDS:
            return True
        if isinstance(message, str) and MISSING_FIELD.search(message):
            return True
    detail = body.get("detail")
    if isinstance(detail, list):
        return any(isinstance(item, dict) and isinstance(item.get("loc"), list)
                   and any(part in REQUIRED_FIELDS for part in item["loc"] if isinstance(part, str)) for item in detail)
    return isinstance(detail, str) and MISSING_FIELD.search(detail) is not None


async def _identify(provider, endpoint, key, suggested_model):
    if endpoint.provider == "deepseek":
        models = await asyncio.wait_for(provider.test_connection(key), PROBE_TIMEOUT)
        return ApiDiscovery(endpoint, normalize_model_ids(models), suggested_model or DEFAULT_MODEL)

    async with provider._client() as client:
        headers = provider._headers(key)
        # An empty request checks routing and validation without sending source text.
        probe = await asyncio.wait_for(client.post(provider.completion_path, headers=headers, json={}), PROBE_TIMEOUT)
        found = _is_generation_endpoint(probe, endpoint)
        if not found and probe.status_code in (401, 403, 429, 500, 502, 503, 504, 529):
            provider._check_status(probe.status_code)
        if not found and probe.status_code in (404, 405):
            return None
        try:
            response = await asyncio.wait_for(client.get("/models", headers=headers), PROBE_TIMEOUT)
            metadata = _json(response) if response.is_success else {}
        except (httpx.HTTPError, asyncio.TimeoutError):
            metadata = {}

    entries = metadata.get("data")
    models = normalize_model_ids(item.get("id") for item in entries if isinstance(item, dict)) if isinstance(entries, list) else []
    model = suggested_model or (models[0] if len(models) == 1 and not metadata.get("has_more") else "")
    if not found:
        if not model:
            return None
        # Some gateways only return a generic error for an incomplete payload.
        await asyncio.wait_for(provider.test_connection(key, model), PROBE_TIMEOUT * 2)
    return ApiDiscovery(endpoint, models, model)


async def discover_api(endpoints, keys, model_hints, make_provider):
    failures = []
    network_errors = 0
    for endpoint in endpoints:
        provider = make_provider(endpoint.provider, endpoint.base_url, PROBE_TIMEOUT)
        try:
            result = await _identify(provider, endpoint, keys.get(endpoint, ""), model_hints.get(endpoint, ""))
            if result is not None:
                return result
        except ProviderError as exc:
            failures.append(exc)
        except (httpx.HTTPError, asyncio.TimeoutError):
            network_errors += 1
    if failures:
        raise failures[0]
    if network_errors == len(endpoints):
        raise ProviderError("无法连接到 Base URL，请检查地址和网络。", requests=0)
    raise ProviderError("无法识别 API。请检查 Base URL，或粘贴完整的生成接口地址。", requests=0)
