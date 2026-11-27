"""Token estimates and context-window packing for the agent."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..domain.models import ChatMessage


def estimate_tokens(text: str) -> int:
    """Cheap, dependency-free estimate: ASCII ~4 chars/token, CJK ~1 char/token."""
    if not text:
        return 0
    ascii_chars = sum(1 for ch in text if ord(ch) < 128)
    other = len(text) - ascii_chars
    return max(1, ascii_chars // 4 + other)


def message_tokens(message: ChatMessage) -> int:
    payload = message.content or ""
    if message.reasoning_content:
        payload += "\n" + message.reasoning_content
    if message.tool_calls:
        payload += "\n" + json.dumps(message.tool_calls, ensure_ascii=False)
    extra = 0
    for attachment in message.attachments or []:
        payload += "\n" + str(attachment.get("name", ""))
        if attachment.get("kind") == "image":
            # A full-resolution image is billed like a few hundred to a thousand tokens.
            extra += 900
    return estimate_tokens(payload) + 8 + extra


@dataclass
class ContextPack:
    history: list[dict[str, Any]] = field(default_factory=list)
    used_tokens: int = 0
    window_tokens: int = 0
    budget_tokens: int = 0
    included_messages: int = 0
    summarized_messages: int = 0
    omitted_messages: int = 0
    summary: str = ""

    @property
    def ratio(self) -> float:
        return self.used_tokens / self.window_tokens if self.window_tokens else 0.0


def _group_messages(messages: list[ChatMessage]) -> list[list[ChatMessage]]:
    groups: list[list[ChatMessage]] = []
    index = 0
    while index < len(messages):
        message = messages[index]
        group = [message]
        if message.role == "assistant" and any(call.get("name") for call in message.tool_calls):
            index += 1
            while index < len(messages) and messages[index].role == "tool":
                group.append(messages[index])
                index += 1
            groups.append(group)
            continue
        if message.role == "tool":
            # Orphan tool output is not valid without its assistant call.
            index += 1
            continue
        groups.append(group)
        index += 1
    return groups


def _attachment_note(attachments: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """Build the text manifest for a message and the image list the engine may fill in."""
    lines = ["", "[附件]"]
    images: list[dict[str, Any]] = []
    for attachment in attachments:
        kind = attachment.get("kind", "")
        label = {"text": "文本", "image": "图片", "pdf": "PDF"}.get(kind, kind or "文件")
        details = [label]
        if attachment.get("pages"):
            details.append(f"{attachment['pages']} 页")
        size = int(attachment.get("size") or 0)
        if size:
            details.append(f"{size / 1024:.0f} KB")
        row = f"- {attachment.get('name', '')}（{'，'.join(details)}）· id={attachment.get('id', '')}"
        if kind == "image":
            images.append(
                {
                    "id": attachment.get("id", ""),
                    "name": attachment.get("name", ""),
                    "mime": attachment.get("mime", "image/png"),
                }
            )
        elif attachment.get("char_count"):
            row += f"；已提取 {int(attachment['char_count']):,} 字符，用 read_attachment 分页读取正文"
        else:
            row += "；未提取到正文" + (
                f"（{attachment.get('note')}）" if attachment.get("note") else ""
            )
        lines.append(row)
    return "\n".join(lines), images


def _history_message(message: ChatMessage) -> dict[str, Any]:
    if message.role == "user":
        content = message.content
        entry: dict[str, Any] = {"role": "user", "content": content}
        if message.attachments:
            note, images = _attachment_note(message.attachments)
            entry["content"] = f"{content}{note}"
            if images:
                entry["image_attachments"] = images
        return entry
    if message.role == "assistant":
        calls = [item for item in message.tool_calls if item.get("name")]
        payload: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
        if calls:
            payload["tool_calls"] = [
                {
                    "id": item.get("id", ""),
                    "name": item.get("name", ""),
                    "arguments": item.get("arguments", {}),
                    "raw_arguments": item.get("raw_arguments", ""),
                }
                for item in calls
            ]
        if message.reasoning_content:
            payload["reasoning_content"] = message.reasoning_content
        return payload
    meta = message.tool_calls[0] if message.tool_calls else {}
    return {
        "role": "tool",
        "tool_call_id": meta.get("tool_call_id", ""),
        "name": meta.get("name", ""),
        "content": message.content,
    }


def _repair_tool_pairs(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Guarantee every assistant ``tool_calls`` id is answered by a tool message.

    OpenAI-compatible APIs (DeepSeek included) reject a request when an assistant
    message declares two calls but only one tool reply follows — which is exactly
    what happens when a handoff pauses a multi-call round. Older projects saved by
    such rounds must keep working, so missing replies are filled in here.
    """
    repaired: list[dict[str, Any]] = []
    index = 0
    while index < len(history):
        message = history[index]
        repaired.append(message)
        index += 1
        calls = message.get("tool_calls") if message.get("role") == "assistant" else None
        if not calls:
            continue
        call_ids = [str(call.get("id", "")) for call in calls]
        answered: set[str] = set()
        while index < len(history) and history[index].get("role") == "tool":
            tool_message = history[index]
            index += 1
            tool_id = str(tool_message.get("tool_call_id", ""))
            if tool_id not in call_ids or tool_id in answered:
                continue
            repaired.append(tool_message)
            answered.add(tool_id)
        for call in calls:
            call_id = str(call.get("id", ""))
            if not call_id or call_id in answered:
                continue
            repaired.append(
                {
                    "role": "tool",
                    "tool_call_id": call_id,
                    "name": call.get("name", ""),
                    "content": "该工具调用未执行（本轮等待用户确认或被中断），没有输出。",
                }
            )
    return repaired


def build_context(
    messages: list[ChatMessage],
    *,
    summary: str = "",
    summary_upto_seq: int = 0,
    system_tokens: int = 0,
    context_window: int = 32_000,
    max_output_tokens: int = 4096,
) -> ContextPack:
    """Keep the newest complete user/assistant/tool groups inside the window."""
    window = max(2048, int(context_window or 32_000))
    reserve = min(max(1024, int(max_output_tokens or 4096)), max(1024, window // 2))
    budget = max(1024, window - reserve - system_tokens - 512)
    older = [m for m in messages if summary_upto_seq and m.seq <= summary_upto_seq]
    eligible = [m for m in messages if not summary_upto_seq or m.seq > summary_upto_seq]
    groups = _group_messages(eligible)

    selected: list[list[ChatMessage]] = []
    used = estimate_tokens(summary) if summary else 0
    for group in reversed(groups):
        cost = sum(message_tokens(message) for message in group)
        if selected and used + cost > budget:
            break
        if not selected and cost > budget and len(group) > 1:
            # Keep at least the user's newest message rather than dropping the turn.
            group = [group[0]]
            cost = message_tokens(group[0])
        selected.append(group)
        used += cost
    selected.reverse()

    # Never start a request with an assistant/tool continuation.
    while len(selected) > 1 and selected[0][0].role != "user":
        selected.pop(0)

    included = [
        message
        for group in selected
        for message in group
        if not (
            message.role == "assistant"
            and not (message.content or "").strip()
            and not message.tool_calls
            and not message.reasoning_content
        )
    ]
    omitted = len(eligible) - len(included)
    history = _repair_tool_pairs([_history_message(message) for message in included])
    return ContextPack(
        history=history,
        used_tokens=system_tokens + used,
        window_tokens=window,
        budget_tokens=budget,
        included_messages=len(included),
        summarized_messages=len(older),
        omitted_messages=max(0, omitted),
        summary=summary,
    )


def deterministic_summary(messages: list[ChatMessage], max_chars: int = 5000) -> str:
    """Fallback summary used when no model is configured."""
    lines: list[str] = []
    for message in messages:
        text = (message.content or "").strip().replace("\n", " ")
        if not text:
            continue
        if message.role == "user":
            lines.append(f"用户：{text[:500]}")
        elif message.role == "assistant":
            lines.append(f"助手：{text[:500]}")
        elif message.role == "tool":
            meta = message.tool_calls[0] if message.tool_calls else {}
            name = meta.get("name", "工具")
            lines.append(f"工具 {name}：{text[:300]}")
    result = "\n".join(lines)
    return result[-max_chars:]
