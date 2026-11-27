"""Google Gemini API adapter."""

from __future__ import annotations

from typing import Any, Callable

import httpx

from ..domain.errors import ProviderError
from .base import HttpProvider, ModelReply, ProviderTest, ToolCall, ToolSpec, _status_error


class GeminiProvider(HttpProvider):
    provider_id = "gemini"

    def __init__(self, *, base_url: str = "https://generativelanguage.googleapis.com/v1beta", **kwargs):
        super().__init__(base_url=base_url, **kwargs)

    def _contents(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        contents: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "user":
                parts: list[dict[str, Any]] = [{"text": message.get("content", "")}]
                for image in message.get("images") or []:
                    parts.append(
                        {
                            "inlineData": {
                                "mimeType": image["mime"],
                                "data": image["data"],
                            }
                        }
                    )
                contents.append({"role": "user", "parts": parts})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                if message.get("content"):
                    parts.append({"text": message["content"]})
                for call in message.get("tool_calls", []) or []:
                    parts.append(
                        {"functionCall": {"name": call["name"], "args": call.get("arguments", {})}}
                    )
                contents.append({"role": "model", "parts": parts or [{"text": "…"}]})
            elif role == "tool":
                contents.append(
                    {
                        "role": "user",
                        "parts": [
                            {
                                "functionResponse": {
                                    "name": message.get("name", "tool"),
                                    "response": {"content": message.get("content", "")},
                                }
                            }
                        ],
                    }
                )
        return contents

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        *,
        system: str = "",
        on_text: Callable[[str], None] | None = None,
        thinking_effort: str = "",
    ) -> ModelReply:
        payload: dict[str, Any] = {
            "contents": self._contents(messages),
            "generationConfig": {"maxOutputTokens": self.max_output_tokens},
        }
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            payload["tools"] = [{"functionDeclarations": [tool.gemini() for tool in tools]}]
        url = f"{self.base_url}/models/{self.model}:generateContent?key={self.api_key}"
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s) as client:
                response = await client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise ProviderError(self.provider_id, "请求超时", str(exc), retryable=True) from exc
        except httpx.HTTPError as exc:
            raise ProviderError(self.provider_id, "网络错误", str(exc), retryable=True) from exc
        if response.status_code >= 400:
            raise _status_error(self.provider_id, response)
        data = response.json()
        reply = ModelReply(model=self.model, provider=self.provider_id, raw=data)
        for candidate in data.get("candidates", []) or []:
            for part in candidate.get("content", {}).get("parts", []) or []:
                if "text" in part:
                    reply.text += part["text"]
                if "functionCall" in part:
                    call = part["functionCall"]
                    reply.tool_calls.append(
                        ToolCall(
                            id=f"gemini-{len(reply.tool_calls) + 1}",
                            name=call.get("name", ""),
                            arguments=call.get("args", {}) or {},
                        )
                    )
        if on_text and reply.text:
            on_text(reply.text)
        return reply

    async def test(self, *, tool_test: bool = False) -> ProviderTest:
        tools = []
        messages = [{"role": "user", "content": "Reply with the single word OK."}]
        if tool_test:
            tools = [
                ToolSpec(
                    name="ping",
                    description="Return the provided text unchanged.",
                    parameters={
                        "type": "object",
                        "properties": {"text": {"type": "string"}},
                        "required": ["text"],
                    },
                )
            ]
            messages = [{"role": "user", "content": "Call ping with text='pong'."}]
        reply = await self.chat(messages, tools)
        message = "工具调用测试通过" if reply.tool_calls else "对话测试通过" if reply.text else "对话返回为空"
        return ProviderTest(
            ok=bool(reply.text or reply.tool_calls),
            message=message,
            supports_tools=bool(reply.tool_calls) if tool_test else None,
            detail=reply.text[:200],
        )
