from .anthropic_provider import AnthropicProvider
from .deepseek_provider import DeepSeekProvider
from .openai_provider import OpenAIProvider

PROVIDER_FACTORIES = {
    "deepseek": DeepSeekProvider,
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
}
