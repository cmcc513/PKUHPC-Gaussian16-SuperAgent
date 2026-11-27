"""Provider registry."""

from __future__ import annotations

from ..domain.models import ModelConfig
from .anthropic import AnthropicProvider
from .base import ModelProvider, ModelReply, ProviderTest, ToolCall, ToolSpec
from .deepseek import DeepSeekProvider
from .gemini import GeminiProvider
from .openai_responses import OpenAIProvider
from .search import (
    CrossrefRecord,
    SearchResult,
    SearchService,
    brave_search,
    crossref_lookup,
    deepseek_search,
    tavily_search,
)

DEFAULT_BASE_URLS = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta",
    "deepseek": "https://api.deepseek.com",
}

PROVIDER_LABELS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "gemini": "Google",
    "deepseek": "DeepSeek",
}


def create_model_provider(config: ModelConfig, api_key: str) -> ModelProvider:
    base_url = config.base_url or DEFAULT_BASE_URLS.get(config.provider, "")
    common = {
        "base_url": base_url,
        "api_key": api_key,
        "model": config.model,
        "timeout_s": config.timeout_s,
        "max_output_tokens": config.max_output_tokens,
    }
    if config.provider == "openai":
        return OpenAIProvider(**common)
    if config.provider == "anthropic":
        return AnthropicProvider(**common)
    if config.provider == "gemini":
        return GeminiProvider(**common)
    if config.provider == "deepseek":
        return DeepSeekProvider(**common)
    raise ValueError(f"未知模型服务商：{config.provider}")


__all__ = [
    "ModelProvider",
    "ModelReply",
    "ProviderTest",
    "ToolCall",
    "ToolSpec",
    "SearchResult",
    "SearchService",
    "CrossrefRecord",
    "create_model_provider",
    "tavily_search",
    "brave_search",
    "deepseek_search",
    "crossref_lookup",
]
