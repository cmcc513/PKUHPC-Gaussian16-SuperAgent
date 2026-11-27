"""Conversation loop: model calls, tool execution and handoffs."""

from __future__ import annotations

import json
from typing import Any, Callable

from .. import billing
from ..credentials import CredentialStore, api_key_name
from ..domain.errors import ProviderError
from ..domain.models import ChatMessage
from ..providers import create_model_provider
from ..settings import AppSettings
from ..workflows.service import WorkflowService
from . import attachments as attachments_module
from .context import (
    ContextPack,
    build_context,
    deterministic_summary,
    estimate_tokens,
)
from .local import LocalAssistant
from .prompts import prompt_for_user_text, system_prompt
from .tools import AgentContext, ToolRegistry

EventCallback = Callable[[str, dict[str, Any]], None]
MAX_TOOL_ROUNDS = 12
HISTORY_LIMIT = 400


class AgentEngine:
    def __init__(
        self,
        service: WorkflowService,
        settings: AppSettings,
        credentials: CredentialStore,
        *,
        panel_snapshot: Callable[[], dict[str, Any]] | None = None,
    ):
        self.service = service
        self.settings = settings
        self.credentials = credentials
        self.panel_snapshot = panel_snapshot

    def context(
        self,
        conversation_id: str,
        username: str = "",
        *,
        autonomy: str = "manual",
        ui_action: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> AgentContext:
        return AgentContext(
            service=self.service,
            settings=self.settings,
            credentials=self.credentials,
            conversation_id=conversation_id,
            username=username or self.settings.remembered_username,
            autonomy=autonomy or "manual",
            panel_snapshot=self.panel_snapshot,
            ui_action=ui_action,
        )

    async def send(
        self,
        conversation_id: str,
        text: str,
        *,
        model_config_id: str = "",
        username: str = "",
        thinking_effort: str = "",
        on_event: EventCallback | None = None,
        persist_user: bool = True,
        attachment_ids: list[str] | None = None,
    ) -> ChatMessage:
        store = self.service.store
        conversation = store.get_conversation(conversation_id)
        if thinking_effort:
            conversation.thinking_effort = thinking_effort
            store.update_conversation(conversation)
        if persist_user:
            user_message = store.append_message(conversation_id, "user", text)
            if attachment_ids:
                store.link_attachments(user_message.id, list(attachment_ids))
        if conversation.title in ("新对话", "新会话", "", "对话") and len(store.list_messages(conversation_id)) <= 2:
            store.rename_conversation(conversation_id, text.strip().split("\n")[0][:40] or "新对话")
        context = self.context(
            conversation_id,
            username,
            autonomy=conversation.autonomy,
            ui_action=(
                (lambda action, payload: on_event("ui_action", {"action": action, "payload": payload}))
                if on_event
                else None
            ),
        )
        config = self.settings.model_config(model_config_id or conversation.model_config_id)
        api_key = self.credentials.get_secret(api_key_name(config.id)) if config else None
        if config is None or not api_key:
            reply = await LocalAssistant(context).respond(text)
            note = ""
            attached = self._conversation_attachment_count(conversation_id)
            if attached:
                note = (
                    f"（当前是本地规则助手，无法阅读 {attached} 个附件的内容；"
                    "请在“连接与设置 → 大模型 API”配置密钥后再让它分析附件。）\n\n"
                )
            handoff_calls = [{"type": "handoff", **reply.handoff}] if reply.handoff else []
            message = store.append_message(
                conversation_id,
                "assistant",
                note + reply.text,
                provider="local",
                model="本地规则助手",
                tool_calls=handoff_calls,
            )
            if on_event:
                on_event("assistant", {"message": message})
                if reply.handoff:
                    on_event("handoff", reply.handoff)
            return message

        provider = create_model_provider(config, api_key)
        registry = ToolRegistry(context)
        system, pack = self._context_for_conversation(
            conversation, config, user_text=text, autonomy=conversation.autonomy
        )
        if pack.ratio > self.settings.auto_compact_ratio and len(store.list_messages(conversation_id)) > 8:
            try:
                await self.compact_conversation(
                    conversation_id,
                    model_config_id=config.id,
                    keep_recent=8,
                )
                conversation = store.get_conversation(conversation_id)
                system, pack = self._context_for_conversation(
                    conversation, config, user_text=text, autonomy=conversation.autonomy
                )
            except Exception:  # noqa: BLE001 - trimming still protects the request
                pass
        history = pack.history
        self._attach_images(pack, config)
        if on_event:
            on_event("context", self._context_event(pack, config))
        last_message: ChatMessage | None = None
        max_rounds = max(1, int(getattr(self.settings, "agent_max_tool_rounds", MAX_TOOL_ROUNDS) or MAX_TOOL_ROUNDS))
        try:
            for _round in range(max_rounds):
                reply = await provider.chat(
                    history,
                    registry.specs(),
                    system=system,
                    on_text=(lambda chunk: on_event("assistant_delta", {"text": chunk})) if on_event else None,
                    thinking_effort=thinking_effort or conversation.thinking_effort,
                )
                call_dicts = [
                    {
                        "id": call.id,
                        "name": call.name,
                        "arguments": call.arguments,
                        "raw_arguments": call.raw_arguments,
                    }
                    for call in reply.tool_calls
                ]
                message = store.append_message(
                    conversation_id,
                    "assistant",
                    reply.text,
                    provider=config.provider,
                    model=config.model,
                    tool_calls=call_dicts,
                    reasoning_content=reply.reasoning_content,
                )
                last_message = message
                if on_event:
                    on_event("assistant", {"message": message})
                if not reply.tool_calls:
                    return message
                history.append(
                    {
                        "role": "assistant",
                        "content": reply.text,
                        "tool_calls": call_dicts,
                        "reasoning_content": reply.reasoning_content,
                    }
                )
                for position, call in enumerate(reply.tool_calls):
                    if on_event:
                        on_event("tool_start", {"id": call.id, "name": call.name, "arguments": call.arguments})
                    result = await registry.execute(call.name, call.arguments)
                    tool_content = self._tool_content_for_model(result)
                    tool_message = store.append_message(
                        conversation_id,
                        "tool",
                        tool_content,
                        tool_calls=[
                            {
                                "tool_call_id": call.id,
                                "name": call.name,
                                "arguments": call.arguments,
                                "ok": result.ok,
                                "handoff": result.handoff,
                                "data": result.data,
                            }
                        ],
                    )
                    history.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "name": call.name,
                            "content": tool_content,
                        }
                    )
                    if on_event:
                        on_event(
                            "tool_result",
                            {
                                "message": tool_message,
                                "ok": result.ok,
                                "name": call.name,
                                "handoff": result.handoff,
                                "data": result.data,
                            },
                        )
                    if result.handoff:
                        # The handoff pauses this turn, but the assistant message already
                        # declared every tool_call id. Answer the skipped ones explicitly,
                        # otherwise the next request is rejected with
                        # "insufficient tool messages following tool_calls message".
                        self._skip_pending_calls(
                            store, conversation_id, history, reply.tool_calls[position + 1 :]
                        )
                        if on_event:
                            on_event("handoff", result.handoff)
                        return last_message or tool_message
            note = store.append_message(
                conversation_id,
                "assistant",
                f"本轮工具调用次数已达到上限（{max_rounds} 次），请确认当前状态后再继续；"
                "可在“连接与设置 → Agent”里调高上限。",
                provider=config.provider,
                model=config.model,
                status="warning",
            )
            if on_event:
                on_event("assistant", {"message": note})
            return note
        except ProviderError as exc:
            message = store.append_message(
                conversation_id,
                "assistant",
                exc.user_text(),
                provider=config.provider,
                model=config.model,
                status="error",
            )
            if on_event:
                on_event("error", {"message": message, "error": exc.to_dict()})
            return message

    async def compact_conversation(
        self,
        conversation_id: str,
        *,
        model_config_id: str = "",
        keep_recent: int = 6,
    ) -> ContextPack:
        """Summarize older turns and keep only the newest complete turns in context."""
        store = self.service.store
        conversation = store.get_conversation(conversation_id)
        messages = store.list_messages(conversation_id)
        if len(messages) <= keep_recent:
            return self.context_pack(conversation_id, model_config_id=model_config_id)
        cutoff = messages[-keep_recent - 1].seq
        older = [m for m in messages if m.seq <= cutoff and m.seq > conversation.summary_upto_seq]
        if not older:
            return self.context_pack(conversation_id, model_config_id=model_config_id)
        config = self.settings.model_config(model_config_id or conversation.model_config_id)
        api_key = self.credentials.get_secret(api_key_name(config.id)) if config else None
        summary = deterministic_summary(older)
        if conversation.summary:
            summary = f"{conversation.summary}\n{summary}"
        if config is not None and api_key:
            transcript = "\n".join(
                f"{m.role}: {m.content}" for m in older if m.content.strip()
            )[-24000:]
            if conversation.summary:
                transcript = f"已有摘要：\n{conversation.summary}\n\n新增对话：\n{transcript}"[-24000:]
            try:
                provider = create_model_provider(config, api_key)
                reply = await provider.chat(
                    [
                        {
                            "role": "user",
                            "content": "请把下面的工作台对话压缩成可继续任务的摘要，保留用户目标、已创建对象的 ID、"
                            "Gaussian 参数、运行/作业号、未决问题和重要工具结果。只输出摘要：\n\n"
                            + transcript,
                        }
                    ],
                    [],
                    system="你是化学计算工作台的上下文压缩器。不要编造不存在的 ID、数值或状态。",
                    thinking_effort="off",
                )
                if reply.text.strip():
                    summary = reply.text.strip()
            except Exception:  # noqa: BLE001 - deterministic fallback is intentional
                pass
        store.set_conversation_summary(conversation_id, summary, cutoff)
        return self.context_pack(conversation_id, model_config_id=model_config_id)

    def context_pack(self, conversation_id: str, *, model_config_id: str = "") -> ContextPack:
        conversation = self.service.store.get_conversation(conversation_id)
        config = self.settings.model_config(model_config_id or conversation.model_config_id)
        _, pack = self._context_for_conversation(conversation, config)
        return pack

    def _context_for_conversation(
        self, conversation, config, *, user_text: str = "", autonomy: str = "manual"
    ) -> tuple[str, ContextPack]:
        store = self.service.store
        messages = store.list_messages(conversation.id)
        base = (
            prompt_for_user_text(user_text, autonomy=autonomy or "manual")
            if user_text
            else system_prompt(autonomy=autonomy or "manual")
        ) + "\n\n" + self._project_state_text()
        if getattr(conversation, "search_enabled", False):
            base += (
                "\n\n联网搜索已开启：涉及最新事实、文献或网页信息时，调用 search_literature，"
                "并在回答中给出可核验的来源链接；不要凭记忆编造引用。"
            )
        if self.panel_snapshot:
            try:
                snapshot = self.panel_snapshot()
                base += "\n\n当前界面状态（只读快照，可能刚变化）：\n" + json.dumps(
                    snapshot, ensure_ascii=False, default=str
                )[:12000]
            except Exception:  # noqa: BLE001 - UI snapshot is best effort
                pass
        summary = conversation.summary or ""
        system = base + (f"\n\n此前对话摘要（已从上下文省略）：\n{summary}" if summary else "")
        model_window = config.context_window if config and config.context_window else 32_000
        window = min(conversation.context_limit, model_window) if conversation.context_limit else model_window
        pack = build_context(
            messages,
            summary=summary,
            summary_upto_seq=conversation.summary_upto_seq,
            system_tokens=estimate_tokens(base),
            context_window=window,
            max_output_tokens=config.max_output_tokens if config else 4096,
        )
        return system, pack

    @staticmethod
    def _context_event(pack: ContextPack, config) -> dict[str, Any]:
        return {
            "used_tokens": pack.used_tokens,
            "window_tokens": pack.window_tokens,
            "budget_tokens": pack.budget_tokens,
            "ratio": round(pack.ratio, 4),
            "included_messages": pack.included_messages,
            "omitted_messages": pack.omitted_messages,
            "summarized_messages": pack.summarized_messages,
            "model": config.model if config else "local",
            "context_window": config.context_window if config else 32_000,
        }

    def _conversation_attachment_count(self, conversation_id: str) -> int:
        try:
            return len(self.service.store.list_attachments(conversation_id))
        except Exception:  # noqa: BLE001 - a missing table must not break the fallback reply
            return 0

    def _attach_images(self, pack: ContextPack, config) -> None:
        """Inline base64 images for vision models; explain the limit for text-only ones."""
        store = self.service.store
        vision = bool(config is not None and getattr(config, "vision_enabled", False))
        remaining = attachments_module.MAX_IMAGES_PER_MESSAGE
        for entry in reversed(pack.history):
            pending = entry.pop("image_attachments", None) or []
            if not pending:
                continue
            if not vision:
                entry["content"] = (
                    f"{entry.get('content', '')}\n（当前模型不能直接查看图片内容；"
                    "如需分析请让用户用文字补充关键数据，或先用 read_attachment 读取图片元信息。）"
                )
                continue
            images: list[dict[str, str]] = []
            for meta in pending:
                if remaining <= 0:
                    break
                try:
                    attachment = store.get_attachment(str(meta.get("id", "")))
                except KeyError:
                    continue
                payload = attachments_module.image_payload(store, attachment)
                if payload is None:
                    continue
                images.append({"mime": payload[0], "data": payload[1], "name": attachment.name})
                remaining -= 1
            if images:
                entry["images"] = images

    @staticmethod
    def _skip_pending_calls(store, conversation_id: str, history: list[dict[str, Any]], calls) -> None:
        """Record a placeholder tool reply for calls skipped by a handoff pause."""
        for call in calls:
            content = (
                f"未执行：同一轮里的 {call.name} 在等待用户确认上一步，本轮暂停。"
                "用户确认后可按需要重新调用。"
            )
            store.append_message(
                conversation_id,
                "tool",
                content,
                tool_calls=[
                    {
                        "tool_call_id": call.id,
                        "name": call.name,
                        "arguments": call.arguments,
                        "ok": False,
                        "skipped": True,
                        "data": {},
                    }
                ],
            )
            history.append(
                {
                    "role": "tool",
                    "tool_call_id": call.id,
                    "name": call.name,
                    "content": content,
                }
            )

    @staticmethod
    def _tool_content_for_model(result) -> str:
        if not result.data:
            return result.content
        data = result.data
        encoded = json.dumps(data, ensure_ascii=False, default=str)
        if len(encoded) > 20000:
            data = {"note": "结构化结果过大，已省略；请用项目状态或面板工具按需读取。", "keys": list(data)}
            encoded = json.dumps(data, ensure_ascii=False)
        return f"{result.content}\n\n[structured_result]\n{encoded}"

    # -- helpers ----------------------------------------------------------
    def _history_for_model(self, conversation_id: str) -> list[dict[str, Any]]:
        conversation = self.service.store.get_conversation(conversation_id)
        config = self.settings.model_config(conversation.model_config_id)
        _, pack = self._context_for_conversation(conversation, config)
        return pack.history

    def _project_state_text(self) -> str:
        store = self.service.store
        structures = store.list_structures()
        plans = store.list_plans()[:5]
        runs = store.list_runs()[:5]
        lines = ["项目现状（来自项目数据库，不要编造）："]
        lines.append(f"- 项目：{store.project.name}（{store.project.id}）")
        lines.append(
            "- 结构：" + ("；".join(f"{s.id}={s.name}({s.formula})" for s in structures) or "无")
        )
        lines.append(
            "- 最近方案："
            + (
                "；".join(
                    f"{p.id}={p.name} v{p.revision}({p.options.task_kind.value}, {p.options.method}/{p.options.basis})"
                    for p in plans
                )
                or "无"
            )
        )
        lines.append(
            "- 最近运行："
            + (
                "；".join(
                    f"{r.id}={r.display_name} job={r.job_id or '—'} {r.state.value}/{r.gaussian_stage.value}"
                    for r in runs
                )
                or "无"
            )
        )
        cluster_id = self.settings.last_cluster_id
        env = self.service.cached_environment(cluster_id, self.settings.remembered_username)
        cluster = self.settings.cluster(cluster_id)
        lines.append(
            f"- 集群：{cluster.name}（{cluster_id}）；Gaussian 环境："
            f"{env.source + ' ' + env.version if env else '未探测'}"
        )
        try:
            preference = self.settings.compute_preference
            summary = billing.preference_summary(self.settings)
            partition = (
                billing.partition_for(cluster_id, preference.node_type) if preference.node_type else ""
            )
            lines.append(
                f"- 计算偏好：{summary}"
                + (f"（对应分区 {partition}）" if partition else "")
                + "；新建方案默认按此执行，用户明确要求时才用 ignore_preference 超出。"
            )
            account = billing.get_account(cluster_id, self.settings.remembered_username)
            left = billing.remaining(account)
            if left is not None:
                lines.append(
                    f"- 机时费：限额 {account['limit']:.2f} 元，已用 {account['spent']:.2f} 元，余额 {left:.2f} 元"
                    + (f"（低于 {account['alert_below']:.2f} 元提醒）" if account["alert_below"] else "")
                )
            elif account["spent"]:
                lines.append(f"- 机时费：未设限额，已累计 {account['spent']:.2f} 元（按公开价目估算）")
        except Exception:  # noqa: BLE001 - the briefing is advisory only
            pass
        return "\n".join(lines)
