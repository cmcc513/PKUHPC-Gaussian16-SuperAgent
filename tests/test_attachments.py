"""Chat attachments: ingest text/images/PDF, tools, and vision payloads."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from pkuhpc_g16.agent import attachments as attachments_module
from pkuhpc_g16.agent.context import build_context
from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import ChatAttachment, ModelConfig
from pkuhpc_g16.providers.base import ModelReply, ProviderTest
from pkuhpc_g16.providers.deepseek import DeepSeekProvider
from pkuhpc_g16.providers.gemini import GeminiProvider
from pkuhpc_g16.providers.openai_responses import OpenAIProvider

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _pdf_bytes() -> bytes:
    """A minimal single-page PDF with one text line (no external tooling needed)."""
    content = b"BT /F1 12 Tf 72 720 Td (Computational details: B3LYP/6-31G\\(d\\)) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def _conversation(hpc) -> str:
    return hpc.store.create_conversation("附件").id


def _text_file(tmp_path: Path, name: str = "notes.md", body: str = "") -> Path:
    path = tmp_path / name
    path.write_text(
        body
        or "# 计算说明\n\n"
        + "\n".join(f"第 {i} 行：B3LYP/6-31G(d)，SMD(THF)，charge=-1" for i in range(1, 40)),
        encoding="utf-8",
    )
    return path


def test_ingest_text_image_and_pdf(hpc, tmp_path):
    conversation_id = _conversation(hpc)

    text = attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    assert text.kind == "text"
    assert text.char_count > 0
    assert hpc.store.abspath(text.relpath).is_file()

    image_path = tmp_path / "spectrum.png"
    image_path.write_bytes(PNG_1PX)
    image = attachments_module.ingest(hpc.store, conversation_id, image_path)
    assert image.kind == "image"
    assert image.mime == "image/png"
    assert image.char_count == 0
    payload = attachments_module.image_payload(hpc.store, image)
    assert payload is not None and payload[0] == "image/png"
    assert base64.b64decode(payload[1]) == PNG_1PX

    pdf_path = tmp_path / "paper.pdf"
    pdf_path.write_bytes(_pdf_bytes())
    pdf = attachments_module.ingest(hpc.store, conversation_id, pdf_path)
    assert pdf.kind == "pdf"
    assert pdf.pages == 1
    body = attachments_module.text_body(hpc.store, pdf)
    assert "B3LYP/6-31G" in body
    assert "第 1 页" in body

    listed = hpc.store.list_attachments(conversation_id)
    assert {item.kind for item in listed} == {"text", "image", "pdf"}


def test_unsupported_and_oversized_files_are_rejected(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    binary = tmp_path / "archive.zip"
    binary.write_bytes(b"PK\x03\x04")
    with pytest.raises(attachments_module.AttachmentError):
        attachments_module.ingest(hpc.store, conversation_id, binary)

    with pytest.raises(attachments_module.AttachmentError):
        attachments_module.ingest(hpc.store, conversation_id, tmp_path / "missing.txt")


def test_attachment_tools_list_and_page(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation_id, "demo")
    )
    listed = registry.specs()
    assert {"list_attachments", "read_attachment"} <= {spec.name for spec in listed}

    import asyncio

    listing = asyncio.run(registry.execute("list_attachments", {}))
    assert listing.ok
    assert listing.data["attachments"][0]["name"] == "notes.md"

    page = asyncio.run(
        registry.execute("read_attachment", {"attachment_id": "notes", "max_lines": 10})
    )
    assert page.ok
    assert "第 1 行" in page.content
    assert page.data["end_line"] == 10
    assert page.data["total_lines"] > 10

    missing = asyncio.run(registry.execute("read_attachment", {"attachment_id": "nope"}))
    assert not missing.ok


def test_image_tool_explains_vision_support(hpc, tmp_path):
    conversation = hpc.store.create_conversation("看图")
    conversation.model_config_id = "model-deepseek"
    hpc.store.update_conversation(conversation)
    image_path = tmp_path / "ir.png"
    image_path.write_bytes(PNG_1PX)
    attachment = attachments_module.ingest(hpc.store, conversation.id, image_path)
    registry = ToolRegistry(
        AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    )

    import asyncio

    result = asyncio.run(registry.execute("read_attachment", {"attachment_id": attachment.id}))
    assert result.ok
    assert result.data["vision"] is False
    assert "不能直接看图" in result.content

    conversation.model_config_id = "model-openai"
    hpc.store.update_conversation(conversation)
    vision_result = asyncio.run(
        registry.execute("read_attachment", {"attachment_id": attachment.id})
    )
    assert vision_result.data["vision"] is True
    assert "图片内容已随对话提供" in vision_result.content


def test_history_contains_attachment_manifest_and_images(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    image_path = tmp_path / "uv.png"
    image_path.write_bytes(PNG_1PX)
    image = attachments_module.ingest(hpc.store, conversation_id, image_path)
    text = attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    message = hpc.store.append_message(conversation_id, "user", "按附件算一下")
    hpc.store.link_attachments(message.id, [image.id, text.id])

    messages = hpc.store.list_messages(conversation_id)
    assert len(messages[0].attachments) == 2

    pack = build_context(messages, context_window=32_000)
    user = next(entry for entry in pack.history if entry["role"] == "user")
    assert "[附件]" in user["content"]
    assert "uv.png" in user["content"] and "notes.md" in user["content"]
    assert user["image_attachments"][0]["id"] == image.id


def test_engine_inlines_images_only_for_vision_models(hpc, tmp_path, monkeypatch):
    conversation_id = _conversation(hpc)
    image_path = tmp_path / "nmr.png"
    image_path.write_bytes(PNG_1PX)
    image = attachments_module.ingest(hpc.store, conversation_id, image_path)
    message = hpc.store.append_message(conversation_id, "user", "这个谱图怎么积分的")
    hpc.store.link_attachments(message.id, [image.id])

    seen: list[list[dict]] = []

    class CaptureProvider:
        provider_id = "openai"

        async def chat(self, messages, tools, *, system="", on_text=None, thinking_effort=""):
            seen.append(list(messages))
            return ModelReply(text="看到了 1 个峰。", provider="openai", model="fake")

        async def test(self, *, tool_test: bool = False):
            return ProviderTest(ok=True, message="ok")

    monkeypatch.setattr(
        "pkuhpc_g16.agent.engine.create_model_provider", lambda cfg, key: CaptureProvider()
    )
    settings = hpc.settings
    vision = ModelConfig(id="v", name="V", provider="openai", model="gpt-4o")
    blind = ModelConfig(id="t", name="T", provider="deepseek", model="deepseek-chat")
    settings.model_configs = [vision, blind]
    credentials = MemoryCredentialStore()
    credentials.set_secret("api-key:v", "k")
    credentials.set_secret("api-key:t", "k")
    engine = AgentEngine(hpc.service, settings, credentials)

    import asyncio

    asyncio.run(engine.send(conversation_id, "这个谱图怎么积分的", model_config_id="v", persist_user=False))
    vision_entry = next(entry for entry in seen[-1] if entry.get("images"))
    assert vision_entry["images"][0]["mime"] == "image/png"

    seen.clear()
    asyncio.run(engine.send(conversation_id, "换个模型再看看", model_config_id="t", persist_user=False))
    blind_entry = next(entry for entry in seen[-1] if "uv" in entry.get("content", "") or "nmr" in entry.get("content", ""))
    assert "images" not in blind_entry
    assert "不能直接查看图片" in blind_entry["content"]


def test_providers_encode_images(tmp_path):
    image = {"mime": "image/png", "data": "QUJD"}
    messages = [{"role": "user", "content": "看图", "images": [image]}]

    openai_items = OpenAIProvider(api_key="k", model="m")._input(messages)
    assert openai_items[0]["content"][1]["type"] == "input_image"
    assert openai_items[0]["content"][1]["image_url"].startswith("data:image/png;base64,")

    gemini_parts = GeminiProvider(api_key="k", model="m")._contents(messages)[0]["parts"]
    assert gemini_parts[1]["inlineData"]["mimeType"] == "image/png"

    deepseek = DeepSeekProvider(api_key="k", model="m")._messages(messages, "")
    assert deepseek[-1]["content"][1]["type"] == "image_url"

    from pkuhpc_g16.providers.anthropic import AnthropicProvider

    blocks = AnthropicProvider(api_key="k", model="m")._messages(messages)[0]["content"]
    assert blocks[1]["type"] == "image"
    assert blocks[1]["source"]["media_type"] == "image/png"


def test_model_config_vision_defaults():
    assert ModelConfig(id="a", name="a", provider="openai", model="m").vision_enabled
    assert ModelConfig(id="b", name="b", provider="gemini", model="m").vision_enabled
    assert not ModelConfig(id="c", name="c", provider="deepseek", model="m").vision_enabled
    forced = ModelConfig(id="d", name="d", provider="deepseek", model="m", supports_vision=True)
    assert forced.vision_enabled


def test_local_assistant_says_it_cannot_read_attachments(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    hpc.settings.model_configs = []
    hpc.settings.default_model_config_id = ""
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())

    import asyncio

    reply = asyncio.run(engine.send(conversation_id, "看看附件"))
    assert "本地规则助手" in reply.content
    assert "无法阅读 1 个附件" in reply.content


def test_clearing_conversation_deletes_attachment_files(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    attachment = attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    path = hpc.store.abspath(attachment.relpath)
    hpc.store.clear_conversation(conversation_id)
    assert not path.exists()
    assert hpc.store.list_attachments(conversation_id) == []


def test_deleting_attachment_removes_file(hpc, tmp_path):
    conversation_id = _conversation(hpc)
    attachment = attachments_module.ingest(hpc.store, conversation_id, _text_file(tmp_path))
    path = hpc.store.abspath(attachment.relpath)
    assert path.is_file()
    assert hpc.store.delete_attachment(attachment.id)
    assert not path.exists()
    assert hpc.store.list_attachments(conversation_id) == []


def test_attachment_dataclass_defaults():
    attachment = ChatAttachment(
        id="att_x",
        conversation_id="conv",
        name="a.log",
        kind="text",
        mime="text/plain",
        size=10,
        relpath="attachments/a.log",
        char_count=5,
    )
    assert attachment.has_text
