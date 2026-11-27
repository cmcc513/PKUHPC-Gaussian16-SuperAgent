"""Offline assistant and model tool loop."""

from __future__ import annotations

from pathlib import Path
from typing import Any


from pkuhpc_g16.agent import AgentEngine
from pkuhpc_g16.agent.local import LocalAssistant
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.clusters.slurm import SlurmAdapter, SubmissionUnverified
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import GaussianOptions, ModelConfig, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.providers.base import ModelReply, ProviderTest, ToolCall

from conftest import complete_run

ROOT = Path(__file__).resolve().parents[1]


async def test_local_assistant_plans_and_requires_approval(hpc):
    conversation = hpc.store.create_conversation("对话")
    context = AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    assistant = LocalAssistant(context)
    reply = await assistant.respond("比较正丁烷反式和邻位构象的自由能，用 B3LYP/6-31G(d)，4 核，8GB")
    assert reply.handoff is not None
    assert reply.handoff["type"] == "approval"
    plan = hpc.store.get_plan(reply.handoff["plan_id"])
    assert plan.options.method == "B3LYP"
    assert plan.options.basis == "6-31G(d)"
    assert plan.resources.nproc == 4
    assert plan.options.task_kind.value == "opt_freq"

    approved = await assistant.respond("批准并提交")
    assert "已提交" in approved.text
    run = hpc.store.list_runs()[0]
    assert run.job_id
    await complete_run(hpc.service, run)


async def test_local_assistant_full_conversation_reaches_delta_g(hpc):
    conversation = hpc.store.create_conversation("丁烷")
    context = AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    assistant = LocalAssistant(context)

    first = await assistant.respond("计算正丁烷反式构象的自由能，B3LYP/6-31G(d)，2 核 4GB")
    assert first.handoff
    await assistant.respond("批准并提交")
    run_a = hpc.store.list_runs()[0]
    await complete_run(hpc.service, run_a)

    second = await assistant.respond("再算邻位构象，同样的方法")
    assert second.handoff
    await assistant.respond("批准并提交")
    run_b = hpc.store.list_runs()[0]
    assert run_b.id != run_a.id
    await complete_run(hpc.service, run_b)

    sync_reply = await assistant.respond("同步结果")
    assert "G =" in sync_reply.text
    compare_reply = await assistant.respond("比较两个构象")
    assert "ΔG" in compare_reply.text
    assert "kcal/mol" in compare_reply.text


class FakeProvider:
    provider_id = "fake"

    def __init__(self):
        self.calls: list[Any] = []

    async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
        self.calls.append(
            {
                "messages": list(messages),
                "tools": [t.name for t in tools],
                "system": system,
                "thinking_effort": thinking_effort,
            }
        )
        if len(self.calls) == 1:
            return ModelReply(
                text="先查看项目状态。",
                tool_calls=[ToolCall(id="call_1", name="project_state", arguments={})],
                provider="fake",
                model="fake-model",
            )
        if on_text:
            on_text("完成。")
        return ModelReply(text="项目状态已确认。", provider="fake", model="fake-model")

    async def test(self, *, tool_test: bool = False):
        return ProviderTest(ok=True, message="ok")


class AlwaysToolProvider:
    """A provider that never stops calling tools, used to exercise the round cap."""

    provider_id = "fake"

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
        self.calls += 1
        return ModelReply(
            text="",
            tool_calls=[ToolCall(id=f"call_{self.calls}", name="project_state", arguments={})],
            provider="fake",
            model="fake-model",
        )

    async def test(self, *, tool_test: bool = False):
        return ProviderTest(ok=True, message="ok")


async def test_agent_max_tool_rounds_setting_limits_loop(hpc, monkeypatch):
    credentials = MemoryCredentialStore()
    config = ModelConfig(id="model-test", name="Fake", provider="deepseek", model="fake-model")
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    hpc.settings.agent_max_tool_rounds = 3
    credentials.set_secret("api-key:model-test", "secret-key")
    fake = AlwaysToolProvider()
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: fake)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)
    conversation = hpc.store.create_conversation("上限")
    message = await engine.send(conversation.id, "一直调用工具")
    assert fake.calls == 3
    assert "上限（3 次）" in message.content


async def test_agent_max_tool_rounds_defaults_to_100():
    from pkuhpc_g16.settings import AppSettings

    settings = AppSettings()
    assert settings.agent_max_tool_rounds == 100
    restored = AppSettings.from_dict(settings.to_dict())
    assert restored.agent_max_tool_rounds == 100
    restored = AppSettings.from_dict({**settings.to_dict(), "agent_max_tool_rounds": 250})
    assert restored.agent_max_tool_rounds == 250
    assert AppSettings.from_dict({"agent_max_tool_rounds": 0}).agent_max_tool_rounds == 1


async def test_context_limit_is_clamped_to_model_window(hpc):
    conversation = hpc.store.create_conversation("上下文上限")
    conversation.model_config_id = "model-deepseek"
    conversation.context_limit = 2_000_000
    hpc.store.update_conversation(conversation)
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    pack = engine.context_pack(conversation.id)
    assert pack.window_tokens == 1_000_000
    assert pack.budget_tokens < pack.window_tokens


async def test_prestored_user_message_is_not_duplicated(hpc):
    conversation = hpc.store.create_conversation("即时显示")
    hpc.store.append_message(conversation.id, "user", "你好")
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    await engine.send(conversation.id, "你好", persist_user=False, model_config_id="")
    users = [m for m in hpc.store.list_messages(conversation.id) if m.role == "user"]
    assert len(users) == 1


async def test_batch_tools_share_design_batch_state(hpc):
    text = (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")
    structure = parse_structure(text, "water")
    added = hpc.service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )
    plan = hpc.service.create_plan(
        name="agent batch",
        structure_id=added.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    actions: list[tuple[str, dict]] = []
    conversation = hpc.store.create_conversation("批次")
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        conversation.id,
        "demo",
        ui_action=lambda action, payload: actions.append((action, payload)),
    )
    registry = ToolRegistry(context)
    added_result = await registry.execute("add_to_batch", {"plan_id": plan.id})
    assert added_result.ok
    assert hpc.service.batch_plan_ids() == [plan.id]
    assert actions[-1][0] == "batch_changed"

    listed = await registry.execute("list_batch", {})
    assert listed.ok
    assert listed.data["plans"][0]["plan_id"] == plan.id

    handoff = await registry.execute("submit_batch", {})
    assert handoff.handoff["type"] == "batch_approval"
    assert handoff.handoff["plan_ids"] == [plan.id]

    removed = await registry.execute("remove_from_batch", {"plan_id": plan.id})
    assert removed.ok
    assert hpc.service.batch_plan_ids() == []


async def test_panel_tools_are_registered(hpc):
    conversation = hpc.store.create_conversation("工具")
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )
    names = {spec.name for spec in registry.specs()}
    assert {
        "add_structure",
        "structure_from_smiles",
        "create_plan",
        "update_plan",
        "preview_plan",
        "get_plan_input",
        "set_plan_input",
        "list_batch",
        "add_to_batch",
        "remove_from_batch",
        "clear_batch",
        "submit_batch",
    } <= names


async def test_update_plan_tool_edits_form_fields_and_keeps_batch(hpc, water_xyz):
    conversation = hpc.store.create_conversation("改方案")
    actions: list[tuple[str, dict]] = []
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        conversation.id,
        "demo",
        ui_action=lambda action, payload: actions.append((action, payload)),
    )
    registry = ToolRegistry(context)
    added = await registry.execute("add_structure", {"name": "water", "xyz_text": water_xyz})
    created = await registry.execute(
        "create_plan",
        {
            "name": "water sp",
            "structure_id": added.data["structure_id"],
            "task_kind": "single_point",
        },
    )
    plan_id = created.data["plan_id"]
    assert (await registry.execute("add_to_batch", {"plan_id": plan_id})).ok

    updated = await registry.execute(
        "update_plan",
        {"plan_id": plan_id, "method": "M06-2X", "basis": "def2TZVP", "nproc": 4, "mem": "8GB"},
    )
    assert updated.ok
    new_plan_id = updated.data["plan_id"]
    assert new_plan_id != plan_id
    plan = hpc.service.store.get_plan(new_plan_id)
    assert plan.options.method == "M06-2X"
    assert plan.options.basis == "def2TZVP"
    assert plan.options.nproc == 4 and plan.resources.nproc == 4
    assert plan.options.mem == "8GB" and plan.resources.mem == "8GB"
    assert hpc.service.batch_plan_ids() == [new_plan_id]
    assert actions[-1][0] == "batch_changed"

    cleared = await registry.execute("clear_batch", {})
    assert cleared.ok
    assert hpc.service.batch_plan_ids() == []
    assert hpc.service.store.get_plan(new_plan_id).name == "water sp"


async def test_panel_state_tool_and_focus_action(hpc):
    conversation = hpc.store.create_conversation("面板")
    actions: list[tuple[str, dict]] = []
    snapshot = {
        "active_tab": "设计计算",
        "selected": {"structure_id": "str_1", "plan_id": "plan_1"},
        "context": {"used_tokens": 100, "window_tokens": 1000000},
    }
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        conversation.id,
        "demo",
        panel_snapshot=lambda: snapshot,
        ui_action=lambda action, payload: actions.append((action, payload)),
    )
    registry = ToolRegistry(context)
    state = await registry.execute("get_panel_state", {})
    assert state.ok
    assert state.data["selected"]["plan_id"] == "plan_1"
    focused = await registry.execute(
        "focus_panel", {"tab": "design", "object_type": "plan", "object_id": "plan_1"}
    )
    assert focused.ok
    assert actions[0][0] == "focus_panel"
    assert actions[0][1]["object_id"] == "plan_1"


async def test_create_plan_tool_returns_id_and_snapshot(hpc, water_xyz):
    conversation = hpc.store.create_conversation("方案")
    context = AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    registry = ToolRegistry(context)
    added = await registry.execute(
        "add_structure", {"name": "water", "xyz_text": water_xyz, "charge": 0, "multiplicity": 1}
    )
    assert added.ok
    structure_id = added.data["structure_id"]
    created = await registry.execute(
        "create_plan",
        {"name": "water sp", "structure_id": structure_id, "task_kind": "single_point"},
    )
    assert created.ok
    assert "plan_id=" in created.content
    assert created.data["plan_id"] in created.content
    preview = await registry.execute("preview_plan", {"plan_id": created.data["plan_id"]})
    assert preview.ok
    assert "[structured_result]" not in preview.content  # engine adds this only for model history
    assert preview.data["snapshot_hash"]


async def test_handoff_pauses_turn_without_leaving_dangling_tool_calls(hpc, water_xyz, monkeypatch):
    """A handoff must answer every tool_call id it announced, or DeepSeek returns HTTP 400."""

    credentials = MemoryCredentialStore()
    config = ModelConfig(id="model-test", name="Fake", provider="deepseek", model="fake-model")
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret("api-key:model-test", "secret-key")
    conversation = hpc.store.create_conversation("交接")
    context = AgentContext(hpc.service, hpc.settings, credentials, conversation.id, "demo")
    registry = ToolRegistry(context)
    added = await registry.execute("add_structure", {"name": "water", "xyz_text": water_xyz})
    created = await registry.execute(
        "create_plan",
        {"name": "water sp", "structure_id": added.data["structure_id"], "task_kind": "single_point"},
    )
    plan_id = created.data["plan_id"]

    class HandoffProvider:
        provider_id = "fake"

        def __init__(self):
            self.calls = 0

        async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
            self.calls += 1
            if self.calls == 1:
                return ModelReply(
                    text="",
                    tool_calls=[
                        ToolCall(id="call_a", name="request_submission", arguments={"plan_id": plan_id}),
                        ToolCall(id="call_b", name="project_state", arguments={}),
                    ],
                    provider="fake",
                    model="fake-model",
                )
            return ModelReply(text="等你批准", provider="fake", model="fake-model")

        async def test(self, *, tool_test: bool = False):
            return ProviderTest(ok=True, message="ok")

    fake = HandoffProvider()
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: fake)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)
    await engine.send(conversation.id, "提交这个方案")

    messages = hpc.store.list_messages(conversation.id)
    roles = [message.role for message in messages]
    assert roles == ["user", "assistant", "tool", "tool"]
    assert fake.calls == 1  # paused for the user, no follow-up model call
    skipped = messages[-1]
    assert skipped.tool_calls[0]["name"] == "project_state"
    assert skipped.tool_calls[0]["skipped"] is True
    assert messages[2].tool_calls[0]["handoff"]["type"] == "approval"

    # The next request must be valid for strict providers: every call id answered.
    pack = engine.context_pack(conversation.id, model_config_id=config.id)
    for index, entry in enumerate(pack.history):
        if entry.get("role") != "assistant":
            continue
        ids = [call.get("id") for call in entry.get("tool_calls") or []]
        following = []
        cursor = index + 1
        while cursor < len(pack.history) and pack.history[cursor].get("role") == "tool":
            following.append(pack.history[cursor].get("tool_call_id"))
            cursor += 1
        assert ids == following, pack.history


async def test_history_repair_fills_missing_tool_replies(hpc):
    """Projects saved while the bug existed must still be usable."""
    conversation = hpc.store.create_conversation("旧数据")
    hpc.store.append_message(conversation.id, "user", "取消并重投")
    hpc.store.append_message(
        conversation.id,
        "assistant",
        "",
        tool_calls=[
            {"id": "call_x", "name": "cancel_run", "arguments": {}},
            {"id": "call_y", "name": "submit_plan", "arguments": {}},
        ],
    )
    hpc.store.append_message(
        conversation.id,
        "tool",
        "取消需要确认",
        tool_calls=[{"tool_call_id": "call_x", "name": "cancel_run", "ok": False, "data": {}}],
    )
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    pack = engine.context_pack(conversation.id)
    assistant = next(entry for entry in pack.history if entry.get("role") == "assistant")
    assert [call["id"] for call in assistant["tool_calls"]] == ["call_x", "call_y"]
    replies = [entry for entry in pack.history if entry.get("role") == "tool"]
    assert [reply["tool_call_id"] for reply in replies] == ["call_x", "call_y"]
    assert "未执行" in replies[1]["content"]


async def test_model_loop_executes_tool_and_persists_messages(hpc, monkeypatch):
    credentials = MemoryCredentialStore()
    config = ModelConfig(id="model-test", name="Fake", provider="deepseek", model="fake-model")
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret("api-key:model-test", "secret-key")
    fake = FakeProvider()
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: fake)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)
    conversation = hpc.store.create_conversation("模型")
    events: list[str] = []
    message = await engine.send(
        conversation.id,
        "看看项目",
        on_event=lambda event, payload: events.append(event),
    )
    assert message.content == "项目状态已确认。"
    assert "project_state" in fake.calls[0]["tools"]
    assert "结构" in fake.calls[0]["system"]
    roles = [m.role for m in hpc.store.list_messages(conversation.id)]
    assert roles == ["user", "assistant", "tool", "assistant"]
    tool_message = next(m for m in hpc.store.list_messages(conversation.id) if m.role == "tool")
    assert "[structured_result]" in tool_message.content
    assert "structures" in tool_message.content
    assert "tool_start" in events and "tool_result" in events


async def test_cluster_settings_tool_toggles_mem_directive(hpc):
    conversation = hpc.store.create_conversation("cluster")
    actions: list[tuple[str, dict]] = []
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        conversation.id,
        "demo",
        ui_action=lambda action, payload: actions.append((action, payload)),
    )
    registry = ToolRegistry(context)
    default = await registry.execute("cluster_settings", {"cluster_id": "pku-wmsk1"})
    assert default.ok and default.data["supports_mem"] is True

    turned_off = await registry.execute(
        "cluster_settings", {"cluster_id": "pku-wmsk1", "supports_mem": False}
    )
    assert turned_off.ok
    assert turned_off.data["supports_mem"] is False
    assert "不写 --mem" in turned_off.content
    assert hpc.settings.cluster("pku-wmsk1").supports_mem is False
    assert actions[-1][0] == "cluster_changed"


async def test_auto_batch_reports_entry_without_job_id_as_failure(hpc, water_xyz, monkeypatch):
    structure = parse_structure(water_xyz, "water")
    added = hpc.service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )
    plan = hpc.service.create_plan(
        name="batch fail",
        structure_id=added.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    hpc.service.add_to_batch(plan.id)

    async def never_submits(self, transport, remote_dir, script_name, job_name):
        raise SubmissionUnverified(job_name, "sbatch: error: invalid partition")

    monkeypatch.setattr(SlurmAdapter, "submit", never_submits)
    conversation = hpc.store.create_conversation("batch")
    context = AgentContext(
        hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo", autonomy="auto"
    )
    result = await ToolRegistry(context).execute("submit_batch", {})
    assert result.ok is False
    assert "0 个成功" in result.content
    assert "1 个未成功" in result.content
    assert "invalid partition" in result.content


async def test_list_partitions_tool_reads_sinfo(hpc):
    conversation = hpc.store.create_conversation("partitions")
    context = AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    registry = ToolRegistry(context)
    result = await registry.execute("list_partitions", {"cluster_id": "pku-wm1"})
    assert result.ok, result.content
    names = {row["partition"] for row in result.data["partitions"]}
    assert "cpu" in names
    assert not result.data["partitions"][0]["partition"].endswith("*")
