"""Plotting tools: declarative charts, script runner and the figure cards in chat."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from pkuhpc_g16.agent import plotting
from pkuhpc_g16.agent import tools as tools_module
from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.agent.prompts import system_prompt
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.domain.models import ModelConfig
from pkuhpc_g16.providers.base import ModelReply, ProviderTest, ToolCall
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab
from pkuhpc_g16.ui.widgets import ImageCard

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _registry(hpc, actions: list | None = None) -> ToolRegistry:
    context = AgentContext(
        hpc.service,
        hpc.settings,
        MemoryCredentialStore(),
        "",
        "demo",
        ui_action=(lambda action, payload: actions.append((action, payload))) if actions is not None else None,
    )
    return ToolRegistry(context)


async def test_plot_chart_draws_a_line_figure_into_the_project(hpc):
    result = await _registry(hpc).execute(
        "plot_chart",
        {
            "kind": "line",
            "title": "模拟 UV-vis",
            "xlabel": "wavelength / nm",
            "ylabel": "normalised intensity",
            "series": [
                {"label": "A", "x": [200, 250, 300], "y": [0.1, 0.5, 0.2]},
                {"label": "B", "x": [200, 250, 300], "y": [0.05, 0.35, 0.15]},
            ],
            "annotations": [{"x": 250, "y": 0.5, "text": "λmax"}],
            "file_name": "uv-vis",
        },
    )
    assert result.ok, result.content
    relative = result.data["relative_images"][0]
    assert relative == "plots/uv-vis.png"
    path = hpc.store.abspath(relative)
    assert path.exists() and path.read_bytes().startswith(PNG_MAGIC)
    assert result.data["points"] == 6


async def test_plot_chart_bar_accepts_categories_and_values(hpc):
    result = await _registry(hpc).execute(
        "plot_chart",
        {
            "kind": "bar",
            "categories": ["anti", "gauche"],
            "values": [0.0, 0.62],
            "ylabel": "ΔG / kcal mol⁻¹",
            "file_name": "relative-g",
        },
    )
    assert result.ok, result.content
    assert result.data["relative_images"] == ["plots/relative-g.png"]
    assert result.data["kind"] == "bar"


async def test_plot_chart_rejects_bad_input_without_writing_files(hpc):
    registry = _registry(hpc)
    bad_kind = await registry.execute("plot_chart", {"kind": "pie"})
    assert not bad_kind.ok and "不支持的图表类型" in bad_kind.content

    mismatched = await registry.execute(
        "plot_chart", {"kind": "line", "series": [{"x": [1, 2], "y": [1]}]}
    )
    assert not mismatched.ok and "长度不一致" in mismatched.content

    empty = await registry.execute("plot_chart", {"kind": "bar", "categories": [], "values": []})
    assert not empty.ok and "categories" in empty.content

    assert list((hpc.store.root / "plots").glob("*.png")) == []


async def test_plot_chart_keeps_file_names_inside_the_plots_folder(hpc):
    result = await _registry(hpc).execute(
        "plot_chart",
        {"kind": "bar", "categories": ["a"], "values": [1], "file_name": "../../escape"},
    )
    assert result.ok, result.content
    relative = result.data["relative_images"][0]
    assert relative.startswith("plots/") and ".." not in relative


async def test_run_python_collects_figures_it_creates(hpc):
    code = (
        "import matplotlib\n"
        "matplotlib.use('Agg')\n"
        "import matplotlib.pyplot as plt\n"
        "fig, axes = plt.subplots(1, 2, figsize=(8, 3))\n"
        "axes[0].plot([1, 2, 3], [1, 4, 9])\n"
        "axes[1].bar(['a', 'b'], [3, 5])\n"
        "fig.tight_layout()\n"
        "fig.savefig('plots/panels.png', dpi=120)\n"
        "print('done')\n"
    )
    result = await _registry(hpc).execute("run_python", {"code": code, "file_name": "panels"})
    assert result.ok, result.content
    assert "done" in result.content
    images = result.data["relative_images"]
    assert images == ["plots/panels.png"]
    assert hpc.store.abspath(images[0]).read_bytes().startswith(PNG_MAGIC)


async def test_run_python_is_blocked_when_switched_off(hpc):
    hpc.settings.allow_agent_python = False
    result = await _registry(hpc).execute("run_python", {"code": "print(1)"})
    assert not result.ok
    assert "关闭了" in result.content and result.data.get("disabled") is True


async def test_run_python_refuses_network_and_destructive_code(hpc):
    registry = _registry(hpc)
    network = await registry.execute("run_python", {"code": "import socket\nprint(1)"})
    assert not network.ok and "不能导入 socket" in network.content

    shell = await registry.execute("run_python", {"code": "import os\nos.system('dir')"})
    assert not shell.ok and "不能调用 os.system" in shell.content

    syntax = await registry.execute("run_python", {"code": "def broken(:\n    pass"})
    assert not syntax.ok and "语法错误" in syntax.content


async def test_run_python_reports_timeouts(hpc):
    result = await _registry(hpc).execute(
        "run_python", {"code": "import time\ntime.sleep(5)", "timeout_seconds": 1}
    )
    assert not result.ok
    assert result.data["timed_out"] is True
    assert "超过 1 秒" in result.content


async def test_run_python_reports_a_failing_script(hpc):
    result = await _registry(hpc).execute("run_python", {"code": "raise ValueError('boom')"})
    assert not result.ok
    assert "boom" in result.content
    assert result.data["returncode"] not in (0, None)


def test_chart_kind_validation_helpers():
    assert plotting.safe_name("a/b:c") == "a_b_c.png"
    assert plotting.safe_name("图 1", suffix=".png") == "图 1.png"
    settings = AppSettings()
    assert settings.allow_agent_python is True
    assert AppSettings.from_dict(settings.to_dict()).allow_agent_python is True
    assert AppSettings.from_dict({"allow_agent_python": False}).allow_agent_python is False


def test_prompt_tells_the_agent_how_to_plot():
    text = system_prompt(autonomy="manual")
    assert "plot_chart" in text
    assert "run_python" in text
    assert "图片自动显示在对话里" in text


def test_plot_tools_are_registered(hpc):
    specs = {spec.name: spec for spec in _registry(hpc).specs()}
    assert {"plot_chart", "run_python"} <= set(specs)
    assert specs["run_python"].parameters["required"] == ["code"]
    assert specs["plot_chart"].parameters["properties"]["kind"]["enum"] == [
        "line",
        "scatter",
        "bar",
        "hbar",
    ]


class PlotThenExplain:
    """Asks for a chart, then explains it: proves the engine persists the image."""

    provider_id = "fake"

    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
        self.calls += 1
        if self.calls == 1:
            return ModelReply(
                text="画个柱状图。",
                tool_calls=[
                    ToolCall(
                        id="plot_1",
                        name="plot_chart",
                        arguments={
                            "kind": "bar",
                            "categories": ["anti", "gauche"],
                            "values": [0.0, 0.62],
                            "ylabel": "ΔG / kcal mol-1",
                            "file_name": "engine-bar",
                        },
                    )
                ],
                provider="fake",
                model="fake-model",
            )
        return ModelReply(text="gauche 比 anti 高 0.62 kcal/mol。", provider="fake", model="fake-model")

    async def test(self, *, tool_test: bool = False):
        return ProviderTest(ok=True, message="ok")


async def test_engine_keeps_the_figure_in_the_tool_message(hpc, monkeypatch):
    credentials = MemoryCredentialStore()
    config = ModelConfig(
        id="model-plots", name="Fake", provider="deepseek", model="fake-model", context_window=128_000
    )
    hpc.settings.model_configs = [config]
    hpc.settings.default_model_config_id = config.id
    credentials.set_secret("api-key:model-plots", "secret-key")
    provider = PlotThenExplain()
    monkeypatch.setattr("pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: provider)
    engine = AgentEngine(hpc.service, hpc.settings, credentials)

    conversation = hpc.store.create_conversation("出图")
    conversation.model_config_id = config.id
    hpc.store.update_conversation(conversation)
    message = await engine.send(conversation.id, "画个构象自由能对比图")
    assert message.content.startswith("gauche")

    tools = [m for m in hpc.store.list_messages(conversation.id) if m.role == "tool"]
    assert len(tools) == 1
    data = tools[0].tool_calls[0]["data"]
    assert data["relative_images"] == ["plots/engine-bar.png"]
    assert hpc.store.abspath(data["relative_images"][0]).exists()


def test_chat_tab_renders_a_figure_from_the_tool_result(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    tab = ChatTab(bridge, hpc.settings, hpc.service, engine)
    try:
        figure = plotting.render_chart(
            {"kind": "bar", "categories": ["anti", "gauche"], "values": [0, 0.62]},
            plotting.plots_dir(hpc.store.root),
            file_name="chat-bar",
        )
        data = {"images": [figure["path"]], "relative_images": [figure["relative"]]}
        conversation = hpc.store.create_conversation("绘图")
        hpc.store.append_message(conversation.id, "user", "帮我画自由能对比图")
        hpc.store.append_message(
            conversation.id,
            "assistant",
            "",
            tool_calls=[{"id": "c1", "name": "plot_chart", "arguments": {}, "ok": True, "data": data}],
        )
        hpc.store.append_message(
            conversation.id,
            "tool",
            "已生成图片 plots/chat-bar.png。",
            tool_calls=[
                {
                    "tool_call_id": "c1",
                    "name": "plot_chart",
                    "arguments": {},
                    "ok": True,
                    "data": data,
                }
            ],
        )
        hpc.store.append_message(conversation.id, "assistant", "gauche 比 anti 高 0.62 kcal/mol。")
        tab.select_conversation(conversation.id)
        _flush(app)

        cards = tab.message_host.findChildren(ImageCard)
        assert len(cards) == 1
        assert cards[0].path.endswith("chat-bar.png")
        assert cards[0].preview.pixmap() is not None
        assert cards[0].preview.pixmap().width() > 0

        # Relative paths (stored in the database) survive a reload and still render.
        conversation = hpc.store.get_conversation(conversation.id)
        tab.select_conversation(conversation.id)
        _flush(app)
        assert len(tab.message_host.findChildren(ImageCard)) == 1
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()


def test_chat_tab_skips_missing_images(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    tab = ChatTab(bridge, hpc.settings, hpc.service, engine)
    try:
        conversation = hpc.store.create_conversation("缺图")
        hpc.store.append_message(conversation.id, "user", "图呢")
        hpc.store.append_message(
            conversation.id,
            "tool",
            "已生成图片",
            tool_calls=[
                {
                    "tool_call_id": "c1",
                    "name": "plot_chart",
                    "arguments": {},
                    "ok": True,
                    "data": {"images": [str(hpc.store.root / "plots" / "deleted.png")]},
                }
            ],
        )
        tab.select_conversation(conversation.id)
        _flush(app)
        assert tab.message_host.findChildren(ImageCard) == []
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()


def test_interpreter_is_the_running_python_when_not_frozen():
    import sys

    assert plotting._python_executable() == sys.executable


def test_script_guard_allows_plotting_imports():
    plotting.check_script("import matplotlib.pyplot as plt\nimport numpy as np\nplt.plot([1], [1])")
    plotting.check_script("from pathlib import Path\nPath('a.png')")
    assert tools_module is not None  # keep the module import meaningful for the guard tests
