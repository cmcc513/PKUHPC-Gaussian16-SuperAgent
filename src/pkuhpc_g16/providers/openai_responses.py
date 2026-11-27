"""OpenAI Responses API adapter."""

from __future__ import annotations

from typing import Any, Callable

from ..providers.base import HttpProvider, ModelReply, ProviderTest, ToolCall, ToolSpec, parse_arguments


class OpenAIProvider(HttpProvider):
    provider_id = "openai"

    def __init__(self, *, base_url: str = "https://api.openai.com/v1", **kwargs):
        super().__init__(base_url=base_url, **kwargs)

    def _input(self, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for message in messages:
            role = message.get("role")
            images = message.get("images") or []
            if role in ("user", "assistant") and (message.get("content") or images):
                content: list[dict[str, Any]] = []
                if message.get("content"):
                    content.append({"type": "input_text", "text": message["content"]})
                for image in images:
                    content.append(
                        {
                            "type": "input_image",
                            "image_url": f"data:{image['mime']};base64,{image['data']}",
                        }
                    )
                items.append({"role": role, "content": content})
            for call in message.get("tool_calls", []) or []:
                items.append(
                    {
                        "type": "function_call",
                        "call_id": call["id"],
                        "name": call["name"],
                        "arguments": call.get("raw_arguments") or "{}",
                    }
                )
            if role == "tool":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": message.get("tool_call_id", ""),
                        "output": message.get("content", ""),
                    }
                )
        return items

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
            "input": self._input(messages),
            "max_output_tokens": self.max_output_tokens,
        }
        if system:
            payload["instructions"] = system
        if tools:
            payload["tools"] = [tool.responses() for tool in tools]
        data = await self._post(
            f"{self.base_url}/responses",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            payload=payload,
        )
        reply = ModelReply(model=self.model, provider=self.provider_id, raw=data)
        for item in data.get("output", []) or []:
            item_type = item.get("type")
            if item_type == "function_call":
                reply.tool_calls.append(
                    ToolCall(
                        id=item.get("call_id") or item.get("id") or "",
                        name=item.get("name", ""),
                        arguments=parse_arguments(item.get("arguments")),
                        raw_arguments=item.get("arguments") or "",
                    )
                )
            elif item_type == "message":
                for content in item.get("content", []) or []:
                    if content.get("type") in ("output_text", "text"):
                        reply.text += content.get("text", "")
        if not reply.text:
            reply.text = data.get("output_text", "") or ""
        if on_text and reply.text:
            on_text(reply.text)
        return reply

    async def test(self, *, tool_test: bool = False) -> ProviderTest:
        messages = [{"role": "user", "content": "Reply with the single word OK."}]
        tools = []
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
