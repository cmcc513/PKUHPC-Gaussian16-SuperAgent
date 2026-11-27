"""Manual vs all-auto autonomy: submissions, waiting tool, prompts and compaction."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from pkuhpc_g16.agent import AgentEngine
from pkuhpc_g16.agent import tools as tools_module
from pkuhpc_g16.agent.prompts import prompt_for_user_text, system_prompt
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import (
    GaussianOptions,
    ModelConfig,
    ResourceRequest,
    TaskKind,
)
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.providers.base import ModelReply, ProviderTest, ToolCall
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab

from conftest import complete_run

ROOT = Path(__file__).resolve().parents[1]
MODEL_ID = "model-autonomy"


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


class RecallProvider:
    """Records every request and answers with one short sentence."""

    provider_id = "fake"

    def __init__(self) -> None:
        self.systems: list[str] = []

    async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
        self.systems.append(system)
        if on_text:
            on_text("好的。")
        return ModelReply(text="好的。", provider="fake", model="fake-model")

    async def test(self, *, tool_test: bool = False):
        return ProviderTest(ok=True, message="ok")


def _plan(hpc, name: str, *, options: GaussianOptions | None = None, resources=None):
    text = (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")
    parsed = parse_structure(text, "water")
    structure = hpc.service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        parsed.charge,
        parsed.multiplicity,
    )
    return hpc.service.create_plan(
        name=name,
        structure_id=structure.id,
        options=options or GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=resources
        or ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )


async def _submitted_run(hpc, name: str = "待等待"):
    plan = _plan(hpc, name)
    preview = hpc.service.preview(plan.id)
    hpc.service.approve(plan.id, preview.snapshot_hash)
    return await hpc.service.submit(plan.id, preview.snapshot_hash, approved_by="user")


def _registry(hpc, autonomy: str, actions: list | None = None) -> ToolRegistry:
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        "",
        "demo",
        autonomy=autonomy,
        ui_action=(lambda action, payload: actions.append((action, payload))) if actions is not None else None,
    )
    return ToolRegistry(context)


def _chat_tab(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    return app, bridge, ChatTab(bridge, hpc.settings, hpc.service, engine)


def test_conversation_autonomy_defaults_to_manual_and_copies(hpc):
    conversation = hpc.store.create_conversation("权限")
    assert conversation.autonomy == "manual"
    conversation.autonomy = "auto"
    hpc.store.update_conversation(conversation)
    assert hpc.store.get_conversation(conversation.id).autonomy == "auto"
    assert hpc.store.duplicate_conversation(conversation.id).autonomy == "auto"


def test_prompts_switch_submission_rules_and_waiting_tool():
    manual = system_prompt(autonomy="manual")
    auto = system_prompt(autonomy="auto")
    assert "当前运行权限：**手动**" in manual
    assert "由用户本人批准" in manual
    assert "不要调用 wait_for_runs" in manual
    assert "当前运行权限：**全自动**" in auto
    assert "会按预检结果直接批准并提交" in auto
    assert "必须调用 wait_for_runs" in auto
    assert "提交前预检必须通过" in auto
    assert "提交必须人工批准" in manual
    assert "{" not in manual and "{" not in auto.replace("{nprocshared", "")
    assert "全自动" in prompt_for_user_text("开始吧", autonomy="auto")
    assert "手动" in prompt_for_user_text("开始吧", autonomy="manual")


async def test_auto_mode_submits_a_plan_without_approval(hpc):
    plan = _plan(hpc, "自动提交")
    preview = hpc.service.preview(plan.id)
    assert preview.ok
    result = await _registry(hpc, "auto").execute(
        "submit_plan", {"plan_id": plan.id, "snapshot_hash": preview.snapshot_hash}
    )
    assert result.ok
    assert result.handoff is None
    runs = hpc.store.list_runs()
    assert len(runs) == 1 and runs[0].job_id
    assert "wait_for_runs" in result.content


async def test_manual_mode_still_requires_the_approval_card(hpc):
    plan = _plan(hpc, "手动提交")
    preview = hpc.service.preview(plan.id)
    result = await _registry(hpc, "manual").execute(
        "submit_plan", {"plan_id": plan.id, "snapshot_hash": preview.snapshot_hash}
    )
    assert not result.ok
    assert result.handoff["type"] == "approval"
    assert hpc.store.list_runs() == []


async def test_auto_mode_refuses_a_plan_that_fails_preflight(hpc):
    plan = _plan(
        hpc,
        "核数超预算",
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=16, mem="2GB"),
    )
    preview = hpc.service.preview(plan.id)
    assert not preview.ok
    result = await _registry(hpc, "auto").execute(
        "submit_plan", {"plan_id": plan.id, "snapshot_hash": preview.snapshot_hash}
    )
    assert not result.ok
    assert "预检未通过" in result.content
    assert hpc.store.list_runs() == []


async def test_auto_mode_submits_a_batch_without_approval(hpc):
    plan = _plan(hpc, "自动批次")
    hpc.service.add_to_batch(plan.id)
    result = await _registry(hpc, "auto").execute("submit_batch", {})
    assert result.ok
    assert result.handoff is None
    assert len(hpc.store.list_runs()) == 1


async def test_manual_mode_batch_returns_a_batch_handoff(hpc):
    plan = _plan(hpc, "手动批次")
    hpc.service.add_to_batch(plan.id)
    result = await _registry(hpc, "manual").execute("submit_batch", {})
    assert result.handoff["type"] == "batch_approval"
    assert hpc.store.list_runs() == []


def test_wait_for_runs_is_registered_for_the_model(hpc):
    specs = {spec.name: spec for spec in _registry(hpc, "auto").specs()}
    assert "wait_for_runs" in specs
    assert set(specs["wait_for_runs"].parameters["properties"]) == {
        "run_ids",
        "poll_seconds",
        "timeout_minutes",
    }


async def test_wait_for_runs_refuses_in_manual_mode(hpc):
    run = await _submitted_run(hpc, "手动不等待")
    result = await _registry(hpc, "manual").execute("wait_for_runs", {"run_ids": [run.id]})
    assert not result.ok
    assert "手动运行权限" in result.content
    assert hpc.store.get_run(run.id).state.active  # the tool never polled


async def test_wait_for_runs_returns_immediately_for_finished_jobs(hpc):
    run = await _submitted_run(hpc, "已完成")
    run = await complete_run(hpc.service, run)
    result = await _registry(hpc, "auto").execute("wait_for_runs", {"run_ids": [run.id]})
    assert result.ok
    assert result.data["checks"] == 0
    assert result.data["timed_out"] is False
    assert result.data["runs"][0]["terminal"] is True
    assert "sync_run" in result.content


async def test_wait_for_runs_polls_until_the_job_ends(hpc, monkeypatch):
    monkeypatch.setattr(tools_module, "WAIT_MIN_POLL_SECONDS", 0.01)
    run = await _submitted_run(hpc, "循环等待")
    actions: list[tuple[str, dict]] = []
    result = await _registry(hpc, "auto", actions).execute(
        "wait_for_runs", {"run_ids": [run.id], "poll_seconds": 1}
    )
    assert result.ok
    assert result.data["timed_out"] is False
    assert result.data["checks"] >= 1
    assert result.data["runs"][0]["terminal"] is True
    assert hpc.store.get_run(run.id).state.terminal
    progress = [payload for action, payload in actions if action == "wait_progress"]
    assert progress and progress[0]["states"]
    assert progress[-1]["checks"] == result.data["checks"]


async def test_wait_for_runs_waits_for_every_active_job_by_default(hpc, monkeypatch):
    monkeypatch.setattr(tools_module, "WAIT_MIN_POLL_SECONDS", 0.01)
    first = await _submitted_run(hpc, "第一个")
    second = await _submitted_run(hpc, "第二个")
    result = await _registry(hpc, "auto").execute("wait_for_runs", {"poll_seconds": 1})
    assert result.ok
    assert {item["run_id"] for item in result.data["runs"]} == {first.id, second.id}
    assert all(item["terminal"] for item in result.data["runs"])


async def test_wait_for_runs_reports_a_timeout_without_failing(hpc, monkeypatch):
    monkeypatch.setattr(tools_module, "WAIT_MIN_POLL_SECONDS", 0.01)
    hpc.cluster.pending_ticks = 500
    hpc.cluster.running_ticks = 500
    run = await _submitted_run(hpc, "还在跑")
    result = await _registry(hpc, "auto").execute(
        "wait_for_runs", {"run_ids": [run.id], "poll_seconds": 0.01, "timeout_minutes": 0.02}
    )
    assert result.ok
    assert result.data["timed_out"] is True
    assert "超时" in result.content
    assert "wait_for_runs" in result.content


async def test_wait_for_runs_needs_something_to_wait_for(hpc):
    result = await _registry(hpc, "auto").execute("wait_for_runs", {})
    assert not result.ok
    assert "没有需要等待的运行" in result.content


def test_chat_tab_autonomy_combo_is_persisted(hpc):
    app, bridge, tab = _chat_tab(hpc)
    try:
        conversation = hpc.store.create_conversation("权限下拉")
        tab.select_conversation(conversation.id)
        _flush(app)
        assert tab.autonomy_combo.currentData() == "manual"

        tab.autonomy_combo.setCurrentIndex(tab.autonomy_combo.findData("auto"))
        _flush(app)
        assert hpc.store.get_conversation(conversation.id).autonomy == "auto"
        assert "wait_for_runs" in tab.status.text()

        other = hpc.store.create_conversation("另一个会话")
        tab.select_conversation(other.id)
        _flush(app)
        assert tab.autonomy_combo.currentData() == "manual"

        tab.select_conversation(conversation.id)
        _flush(app)
        assert tab.autonomy_combo.currentData() == "auto"
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()


def test_chat_tab_shows_wait_progress_in_the_activity_line(hpc):
    app, bridge, tab = _chat_tab(hpc)
    try:
        conversation = hpc.store.create_conversation("等待进度")
        tab.select_conversation(conversation.id)
        _flush(app)
        tab._on_engine_event("tool_start", {"id": "c1", "name": "wait_for_runs", "arguments": {}})
        _flush(app)
        assert "循环等待计算" in tab.tool_activity.text()

        tab._on_engine_event(
            "ui_action",
            {
                "action": "wait_progress",
                "payload": {
                    "checks": 3,
                    "elapsed_minutes": 6.0,
                    "timeout_minutes": 120,
                    "states": "丁烷 运行中",
                },
            },
        )
        _flush(app)
        assert "丁烷 运行中" in tab.tool_activity.text()
        assert "第 3 次查询" in tab.tool_activity.text()
        assert "已等 6.0 分钟" in tab.tool_activity.text()
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()


class WaitThenReport:
    """Calls wait_for_runs first, then reports: proves the turn resumes after the wait."""

    provider_id = "fake"

    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.calls = 0
        self.saw_wait_result = False

    async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
        self.calls += 1
        if self.calls == 1:
            return ModelReply(
                text="提交完成，开始等待。",
                tool_calls=[
                    ToolCall(
                        id="wait_1",
                        name="wait_for_runs",
                        arguments={"run_ids": [self.run_id], "poll_seconds": 1},
                    )
                ],
                provider="fake",
                model="fake-model",
            )
        self.saw_wait_result = any(
            message.get("role") == "tool" and "已退出等待" in str(message.get("content", ""))
            for message in messages
        )
        return ModelReply(text="作业已结束，开始解析。", provider="fake", model="fake-model")

    async def test(self, *, tool_test: bool = False):
        return ProviderTest(ok=True, message="ok")


async def test_engine_resumes_after_wait_for_runs(hpc, monkeypatch):
    monkeypatch.setattr(tools_module, "WAIT_MIN_POLL_SECONDS", 0.01)
    run = await _submitted_run(hpc, "引擎等待")
    credentials = MemoryCredentialStore()
    config = ModelConfig(
        id=MODEL_ID,
        name="Fake",
        provider="deepseek",
        model="fake-model",
        context_window=128_000,
    )
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret(f"api-key:{MODEL_ID}", "secret-key")
    provider = WaitThenReport(run.id)
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: provider)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)

    conversation = hpc.store.create_conversation("自动等待")
    conversation.model_config_id = config.id
    conversation.autonomy = "auto"
    hpc.store.update_conversation(conversation)

    message = await engine.send(conversation.id, "提交并等它算完")
    assert provider.calls == 2
    assert provider.saw_wait_result
    assert message.content == "作业已结束，开始解析。"
    assert hpc.store.get_run(run.id).state.terminal
    end = hpc.store.list_messages(conversation.id)[-1]
    assert end.role == "assistant" and "开始解析" in end.content


async def test_engine_compacts_when_context_reaches_half_the_window(hpc, monkeypatch):
    credentials = MemoryCredentialStore()
    config = ModelConfig(
        id=MODEL_ID,
        name="Fake",
        provider="deepseek",
        model="fake-model",
        context_window=2_000,
    )
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret(f"api-key:{MODEL_ID}", "secret-key")
    provider = RecallProvider()
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: provider)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)

    conversation = hpc.store.create_conversation("长任务")
    conversation.model_config_id = config.id
    hpc.store.update_conversation(conversation)
    for index in range(10):
        hpc.store.append_message(conversation.id, "user", f"第 {index} 步：" + "数据" * 120)
        hpc.store.append_message(conversation.id, "assistant", "收到。" + "分析" * 120)

    compacted: list[tuple[str, int]] = []

    async def fake_compact(conversation_id, *, model_config_id="", keep_recent=8):
        compacted.append((conversation_id, keep_recent))
        return engine.context_pack(conversation_id)

    monkeypatch.setattr(engine, "compact_conversation", fake_compact)
    await engine.send(conversation.id, "继续")
    assert compacted == [(conversation.id, 8)]


async def test_engine_leaves_a_short_conversation_uncompacted(hpc, monkeypatch):
    credentials = MemoryCredentialStore()
    config = ModelConfig(
        id=MODEL_ID,
        name="Fake",
        provider="deepseek",
        model="fake-model",
        context_window=1_000_000,
    )
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret(f"api-key:{MODEL_ID}", "secret-key")
    monkeypatch.setattr(
        "pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: RecallProvider()
    )
    engine = AgentEngine(hpc.service, hpc.settings, credentials)
    conversation = hpc.store.create_conversation("短对话")
    conversation.model_config_id = config.id
    hpc.store.update_conversation(conversation)
    for index in range(4):
        hpc.store.append_message(conversation.id, "user", f"第 {index} 问")
        hpc.store.append_message(conversation.id, "assistant", "答")

    async def boom(*args, **kwargs):
        raise AssertionError("上下文远低于阈值时不应触发压缩")

    monkeypatch.setattr(engine, "compact_conversation", boom)
    await engine.send(conversation.id, "继续")


def test_auto_compact_ratio_is_configurable():
    settings = AppSettings()
    assert settings.auto_compact_ratio == pytest.approx(0.5)
    assert AppSettings.from_dict(settings.to_dict()).auto_compact_ratio == pytest.approx(0.5)
    assert AppSettings.from_dict({"auto_compact_ratio": 0.7}).auto_compact_ratio == pytest.approx(0.7)
    assert AppSettings.from_dict({"auto_compact_ratio": 5}).auto_compact_ratio == pytest.approx(0.95)
    assert AppSettings.from_dict({"auto_compact_ratio": 0}).auto_compact_ratio == pytest.approx(0.2)
    assert "auto_compact_ratio" in settings.to_dict()
