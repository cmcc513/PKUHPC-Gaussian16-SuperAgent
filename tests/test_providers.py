"""Optional RDKit structure generation and provider schemas."""

from __future__ import annotations


from pkuhpc_g16.gaussian import chem
from pkuhpc_g16.providers.base import ToolSpec
from pkuhpc_g16.providers import DEFAULT_BASE_URLS, create_model_provider
from pkuhpc_g16.providers.deepseek import DeepSeekProvider
from pkuhpc_g16.providers.search import deepseek_search
from pkuhpc_g16.domain.models import ModelConfig


def test_smiles_embedding_builds_hydrogens_and_spin():
    embedded = chem.embed_smiles("CCCC", "butane")
    assert len(embedded.atoms) == 14
    assert embedded.charge == 0
    assert embedded.multiplicity == 1
    assert embedded.xyz_text.startswith("14\n")
    assert "C" in {atom.symbol for atom in embedded.atoms}


def test_name_aliases():
    assert chem.resolve_name("水") == "O"
    assert chem.resolve_name("正丁烷") == "CCCC"
    assert chem.resolve_name("unobtainium") is None
    water = chem.structure_from_name("water")
    assert len(water.atoms) == 3


def test_provider_schemas_are_provider_specific():
    tool = ToolSpec(
        name="ping",
        description="ping",
        parameters={"type": "object", "properties": {}, "required": []},
    )
    assert tool.openai_chat()["function"]["name"] == "ping"
    assert tool.responses()["type"] == "function"
    assert tool.anthropic()["input_schema"]["type"] == "object"
    assert tool.gemini()["name"] == "ping"


def test_deepseek_defaults_to_one_million_context():
    config = ModelConfig(id="ds", name="DeepSeek", provider="deepseek", model="deepseek-flash")
    assert config.context_window == 1_000_000
    assert config.supports_thinking is True


def test_provider_factory_uses_default_endpoints():
    for provider, base in DEFAULT_BASE_URLS.items():
        config = ModelConfig(id=provider, name=provider, provider=provider, model="m")
        instance = create_model_provider(config, "key")
        assert instance.provider_id == provider
        assert instance.base_url == base.rstrip("/")


async def test_deepseek_thinking_payload_and_reasoning_content():
    provider = DeepSeekProvider(api_key="key", model="deepseek-flash", base_url="https://api.deepseek.com")
    payloads = []

    async def fake_post(url, *, headers, payload):
        payloads.append(payload)
        return {
            "choices": [
                {
                    "message": {
                        "content": "答案",
                        "reasoning_content": "先分析",
                        "tool_calls": [],
                    }
                }
            ]
        }

    provider._post = fake_post
    reply = await provider.chat(
        [
            {
                "role": "assistant",
                "content": "调用工具",
                "reasoning_content": "需要查状态",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "name": "project_state",
                        "arguments": {},
                        "raw_arguments": "{}",
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "name": "project_state", "content": "{}"},
        ],
        [],
        thinking_effort="max",
    )
    assert reply.reasoning_content == "先分析"
    assert payloads[0]["thinking"] == {"type": "enabled"}
    assert payloads[0]["reasoning_effort"] == "max"
    assert payloads[0]["messages"][0]["reasoning_content"] == "需要查状态"

    await provider.chat([{"role": "user", "content": "hi"}], [], thinking_effort="off")
    assert payloads[1]["thinking"] == {"type": "disabled"}


async def test_deepseek_tool_test_reports_tool_success():
    provider = DeepSeekProvider(api_key="key", model="deepseek-flash", base_url="https://api.deepseek.com")

    async def fake_post(url, *, headers, payload):
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "function": {"name": "ping", "arguments": '{"text":"pong"}'},
                            }
                        ],
                    }
                }
            ]
        }

    provider._post = fake_post
    result = await provider.test(tool_test=True)
    assert result.ok
    assert result.supports_tools is True
    assert result.message == "工具调用测试通过"


async def test_deepseek_official_search_parses_results():
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.deepseek.com/v1/tools/search"
        assert request.headers["Authorization"] == "Bearer key"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Gaussian 16",
                        "url": "https://gaussian.com/",
                        "snippet": "量子化学程序",
                        "summary": "更长的摘要",
                        "date": "2026-01-01T00:00:00+00:00",
                        "rerank_score": 2.4,
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        results = await deepseek_search("key", "Gaussian 16", 3, client=client)
    assert len(results) == 1
    assert results[0].source == "deepseek"
    assert results[0].url == "https://gaussian.com/"
    assert results[0].score == 2.4
