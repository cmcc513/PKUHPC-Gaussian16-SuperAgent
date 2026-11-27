"""DeepSeek official API adapter (OpenAI-compatible chat completions)."""

from __future__ import annotations

from typing import Any, Callable

from .base import HttpProvider, ModelReply, ProviderTest, ToolCall, ToolSpec, parse_arguments


class DeepSeekProvider(HttpProvider):
    provider_id = "deepseek"

    def __init__(self, *, base_url: str = "https://api.deepseek.com", **kwargs):
        super().__init__(base_url=base_url, **kwargs)

    def _messages(self, messages: list[dict[str, Any]], system: str) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        if system:
            result.append({"role": "system", "content": system})
        for message in messages:
            role = message.get("role")
            payload: dict[str, Any] = {"role": role, "content": message.get("content", "")}
            images = message.get("images") or []
            if role == "user" and images:
                blocks: list[dict[str, Any]] = []
                if message.get("content"):
                    blocks.append({"type": "text", "text": message["content"]})
                for image in images:
                    blocks.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{image['mime']};base64,{image['data']}"},
                        }
                    )
                payload["content"] = blocks
            if role == "assistant" and message.get("tool_calls"):
                payload["tool_calls"] = [
                    {
                        "id": call["id"],
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": call.get("raw_arguments") or "{}",
                        },
                    }
                    for call in message["tool_calls"]
                ]
            if role == "assistant" and message.get("reasoning_content"):
                payload["reasoning_content"] = message["reasoning_content"]
            if role == "tool":
                payload["tool_call_id"] = message.get("tool_call_id", "")
            result.append(payload)
        return result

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
            "messages": self._messages(messages, system),
            "max_tokens": self.max_output_tokens,
        }
        effort = (thinking_effort or "auto").lower()
        if effort in {"off", "none", "disabled"}:
            payload["thinking"] = {"type": "disabled"}
        elif self.provider_id == "deepseek":
            payload["thinking"] = {"type": "enabled"}
            if effort in {"low", "high", "max"}:
                payload["reasoning_effort"] = effort
            elif effort == "medium":
                payload["reasoning_effort"] = "high"
        if tools:
            payload["tools"] = [tool.openai_chat() for tool in tools]
        data = await self._post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"},
            payload=payload,
        )
        reply = ModelReply(model=self.model, provider=self.provider_id, raw=data)
        choices = data.get("choices", [])
        if choices:
            message = choices[0].get("message", {})
            reply.text = message.get("content") or ""
            reply.reasoning_content = message.get("reasoning_content") or ""
            for call in message.get("tool_calls", []) or []:
                function = call.get("function", {})
                reply.tool_calls.append(
                    ToolCall(
                        id=call.get("id", ""),
                        name=function.get("name", ""),
                        arguments=parse_arguments(function.get("arguments")),
                        raw_arguments=function.get("arguments") or "",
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
