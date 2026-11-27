"""Provider abstractions shared by chat models and search APIs."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

import httpx

from ..domain.errors import ProviderError


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]

    def openai_chat(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def responses(self) -> dict[str, Any]:
        return {
            "type": "function",
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }

    def anthropic(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.parameters,
        }

    def gemini(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    raw_arguments: str = ""


@dataclass
class ModelReply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    provider: str = ""
    reasoning_content: str = ""


@dataclass
class ProviderTest:
    ok: bool
    message: str
    detail: str = ""
    supports_tools: bool | None = None


class ModelProvider(Protocol):
    provider_id: str

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        *,
        system: str = "",
        on_text: Callable[[str], None] | None = None,
        thinking_effort: str = "",
    ) -> ModelReply: ...

    async def test(self, *, tool_test: bool = False) -> ProviderTest: ...


def _status_error(provider: str, response: httpx.Response) -> ProviderError:
    detail = response.text[:500]
    if response.status_code == 401:
        return ProviderError(provider, "API 密钥无效或已过期", detail)
    if response.status_code == 403:
        return ProviderError(provider, "当前账号没有该模型的权限", detail)
    if response.status_code == 404:
        return ProviderError(provider, "模型 ID 或端点不存在", detail)
    if response.status_code == 429:
        retry = response.headers.get("retry-after", "")
        return ProviderError(
            provider,
            f"请求被限流{f'，建议 {retry} 秒后重试' if retry else ''}",
            detail,
            retryable=True,
        )
    return ProviderError(provider, f"请求失败（HTTP {response.status_code}）", detail)


class HttpProvider:
    provider_id = "http"

    def __init__(self, *, base_url: str, api_key: str, model: str, timeout_s: float = 90.0, max_output_tokens: int = 4096):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self.max_output_tokens = max_output_tokens

    def client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=self.timeout_s)

    async def _post(self, url: str, *, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self.client() as client:
                response = await client.post(url, headers=headers, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(self.provider_id, "请求超时", str(exc), retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(self.provider_id, "网络错误，无法连接服务", str(exc), retryable=True) from exc
        if response.status_code >= 400:
            raise _status_error(self.provider_id, response)
        return response.json()


def parse_arguments(raw: str | dict[str, Any] | None) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {"value": value}
    except ValueError:
        return {}
