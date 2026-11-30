"""The bundled Gaussian skill library loads, matches and is reachable by tools."""

from __future__ import annotations

import re
from pathlib import Path

from pkuhpc_g16.agent import skills as skills_module
from pkuhpc_g16.agent.prompts import system_prompt
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore

ROOT = Path(__file__).resolve().parents[1]
REGISTERED_RE = re.compile(r'self\._add\(\s*\n\s*"([a-z_]+)"')


def test_library_is_complete_and_well_formed():
    library = skills_module.library_skills()
    assert len(library) == 21
    ids = {item.id for item in library}
    assert "gaussian-scan" in ids and "gaussian-basis-ecp" in ids
    assert "gaussian-attachments" in ids
    assert "multiwfn-analysis" in ids and "multiwfn-fchk" in ids
    expected_sections = [
        "什么时候用",
        "不适用与转交",
        "前置信息",
        "标准流程",
        "输入与关键词模板",
        "验收清单",
        "常见失败与诊断",
        "向用户报告的口径",
        "来源与延伸阅读",
    ]
    for item in library:
        assert item.description, item.id
        assert item.triggers, item.id
        assert item.acceptance, item.id
        assert item.steps, item.id
        assert skills_module.skill_document(item.id) is not None, item.id
        sections = skills_module.skill_sections(item.id)
        assert sections[:9] == expected_sections, (item.id, sections)


def test_skill_tool_names_are_registered():
    source = (ROOT / "src" / "pkuhpc_g16" / "agent" / "tools.py").read_text(encoding="utf-8")
    registered = set(REGISTERED_RE.findall(source))
    referenced = {tool for item in skills_module.library_skills() for tool in item.tools}
    assert referenced <= registered, sorted(referenced - registered)


def test_catalog_and_matching():
    catalog = skills_module.skills_prompt()
    assert "gaussian-scan" in catalog
    assert len(catalog.splitlines()) == len(skills_module.SKILLS)

    assert skills_module.match_skills("扫描二面角，做势能面扫描") == ["gaussian-scan"]
    assert skills_module.match_skills("几何优化不收敛，NStep exceeded") == ["gaussian-opt-convergence"]
    assert skills_module.match_skills("帮我算一下NMR化学位移") == ["gaussian-nmr"]
    assert skills_module.match_skills("genecp 混合基组怎么写") == ["gaussian-basis-ecp"]
    assert skills_module.match_skills("做一个水分子单点能") == []


def test_read_skill_text_sections_and_truncation():
    body, remaining = skills_module.read_skill_text("gaussian-scan")
    assert body.startswith("# 势能面扫描与限制性优化")
    assert "---" not in body[:10]
    assert remaining == []

    section, rest = skills_module.read_skill_text("gaussian-scan", section="验收清单")
    assert section.startswith("## 验收清单")
    assert "## 常见失败与诊断" not in section
    assert rest == []

    cut, leftover = skills_module.read_skill_text("gaussian-scan", max_chars=800)
    assert len(cut) <= 1200
    assert leftover
    try:
        skills_module.read_skill_text("gaussian-scan", section="不存在的章节")
    except KeyError:
        pass
    else:  # pragma: no cover - the API must reject unknown sections
        raise AssertionError("unknown section should raise KeyError")


def test_system_prompt_lists_skills_and_hints():
    prompt = system_prompt(["gaussian-scan"])
    assert "可用技能" in prompt
    assert "read_skill" in prompt
    assert "gaussian-scan" in prompt
    assert "本轮用户输入可能命中的技能" in prompt


async def test_skill_tools_expose_catalog_and_body(hpc):
    conversation = hpc.store.create_conversation("技能")
    context = AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    registry = ToolRegistry(context)

    listed = await registry.execute("list_skills", {})
    assert listed.ok
    assert len(listed.data["skills"]) == len(skills_module.SKILLS)
    assert any(row["id"] == "gaussian-freq-thermo" for row in listed.data["skills"])

    read = await registry.execute("read_skill", {"skill_id": "gaussian-freq-thermo"})
    assert read.ok, read.content
    assert "3N−6" in read.content or "3N" in read.content
    assert read.data["sections"]

    missing = await registry.execute("read_skill", {"skill_id": "no-such-skill"})
    assert not missing.ok
    assert "gaussian-scan" in missing.content
