"""Serializable product models. Credentials are intentionally absent."""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from uuid import uuid4

import httpx

from arena.config import (AMD_TOKEN_FACTORY_BASE_URL, CHAT_COMPLETIONS_PATH, DEEPSEEK_BASE_URL, DEFAULT_MODEL, DEFAULT_PROVIDER,
                          LEGACY_API_DEFAULTS, MESSAGES_PATH, PROVIDERS, SYSTEMONE_ALLOWED_MODELS,
                          SYSTEMONE_PATH, SYSTEMONE_PROVIDER, SYSTEMONE_ROLE_ID)
from arena.translation_styles import TRANSLATION_STYLES

AGENT_IDS = ("A", "B", "C")
ROLE_IDS = (*AGENT_IDS, "Judge")
CREDENTIAL_ROLE_IDS = (*ROLE_IDS, SYSTEMONE_ROLE_ID)
ROUTES = ("literal", "free")
CULTURAL_DIRECTIONS = ("foreignizing", "domesticating")
MODEL_ID = re.compile(r"[A-Za-z0-9_./:@+~-]{1,255}")


def valid_model_id(value):
    return (isinstance(value, str) and not value.startswith(("sk-", "http://", "https://"))
            and MODEL_ID.fullmatch(value) is not None)


def normalize_model_ids(values):
    return list(dict.fromkeys(model for model in values if valid_model_id(model)))


def normalize_base_url(provider, value, *, strip_endpoint=True):
    """Keep the API prefix, including when a complete generation endpoint is pasted."""
    value = value.strip()
    if not value:
        return ""
    message = "请输入有效的 Base URL，地址应包含 http:// 或 https://，可附带 API 路径。"
    if any(char.isspace() or not char.isprintable() for char in value):
        raise ValueError(message)
    try:
        url = httpx.URL(value)
    except (httpx.InvalidURL, ValueError):
        raise ValueError(message) from None
    if url.scheme not in ("https", "http") or not url.host or (url.port is not None and not 0 < url.port < 65536):
        raise ValueError(message)
    if url.userinfo or any(char in value for char in "?#\\"):
        raise ValueError("Base URL 只接受协议、主机和路径。请在 API Key 字段填写凭据。")
    path = url.raw_path.rstrip(b"/")
    if strip_endpoint:
        endpoint = {"anthropic": MESSAGES_PATH, SYSTEMONE_PROVIDER: SYSTEMONE_PATH}.get(provider, CHAT_COMPLETIONS_PATH)
        path = path.removesuffix(endpoint.encode("ascii"))
    return str(url.copy_with(raw_path=path or b"/")).rstrip("/")


@dataclass
class AgentConfig:
    id: str = "A"
    route: str = "literal"
    cultural_direction: str = "foreignizing"
    style: str = "general"

    @classmethod
    def from_dict(cls, value: dict) -> AgentConfig:
        allowed = {f.name for f in fields(cls)}
        data = {k: v for k, v in value.items() if k in allowed}
        # Legacy positions are read only for migration; current data stores a direction.
        if "cultural_direction" not in data:
            legacy_position = value.get("domestication", value.get("freedom"))
            if legacy_position is not None:
                data["cultural_direction"] = "domesticating" if int(legacy_position) >= 50 else "foreignizing"
        result = cls(**data)
        if result.id not in AGENT_IDS:
            raise ValueError("无效的 Agent 标识")
        if result.route not in ROUTES:
            result.route = "literal"
        if result.cultural_direction not in CULTURAL_DIRECTIONS:
            result.cultural_direction = "foreignizing"
        if result.style not in TRANSLATION_STYLES:
            result.style = "general"
        return result


@dataclass
class ApiConfig:
    provider: str = DEFAULT_PROVIDER
    models: dict[str, str] = field(default_factory=dict)
    base_urls: dict[str, str] = field(default_factory=dict)
    available_models: list[str] = field(default_factory=list)
    cleared: bool = False

    @property
    def default_model(self) -> str:
        return DEFAULT_MODEL if self.provider == DEFAULT_PROVIDER else ""

    @property
    def model(self) -> str:
        if self.cleared:
            return ""
        return self.models.get(self.provider, self.default_model)

    @property
    def base_url(self) -> str:
        if self.cleared:
            return ""
        return DEEPSEEK_BASE_URL if self.provider == DEFAULT_PROVIDER else self.base_urls.get(self.provider, "")

    @property
    def requires_key(self) -> bool:
        return self.provider == DEFAULT_PROVIDER

    def is_ready(self, has_key: bool) -> bool:
        return bool(self.base_url and self.model and (has_key or not self.requires_key))

    @classmethod
    def from_dict(cls, value) -> ApiConfig:
        if not isinstance(value, dict):
            return cls()
        if value.get("cleared") is True:
            return cls(cleared=True)
        provider = value.get("provider")
        if not isinstance(provider, str) or provider not in PROVIDERS:
            provider = DEFAULT_PROVIDER
        stored_models = value.get("models")
        models = {name: model for name, model in stored_models.items()
                  if name in PROVIDERS and valid_model_id(model)} if isinstance(stored_models, dict) else {}
        base_urls = {}
        stored_urls = value.get("base_urls")
        if isinstance(stored_urls, dict):
            for name, url in stored_urls.items():
                if name in LEGACY_API_DEFAULTS and isinstance(url, str):
                    try:
                        base_urls[name] = normalize_base_url(name, url, strip_endpoint=False)
                    except ValueError:
                        continue
        elif "base_urls" not in value:
            for name, (url, model) in LEGACY_API_DEFAULTS.items():
                if name == provider or name in models:
                    base_urls[name] = url
                    models.setdefault(name, model)
        available = value.get("available_models")
        return cls(provider, models, base_urls, normalize_model_ids(available) if isinstance(available, list) else [])


@dataclass
class JudgePreferences:
    llm_enabled: bool = True
    systemone_enabled: bool = False
    systemone_models: list[str] = field(default_factory=lambda: ["d3"])
    systemone_base_url: str = AMD_TOKEN_FACTORY_BASE_URL

    @classmethod
    def from_dict(cls, value) -> JudgePreferences:
        if not isinstance(value, dict):
            return cls()
        raw_llm = value.get("llm_enabled")
        llm_enabled = raw_llm if isinstance(raw_llm, bool) else True
        raw_sys = value.get("systemone_enabled")
        systemone_enabled = raw_sys if isinstance(raw_sys, bool) else False
        raw_models = value.get("systemone_models")
        if isinstance(raw_models, list):
            selected = [m for m in SYSTEMONE_ALLOWED_MODELS if m in raw_models]
        else:
            selected = ["d3"]
        raw_url = value.get("systemone_base_url", AMD_TOKEN_FACTORY_BASE_URL)
        try:
            base_url = normalize_base_url(SYSTEMONE_PROVIDER, raw_url) if isinstance(raw_url, str) else AMD_TOKEN_FACTORY_BASE_URL
        except ValueError:
            base_url = AMD_TOKEN_FACTORY_BASE_URL
        return cls(
            llm_enabled=llm_enabled,
            systemone_enabled=systemone_enabled,
            systemone_models=selected,
            systemone_base_url=base_url,
        )

    def active_evaluators(self) -> list[str]:
        result = []
        if self.llm_enabled:
            result.append("LLM")
        if self.systemone_enabled:
            result.extend(m for m in SYSTEMONE_ALLOWED_MODELS if m in self.systemone_models)
        return result


@dataclass
class Settings:
    agents: list[AgentConfig] = field(default_factory=lambda: [AgentConfig(id=i) for i in AGENT_IDS])
    api: dict[str, ApiConfig] = field(default_factory=lambda: {role: ApiConfig() for role in ROLE_IDS})
    judge: JudgePreferences = field(default_factory=JudgePreferences)

    @classmethod
    def from_dict(cls, value: dict) -> Settings:
        agents = {a.get("id"): a for a in value.get("agents", []) if isinstance(a, dict)}
        api = value.get("api")
        if not isinstance(api, dict):
            api = {}
        return cls(
            agents=[AgentConfig.from_dict(agents.get(i, {"id": i})) for i in AGENT_IDS],
            api={role: ApiConfig.from_dict(api.get(role)) for role in ROLE_IDS},
            judge=JudgePreferences.from_dict(value.get("judge")),
        )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Candidate:
    id: str
    status: str = "queued"
    text: str = ""
    reasoning: str = ""
    preview: str = ""
    error: str = ""
    usage: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict) -> Candidate:
        return cls(**{k: v for k, v in value.items() if k in {f.name for f in fields(cls)}})


@dataclass
class TranslationRecord:
    source: str
    target_language: str
    agents: list[AgentConfig]
    id: str = field(default_factory=lambda: str(uuid4()))
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    candidates: dict[str, Candidate] = field(default_factory=lambda: {i: Candidate(i) for i in AGENT_IDS})
    stage: str = "ready"
    active_judges: list[str] = field(default_factory=list)
    judge: dict = field(default_factory=dict)
    llm_judge_status: str = ""
    llm_judge_error: str = ""
    judge_reasoning: str = ""
    judge_preview: str = ""
    judge_attempt: int = 0
    systemone_judges: dict[str, dict] = field(default_factory=dict)
    error: str = ""
    elapsed: float = 0.0
    judge_latency: float = 0.0
    judge_usage: dict = field(default_factory=dict)
    call_count: int = 0
    demo: bool = False

    def to_dict(self) -> dict:
        data = asdict(self)
        data["candidates"] = {k: v.to_dict() for k, v in self.candidates.items()}
        return data

    @classmethod
    def from_dict(cls, value: dict) -> TranslationRecord:
        data = {k: v for k, v in value.items() if k in {f.name for f in fields(cls)}}
        data["agents"] = [AgentConfig.from_dict(a) for a in data["agents"]]
        data["candidates"] = {i: Candidate.from_dict(data.get("candidates", {}).get(i, {"id": i})) for i in AGENT_IDS}
        raw_active = data.get("active_judges")
        if isinstance(raw_active, list):
            allowed = ("LLM", *SYSTEMONE_ALLOWED_MODELS)
            data["active_judges"] = [item for item in dict.fromkeys(raw_active) if item in allowed]
        elif "active_judges" in data:
            data["active_judges"] = []
        raw_status = data.get("llm_judge_status")
        if not isinstance(raw_status, str) or raw_status not in ("", "running", "completed", "error", "cancelled"):
            data.pop("llm_judge_status", None)
        if "llm_judge_error" in data and not isinstance(data["llm_judge_error"], str):
            data["llm_judge_error"] = ""
        # Legacy verdicts and their raw previews may contain a duplicate translation.
        raw_judge = data.get("judge")
        if isinstance(raw_judge, dict):
            data["judge"] = {key: val for key, val in raw_judge.items() if key != "final_translation"}
        raw_preview = data.get("judge_preview")
        if isinstance(raw_preview, str) and '"final_translation"' in raw_preview:
            data["judge_preview"] = ""
        raw_sys = data.get("systemone_judges")
        if isinstance(raw_sys, dict):
            data["systemone_judges"] = {
                key: {name: value for name, value in verdict.items() if name != "final_translation"}
                for key, verdict in raw_sys.items()
                if key in SYSTEMONE_ALLOWED_MODELS and isinstance(verdict, dict)
            }
        elif "systemone_judges" in data:
            data["systemone_judges"] = {}
        return cls(**data)
