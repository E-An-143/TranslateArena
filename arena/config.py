"""Application defaults; network timing is not a user preference."""

DEFAULT_TARGET_LANGUAGE = "en"
DEFAULT_PROVIDER = "deepseek"
DEFAULT_MODEL = "deepseek-flash"
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_REASONING_EFFORT = "max"
REQUEST_TIMEOUT = 180

CHAT_COMPLETIONS_PATH = "/chat/completions"
MESSAGES_PATH = "/messages"

PROVIDERS = {
    "deepseek": "DeepSeek 预设",
    "openai": "OpenAI 格式",
    "anthropic": "Anthropic 格式",
}

# Preserve the destinations of keys configured in the previous app version.
LEGACY_API_DEFAULTS = {
    "openai": ("https://api.openai.com/v1", "gpt-5.4-mini"),
    "anthropic": ("https://api.anthropic.com/v1", "claude-sonnet-5-5"),
}

SYSTEMONE_PROVIDER = "systemone"
SYSTEMONE_ROLE_ID = "SystemOne"
AMD_TOKEN_FACTORY_BASE_URL = "https://developer.amd.com.cn/radeon/api/v1"
SYSTEMONE_PATH = "/systemone"
SYSTEMONE_ALLOWED_MODELS = ("Clef", "d3")
SYSTEMONE_MAX_BODY_BYTES = 4_800_000
SYSTEMONE_CONTEXT_LIMITS = {"Clef": 16_384, "d3": 32_768}
