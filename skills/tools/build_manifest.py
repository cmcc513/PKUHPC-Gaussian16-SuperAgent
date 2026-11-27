"""Generate the machine-readable manifest and human indexes from the SKILL.md files.

Run after adding or editing a skill:
    python skills/tools/build_manifest.py

Outputs (overwritten):
    skills/manifest.json       机器可读清单（含工作台 Skill dataclass 兼容字段）
    skills/catalog.md          人读技能目录
    skills/prompt-summary.md   可直接注入 system prompt 的“可用技能”清单
    skills/SOURCES.md          sobereva 文章索引与技能映射
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

try:
    import yaml
except ImportError:  # pragma: no cover
    print("缺少 PyYAML，请先 pip install pyyaml", file=sys.stderr)
    raise SystemExit(2)

SKILLS_ROOT = Path(__file__).resolve().parent.parent
CATEGORY_ORDER = ["决策", "输入", "任务", "诊断", "输出", "环境"]
LIBRARY = {
    "id": "sobereva-gaussian16-skills",
    "name": "Sobereva Gaussian 16 技能库",
    "description": (
        "从 sobereva.com 的 Gaussian 教程中提炼的可执行技能：方法/基组/溶剂/色散等决策、"
        "opt/freq/TS/IRC/scan/TDDFT/NMR 等任务流程、SCF/优化/虚频等诊断、"
        "输出解读与结果可信性、安装与运行环境。"
    ),
    "language": "zh-CN",
    "source_site": "http://sobereva.com/list.html",
    "copyright": (
        "技能正文为结构化摘要与流程改写，不是原文；所引用文章版权归 Sobereva 所有，"
        "原文链接见 sources 字段。本库不含 Gaussian 程序本体，使用需遵守许可。"
    ),
}


def split_frontmatter(text: str) -> tuple[dict, str]:
    if not text.startswith("---"):
        raise ValueError(f"缺少 frontmatter: {text[:40]!r}")
    end = text.find("\n---", 3)
    if end < 0:
        raise ValueError("frontmatter 未结束")
    return yaml.safe_load(text[3:end]), text[end + 4 :]


def load_skills() -> list[dict]:
    skills: list[dict] = []
    for path in sorted(SKILLS_ROOT.rglob("SKILL.md")):
        parts = path.relative_to(SKILLS_ROOT).parts
        if ".build" in parts or "tools" in parts:
            continue
        meta, body = split_frontmatter(path.read_text(encoding="utf-8"))
        meta["_path"] = path.relative_to(SKILLS_ROOT).as_posix()
        meta["_lines"] = len(body.splitlines())
        skills.append(meta)
    return skills


def manifest_entry(meta: dict) -> dict:
    return {
        "id": meta["id"],
        "name": meta["name"],
        "version": meta["version"],
        "category": meta["category"],
        "difficulty": meta["difficulty"],
        "description": meta["description"],
        "default_task": meta["default_task"],
        "task_kind": meta["task_kind"],
        # fields consumed by pkuhpc_g16.agent.skills.Skill
        "required": meta["required_inputs"],
        "acceptance": meta["acceptance"],
        "steps": meta["steps"],
        # extra fields for matching / prompt injection
        "triggers": meta["triggers"],
        "keywords": meta["keywords"],
        "tools": meta["requires_tools"],
        "sources": meta["sources"],
        "path": meta["_path"],
        "updated": str(meta["updated"]),
    }


def category_rank(meta: dict) -> tuple[int, str]:
    try:
        rank = CATEGORY_ORDER.index(meta["category"])
    except ValueError:
        rank = len(CATEGORY_ORDER)
    return rank, meta["id"]


def write_manifest(skills: list[dict]) -> None:
    manifest = {
        "schema_version": "1.0",
        "library": LIBRARY,
        "app_compatibility": {
            "dataclass": "pkuhpc_g16.agent.skills.Skill",
            "fields": {
                "id": "id",
                "name": "name",
                "description": "description",
                "default_task": "default_task",
                "required": "required_inputs",
                "acceptance": "acceptance",
                "steps": "steps",
            },
            "note": (
                "skills[].required / acceptance / steps 可直接填入 Skill；"
                "description 用于技能目录与提示词；正文 SKILL.md 按需加载。"
            ),
        },
        "updated": max(str(s["updated"]) for s in skills),
        "skills": [manifest_entry(s) for s in sorted(skills, key=category_rank)],
    }
    target = SKILLS_ROOT / "manifest.json"
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"写入 {target.relative_to(SKILLS_ROOT.parent)}")


def write_catalog(skills: list[dict]) -> None:
    rows = ["# 技能目录", "", "本表由 `tools/build_manifest.py` 从各 SKILL.md 的 frontmatter 生成，勿手改。", ""]
    rows += ["| 技能 | 分类 | 默认任务 | 触发场景 | 难度 |", "| --- | --- | --- | --- | --- |"]
    label = {
        "single_point": "单点能",
        "opt": "几何优化",
        "opt_freq": "优化+频率",
        "freq": "频率",
        "ts": "过渡态",
        "irc": "IRC",
        "scan": "扫描",
        "td": "TD-DFT",
        "nmr": "NMR",
        "custom": "自定义",
        "": "咨询/决策",
    }
    for meta in sorted(skills, key=category_rank):
        triggers = "；".join(meta["triggers"][:3])
        rows.append(
            f"| [{meta['name']}]({meta['_path']}) | {meta['category']} | "
            f"{label.get(meta['task_kind'], meta['task_kind'])} | {triggers} | {meta['difficulty']} |"
        )
    rows += ["", "## 按分类", ""]
    for category in CATEGORY_ORDER:
        group = [m for m in sorted(skills, key=category_rank) if m["category"] == category]
        if not group:
            continue
        rows.append(f"### {category}")
        rows.append("")
        for meta in group:
            rows.append(f"- **{meta['name']}**（`{meta['id']}`）：{meta['description']}")
        rows.append("")
    target = SKILLS_ROOT / "catalog.md"
    target.write_text("\n".join(rows).rstrip() + "\n", encoding="utf-8")
    print(f"写入 {target.relative_to(SKILLS_ROOT.parent)}")


def write_prompt_summary(skills: list[dict]) -> None:
    lines = [
        "<!-- 由 tools/build_manifest.py 生成。可直接插入工作台的 system prompt“可用技能”段落；",
        "     格式仿照 pkuhpc_g16.agent.skills.Skill.prompt_line()，并追加触发词，便于模型匹配。 -->",
        "",
    ]
    label = {
        "single_point": "单点能",
        "opt": "几何优化",
        "opt_freq": "优化+频率",
        "freq": "频率",
        "ts": "过渡态",
        "irc": "IRC",
        "scan": "扫描",
        "td": "TD-DFT",
        "nmr": "NMR",
        "custom": "自定义",
        "": "咨询/决策",
    }
    for meta in sorted(skills, key=category_rank):
        task = label.get(meta["task_kind"], meta["task_kind"])
        triggers = "、".join(meta["triggers"][:3])
        lines.append(
            f"- {meta['name']}（{task}）：{meta['description']} "
            f"触发：{triggers}。验收：{'；'.join(meta['acceptance'][:2])}"
        )
    target = SKILLS_ROOT / "prompt-summary.md"
    target.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print(f"写入 {target.relative_to(SKILLS_ROOT.parent)}")


def write_sources(skills: list[dict]) -> None:
    used: dict[Any, dict] = {}
    internal: list[dict] = []
    for meta in skills:
        for source in meta["sources"]:
            try:
                sid: Any = int(source["id"])
            except (TypeError, ValueError):
                # Workbench-authored skills cite internal docs/code rather than an article.
                internal.append({**source, "skill": meta["name"]})
                continue
            entry = used.setdefault(sid, {"title": source["title"], "url": source["url"], "skills": []})
            if meta["name"] not in entry["skills"]:
                entry["skills"].append(meta["name"])
    rows = [
        "# 文章来源索引",
        "",
        "本技能库的素材来自 [sobereva.com 全部博文目录](http://sobereva.com/list.html) 中与 Gaussian 相关的文章。",
        "下表列出每篇文章被哪些技能引用；技能正文只做结构化转述与链接引用，**未转载原文**。",
        "",
        "> 版权声明：所引文章版权归 Sobereva 所有。博客明确禁止以任何形式转载文章内容；",
        "> 如需完整细节、公式和示例，请直接阅读原文。",
        "",
        "| 文章 | 标题 | 引用技能 |",
        "| --- | --- | --- |",
    ]
    for sid in sorted(used):
        entry = used[sid]
        rows.append(f"| [{sid}]({entry['url']}) | {entry['title']} | {'、'.join(entry['skills'])} |")
    rows += [
        "",
        f"共引用 {len(used)} 篇文章。技能与文章的映射也可在 `manifest.json` 的 `sources` 字段中程序化读取。",
    ]
    if internal:
        rows += ["", "## 工作台自有来源", "", "以下技能由工作台自身流程定义，引用仓库内的文档与代码：", "", "| 来源 | 标题 | 引用技能 |", "| --- | --- | --- |"]
        for source in internal:
            rows.append(f"| `{source['url']}` | {source['title']} | {source['skill']} |")
    target = SKILLS_ROOT / "SOURCES.md"
    target.write_text("\n".join(rows).rstrip() + "\n", encoding="utf-8")
    print(f"写入 {target.relative_to(SKILLS_ROOT.parent)}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    skills = load_skills()
    if not skills:
        print("没有找到技能文件", file=sys.stderr)
        return 2
    write_manifest(skills)
    write_catalog(skills)
    write_prompt_summary(skills)
    write_sources(skills)
    print(f"完成：{len(skills)} 个技能")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
