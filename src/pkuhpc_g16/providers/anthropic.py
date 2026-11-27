"""Anthropic Messages API adapter."""

from __future__ import annotations

from typing import Any, Callable

from .base import HttpProvider, ModelReply, ProviderTest, ToolCall, ToolSpec


class AnthropicProvider(HttpProvider):
    provider_id = "anthropic"

    def __init__(self, *, base_url: str = "https://api.anthropic.com/v1", **kwargs):
        super().__init__(base_url=base_url, **kwargs)

    def _messages(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            if role == "user":
                blocks: list[dict[str, Any]] = [
                    {"type": "text", "text": message.get("content", "")}
                ]
                for image in message.get("images") or []:
                    blocks.append(
                        {
                            "type": "image",
                            "source": {
                                "type": "base64",
                                "media_type": image["mime"],
                                "data": image["data"],
                            },
                        }
                    )
                result.append({"role": "user", "content": blocks})
            elif role == "assistant":
                blocks: list[dict[str, Any]] = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": message["content"]})
                for call in message.get("tool_calls", []) or []:
                    blocks.append(
                        {
                            "type": "tool_use",
                            "id": call["id"],
                            "name": call["name"],
                            "input": call.get("arguments", {}),
                        }
                    )
                result.append({"role": "assistant", "content": blocks or [{"type": "text", "text": "…"}]})
            elif role == "tool":
                result.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": message.get("tool_call_id", ""),
                                "content": message.get("content", ""),
                            }
                        ],
                    }
                )
        # Anthropic requires alternating roles; merge consecutive same-role turns.
        merged: list[dict[str, Any]] = []
        for message in result:
            if merged and merged[-1]["role"] == message["role"]:
                merged[-1]["content"].extend(message["content"])
            else:
                merged.append(message)
        return merged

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
            "model": self.model,
            "max_tokens": self.max_output_tokens,
            "messages": self._messages(messages),
        }
        if system:
            payload["system"] = system
        if tools:
            payload["tools"] = [tool.anthropic() for tool in tools]
        data = await self._post(
            f"{self.base_url}/messages",
            headers={
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            payload=payload,
        )
        reply = ModelReply(model=self.model, provider=self.provider_id, raw=data)
        for block in data.get("content", []) or []:
            if block.get("type") == "text":
                reply.text += block.get("text", "")
            elif block.get("type") == "tool_use":
                reply.tool_calls.append(
                    ToolCall(
                        id=block.get("id", ""),
                        name=block.get("name", ""),
                        arguments=block.get("input", {}) or {},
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
