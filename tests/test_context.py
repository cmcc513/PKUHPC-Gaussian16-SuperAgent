"""Context-window packing and summary fallback."""

from __future__ import annotations

from pkuhpc_g16.agent.context import build_context, deterministic_summary, estimate_tokens
from pkuhpc_g16.domain.models import ChatMessage


def _message(seq: int, role: str, content: str, **kwargs) -> ChatMessage:
    return ChatMessage(
        id=f"m{seq}",
        conversation_id="c",
        seq=seq,
        role=role,
        content=content,
        **kwargs,
    )


def test_token_estimate_handles_cjk_and_ascii():
    assert estimate_tokens("hello world") >= 2
    assert estimate_tokens("高斯计算") == 4
    assert estimate_tokens("") == 0


def test_context_keeps_newest_complete_turn_and_reports_omission():
    messages = [
        _message(1, "user", "旧问题" * 200),
        _message(2, "assistant", "旧回答" * 200),
        _message(3, "user", "新问题"),
        _message(4, "assistant", "新回答"),
    ]
    pack = build_context(
        messages,
        context_window=1200,
        max_output_tokens=256,
        system_tokens=100,
    )
    assert pack.omitted_messages >= 1
    assert pack.history
    assert pack.history[0]["role"] == "user"
    assert any(item.get("content") == "新问题" for item in pack.history)


def test_tool_groups_are_kept_together():
    messages = [
        _message(1, "user", "查询"),
        _message(
            2,
            "assistant",
            "",
            tool_calls=[{"id": "call", "name": "project_state", "arguments": {}}],
        ),
        _message(3, "tool", '{"plans": []}', tool_calls=[{"tool_call_id": "call", "name": "project_state"}]),
        _message(4, "assistant", "完成"),
    ]
    pack = build_context(messages, context_window=8000, max_output_tokens=512)
    assert [item["role"] for item in pack.history][-3:] == ["assistant", "tool", "assistant"]


def test_deterministic_summary_mentions_tool_and_user():
    messages = [_message(1, "user", "做个水分子"), _message(2, "tool", "SCF done")]
    summary = deterministic_summary(messages)
    assert "用户" in summary
    assert "工具" in summary
